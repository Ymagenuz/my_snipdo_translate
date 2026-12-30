"""What OpenRouter publishes about a model and the providers that serve it."""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from urllib.parse import quote

import httpx


REQUEST_TIMEOUT_SECONDS = 10.0
# The model list and the list of providers that keep no text cover every
# model, so one download serves a whole visit to Settings.
SHARED_LIST_SECONDS = 15 * 60.0

# Tokens the app's own requests used on average, measured with DeepSeek V4.1
# Flash 1214 and thinking off.
WORD_LOOKUP_TOKENS = (460, 310)
PASSAGE_TOKENS = (180, 83)

_PRECISION = re.compile(r"(?:mx)?(?:fp|int|bf|nf)\d+")
_LOW_PRECISION = re.compile(r"(?:mx)?(?:fp|int|nf)[1-6]")
# Shortcuts added to a model ID in a request; no list has an entry for them.
_ROUTING_SHORTCUTS = (":nitro", ":floor", ":online", ":exacto")


class CatalogError(Exception):
    """OpenRouter could not be asked, or its answer made no sense."""


class UnknownModelError(CatalogError):
    """OpenRouter has no model with this ID."""


@dataclass(frozen=True)
class ModelHost:
    """One provider's offer of a model; prices are in $ per million tokens."""

    slug: str
    name: str
    input_price: float
    output_price: float
    # Taken off already; 0.9 means the prices are 90% below the usual ones.
    discount: float = 0.0
    keeps_no_text: bool = False
    # Medians over the last half hour. Only shown to requests with an API key.
    first_text_seconds: float | None = None
    tokens_per_second: float | None = None
    uptime_percent: float | None = None

    @property
    def low_precision(self) -> bool:
        return any(_LOW_PRECISION.fullmatch(part) for part in self.slug.split("/")[1:])

    def cost_per_thousand(self, tokens: tuple[int, int]) -> float:
        """$ for a thousand requests of this many input and output tokens."""
        return (tokens[0] * self.input_price + tokens[1] * self.output_price) / 1000


@dataclass(frozen=True)
class ModelDetails:
    model: str
    name: str
    released: date | None
    reads_images: bool
    # None if OpenRouter doesn't say.
    thinks: bool | None
    can_skip_thinking: bool
    hosts: tuple[ModelHost, ...]


def looks_like_model_id(model: str) -> bool:
    """Whether OpenRouter could know model, so half-typed IDs aren't looked up."""
    author, slash, name = model.strip().partition("/")
    return bool(author and slash and name) and not any(
        character.isspace() for character in model.strip()
    )


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if 0 <= number < float("inf") else None


def _median(value: object) -> float | None:
    return _number(value.get("p50")) if isinstance(value, Mapping) else None


def _variant(slug: str, *, precision: bool) -> str:
    """The part of a slug that tells one provider's offers apart: "US, spot"."""
    parts = [
        part.upper() if len(part) == 2 else part
        for part in slug.split("/")[1:]
        if precision or _PRECISION.fullmatch(part) is None
    ]
    return ", ".join(parts)


def _with_distinct_names(hosts: list[ModelHost]) -> tuple[ModelHost, ...]:
    def label(host: ModelHost, *, precision: bool) -> str:
        variant = _variant(host.slug, precision=precision)
        return f"{host.name} ({variant})" if variant else host.name

    providers = Counter(host.name for host in hosts)
    short = {
        host.slug: label(host, precision=False) if providers[host.name] > 1 else host.name
        for host in hosts
    }
    repeated = Counter(short.values())
    return tuple(
        replace(
            host,
            name=short[host.slug]
            if repeated[short[host.slug]] == 1
            else label(host, precision=True),
        )
        for host in hosts
    )


def _parse_hosts(endpoints: object, private_slugs: frozenset[str]) -> tuple[ModelHost, ...]:
    hosts: dict[str, ModelHost] = {}
    for endpoint in endpoints if isinstance(endpoints, list) else ():
        if not isinstance(endpoint, Mapping):
            continue
        slug, name = endpoint.get("tag"), endpoint.get("provider_name")
        pricing = endpoint.get("pricing")
        if (
            not isinstance(slug, str)
            or not slug
            or not isinstance(name, str)
            or not name.strip()
            or not isinstance(pricing, Mapping)
            # Faster or slower tiers at another price; the app asks for the
            # standard one.
            or endpoint.get("service_tier") not in (None, "", "default", "standard")
        ):
            continue
        input_price = _number(pricing.get("prompt"))
        output_price = _number(pricing.get("completion"))
        if input_price is None or output_price is None:
            continue
        latency = _median(endpoint.get("latency_last_30m"))
        hosts.setdefault(slug, ModelHost(
            slug=slug,
            name=name.strip(),
            input_price=input_price * 1_000_000,
            output_price=output_price * 1_000_000,
            discount=min(1.0, _number(pricing.get("discount")) or 0.0),
            keeps_no_text=slug in private_slugs,
            first_text_seconds=None if latency is None else latency / 1000,
            tokens_per_second=_median(endpoint.get("throughput_last_30m")),
            uptime_percent=_number(endpoint.get("uptime_last_1d")),
        ))
    return _with_distinct_names(list(hosts.values()))


def _parse_details(
    model: str,
    listed: Mapping[str, object] | None,
    offers: object,
    private_slugs: frozenset[str],
) -> ModelDetails:
    if not isinstance(offers, Mapping):
        raise CatalogError("unexpected answer")
    source: Mapping[str, object] = {**offers, **(listed or {})}
    name = source.get("name")
    # "DeepSeek: DeepSeek V4.1 Flash" repeats what the model ID already says.
    title = name.partition(": ")[2] or name if isinstance(name, str) else ""
    created = _number(source.get("created"))
    try:
        released = (
            datetime.fromtimestamp(created, timezone.utc).date() if created else None
        )
    except (OverflowError, OSError, ValueError):
        released = None
    architecture = source.get("architecture")
    inputs = (
        architecture.get("input_modalities") if isinstance(architecture, Mapping) else None
    )
    thinks: bool | None = None
    can_skip = False
    if listed is not None:
        reasoning = listed.get("reasoning")
        thinks = isinstance(reasoning, Mapping)
        if isinstance(reasoning, Mapping):
            efforts = reasoning.get("supported_efforts")
            can_skip = reasoning.get("mandatory") is not True and (
                not isinstance(efforts, list) or "none" in efforts
            )
    return ModelDetails(
        model=model,
        name=title.strip() or model,
        released=released,
        reads_images=isinstance(inputs, list) and "image" in inputs,
        thinks=thinks,
        can_skip_thinking=can_skip,
        hosts=_parse_hosts(offers.get("endpoints"), private_slugs),
    )


def _get(client: httpx.Client, url: str, api_key: str = "") -> object:
    """The "data" of a JSON answer. Errors never carry the answer's own text."""
    try:
        response = client.get(
            url, headers={"Authorization": f"Bearer {api_key}"} if api_key else {}
        )
        if api_key and response.status_code in (401, 403):
            # A mistyped or expired key; everything but the speeds is public.
            response = client.get(url)
    except (httpx.HTTPError, UnicodeEncodeError) as exc:
        raise CatalogError("no answer") from exc
    if response.status_code == 404:
        raise UnknownModelError("not found")
    if response.status_code != 200:
        raise CatalogError(f"status {response.status_code}")
    try:
        return response.json()["data"]
    except (ValueError, KeyError, TypeError) as exc:
        raise CatalogError("unexpected answer") from exc


_shared_lists: dict[str, tuple[float, object]] = {}


def _get_shared(client: httpx.Client, url: str) -> list:
    loaded_at, data = _shared_lists.get(url, (0.0, None))
    if data is None or time.monotonic() - loaded_at > SHARED_LIST_SECONDS:
        data = _get(client, url)
        if not isinstance(data, list):
            raise CatalogError("unexpected answer")
        _shared_lists[url] = (time.monotonic(), data)
    return data


def fetch_model_details(
    base_url: str,
    model: str,
    api_key: str = "",
    *,
    transport: httpx.BaseTransport | None = None,
) -> ModelDetails:
    """Ask OpenRouter about model. Free; the key only adds each provider's speed."""
    model = model.strip()
    listed_as = model
    for shortcut in _ROUTING_SHORTCUTS:
        listed_as = listed_as.removesuffix(shortcut)
    if not looks_like_model_id(listed_as):
        raise UnknownModelError("not an OpenRouter model ID")
    root = base_url.rstrip("/")
    with (
        httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS, transport=transport) as client,
        ThreadPoolExecutor(3, thread_name_prefix="openrouter-catalog") as pool,
    ):
        offers = pool.submit(
            _get,
            client,
            f"{root}/models/{quote(listed_as, safe='/:~')}/endpoints",
            api_key,
        )
        models = pool.submit(_get_shared, client, f"{root}/models")
        private = pool.submit(_get_shared, client, f"{root}/endpoints/zdr")
        entries = [entry for entry in models.result() if isinstance(entry, Mapping)]
        private_slugs = frozenset(
            entry["tag"]
            for entry in private.result()
            if isinstance(entry, Mapping)
            and entry.get("model_id") == listed_as
            and isinstance(entry.get("tag"), str)
        )
        listed = next((entry for entry in entries if entry.get("id") == listed_as), None)
        return _parse_details(model, listed, offers.result(), private_slugs)


__all__ = [
    "PASSAGE_TOKENS",
    "WORD_LOOKUP_TOKENS",
    "CatalogError",
    "ModelDetails",
    "ModelHost",
    "UnknownModelError",
    "fetch_model_details",
    "looks_like_model_id",
]
