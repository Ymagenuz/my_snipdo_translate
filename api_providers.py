from __future__ import annotations

import re
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping
from unicodedata import category
from urllib.parse import urlsplit


GPTSAPI_API_PROVIDER = "gptsapi"
OPENAI_COMPATIBLE_API_PROVIDER = "openai_compatible"
DEEPSEEK_API_PROVIDER = "deepseek"
OPENROUTER_API_PROVIDER = "openrouter"
# A new installation starts on OpenRouter with this model and thinking off.
# Settings saved before keep their provider and any model they set; OpenRouter
# users who never set one follow OpenRouter's preset, the same model.
DEFAULT_API_PROVIDER = OPENROUTER_API_PROVIDER
DEFAULT_API_MODEL = "deepseek/deepseek-v4.1-flash-1214"

# OpenRouter's own spelling, such as "morph/fp8": a provider, then where
# needed the variant, region and service tier.
_ROUTE_SLUG = re.compile(r"[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)*")


def _has_control_characters(value: str) -> bool:
    return any(category(character) == "Cc" for character in value)


def _normalize_base_url(value: object) -> str:
    if not isinstance(value, str) or _has_control_characters(value):
        raise ValueError("API base URL must be a string without control characters")
    normalized = value.strip().rstrip("/")
    if any(character.isspace() for character in normalized) or "\\" in normalized:
        raise ValueError("API base URL must not contain whitespace or backslashes")
    try:
        parsed = urlsplit(normalized)
        valid = (
            parsed.scheme in {"http", "https"}
            and bool(parsed.netloc)
            and bool(parsed.hostname)
            and parsed.username is None
            and parsed.password is None
            and "?" not in normalized
            and "#" not in normalized
        )
        # Accessing port also validates a supplied port number.
        parsed.port
    except ValueError as exc:
        raise ValueError("API base URL is invalid") from exc
    if not valid:
        raise ValueError(
            "API base URL must be an absolute HTTP(S) URL without credentials, "
            "query, or fragment"
        )
    return normalized


@dataclass(frozen=True)
class ProviderRouting:
    """Which of the providers behind OpenRouter may serve a model.

    order names them in the order they're tried; empty leaves the choice to
    OpenRouter. With allow_fallbacks, any other provider steps in once those
    are all down. With zdr, only providers that keep no text are used.
    """

    order: tuple[str, ...] = ()
    allow_fallbacks: bool = True
    zdr: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.order, (str, bytes)):
            raise ValueError("provider order must be a sequence of names")
        try:
            order = tuple(self.order)
        except TypeError as exc:
            raise ValueError("provider order must be a sequence of names") from exc
        if any(
            not isinstance(slug, str) or _ROUTE_SLUG.fullmatch(slug) is None
            for slug in order
        ):
            raise ValueError("provider order has an invalid name")
        if len(set(order)) != len(order):
            raise ValueError("provider order names a provider twice")
        if not isinstance(self.allow_fallbacks, bool):
            raise ValueError("allow_fallbacks must be a boolean")
        if not isinstance(self.zdr, bool):
            raise ValueError("zdr must be a boolean")
        object.__setattr__(self, "order", order)
        if not order:
            # Without an order, OpenRouter would read "no fallbacks" as "only
            # the provider ranked first", which no one asked for.
            object.__setattr__(self, "allow_fallbacks", True)

    @property
    def is_automatic(self) -> bool:
        return not self.order and not self.zdr


AUTOMATIC_ROUTING = ProviderRouting()

# Models tested with the app's own prompts. For the default model: the fastest
# at a low price first, all at full fp8 precision and none keeping any text.
RECOMMENDED_ROUTING: Mapping[str, ProviderRouting] = MappingProxyType({
    DEFAULT_API_MODEL: ProviderRouting(
        ("morph/fp8", "particle-ai/us", "deepinfra/fp8"), zdr=True,
    ),
})


def default_routing(provider_id: str, model: str) -> ProviderRouting:
    """The routing a newly chosen model starts with."""
    if provider_id != OPENROUTER_API_PROVIDER:
        return AUTOMATIC_ROUTING
    return RECOMMENDED_ROUTING.get(model.strip(), AUTOMATIC_ROUTING)


@dataclass(frozen=True)
class ApiProviderConfig:
    base_url: str
    model: str
    supports_vision: bool
    disable_thinking: bool = False
    # Read only for OpenRouter, the one service that passes requests on.
    routing: ProviderRouting = AUTOMATIC_ROUTING

    def __post_init__(self) -> None:
        object.__setattr__(self, "base_url", _normalize_base_url(self.base_url))
        if not isinstance(self.model, str) or _has_control_characters(self.model):
            raise ValueError("API model must be a string without control characters")
        # An unconfigured generic provider has no model; saved overrides must
        # supply one, which AppSettings validates before accepting the mapping.
        object.__setattr__(self, "model", self.model.strip())
        if not isinstance(self.supports_vision, bool):
            raise ValueError("supports_vision must be a boolean")
        if not isinstance(self.disable_thinking, bool):
            raise ValueError("disable_thinking must be a boolean")
        if not isinstance(self.routing, ProviderRouting):
            raise ValueError("routing must be a ProviderRouting")


@dataclass(frozen=True)
class ApiProviderSpec:
    provider_id: str
    display_name: str
    short_name: str
    base_url: str
    model: str
    environment_variable: str
    credential_target: str
    supports_vision: bool
    disable_thinking: bool = False
    routing: ProviderRouting = AUTOMATIC_ROUTING


_PROVIDER_SPECS = (
    ApiProviderSpec(
        provider_id=GPTSAPI_API_PROVIDER,
        display_name="GPTSAPI",
        short_name="GPTSAPI",
        base_url="https://api.gptsapi.net/v1",
        model="gpt-5.4-nano",
        environment_variable="GPTSAPI_API_KEY",
        credential_target="SnipDoTranslate/GPTSAPI",
        supports_vision=True,
    ),
    ApiProviderSpec(
        provider_id=DEEPSEEK_API_PROVIDER,
        display_name="DeepSeek (official API)",
        short_name="DeepSeek",
        base_url="https://api.deepseek.com",
        model="deepseek-v4-flash",
        environment_variable="DEEPSEEK_API_KEY",
        credential_target="SnipDoTranslate/DeepSeek",
        supports_vision=False,
        disable_thinking=True,
    ),
    ApiProviderSpec(
        provider_id=OPENROUTER_API_PROVIDER,
        display_name="OpenRouter",
        short_name="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        model=DEFAULT_API_MODEL,
        environment_variable="OPENROUTER_API_KEY",
        credential_target="SnipDoTranslate/OpenRouter",
        # It reads images, so pasted pictures and snips work from the start.
        supports_vision=True,
        # Translating needs no reasoning, which only slows the answer; this
        # model would otherwise think at high effort before every one.
        disable_thinking=True,
        routing=RECOMMENDED_ROUTING[DEFAULT_API_MODEL],
    ),
    ApiProviderSpec(
        provider_id=OPENAI_COMPATIBLE_API_PROVIDER,
        display_name="OpenAI-compatible (custom)",
        short_name="OpenAI-compatible",
        base_url="https://api.openai.com/v1",
        model="",
        environment_variable="OPENAI_API_KEY",
        credential_target="SnipDoTranslate/OpenAICompatible",
        supports_vision=False,
    ),
)

API_PROVIDERS: Mapping[str, ApiProviderSpec] = MappingProxyType(
    {provider.provider_id: provider for provider in _PROVIDER_SPECS}
)
API_PROVIDER_IDS = frozenset(API_PROVIDERS)


def api_provider_options() -> tuple[ApiProviderSpec, ...]:
    return _PROVIDER_SPECS


def get_api_provider(
    provider_id: str, config: ApiProviderConfig | None = None,
) -> ApiProviderSpec:
    try:
        provider = API_PROVIDERS[provider_id]
    except (KeyError, TypeError) as exc:
        raise ValueError("unsupported API provider") from exc
    if config is None:
        return provider
    if not isinstance(config, ApiProviderConfig):
        raise ValueError("API configuration must be an ApiProviderConfig")
    return replace(
        provider,
        base_url=config.base_url,
        model=config.model,
        supports_vision=config.supports_vision,
        disable_thinking=config.disable_thinking,
        routing=config.routing,
    )


def provider_default_config(provider_id: str) -> ApiProviderConfig:
    provider = get_api_provider(provider_id)
    return ApiProviderConfig(
        base_url=provider.base_url,
        model=provider.model,
        supports_vision=provider.supports_vision,
        disable_thinking=provider.disable_thinking,
        routing=provider.routing,
    )


def first_run_api_configs() -> dict[str, ApiProviderConfig]:
    """The API configuration a new installation starts with."""
    return {DEFAULT_API_PROVIDER: provider_default_config(DEFAULT_API_PROVIDER)}


def chat_completion_options(
    provider: ApiProviderSpec,
    *,
    streaming: bool = False,
) -> dict[str, object]:
    options: dict[str, object] = {"model": provider.model}
    if streaming:
        options["extra_headers"] = {"Accept": "text/event-stream"}
    through_openrouter = provider.provider_id == OPENROUTER_API_PROVIDER
    extra_body: dict[str, object] = {}
    if provider.disable_thinking:
        if through_openrouter:
            # OpenRouter's Chat Completions API uses its unified reasoning
            # object; it does not read DeepSeek's thinking extension.
            extra_body["reasoning"] = {"effort": "none"}
        else:
            extra_body["thinking"] = {"type": "disabled"}
    routing = provider.routing
    if through_openrouter and not routing.is_automatic:
        choice: dict[str, object] = {}
        if routing.order:
            choice["order"] = list(routing.order)
            choice["allow_fallbacks"] = routing.allow_fallbacks
        if routing.zdr:
            choice["zdr"] = True
        extra_body["provider"] = choice
        # "particle-ai/us" also matches its priority tier, "particle-ai/us/fast",
        # at several times the price shown in Settings; keep to standard ones.
        extra_body["service_tier"] = "default"
    if extra_body:
        options["extra_body"] = extra_body
    return options


__all__ = [
    "API_PROVIDERS",
    "API_PROVIDER_IDS",
    "AUTOMATIC_ROUTING",
    "DEFAULT_API_MODEL",
    "DEFAULT_API_PROVIDER",
    "DEEPSEEK_API_PROVIDER",
    "GPTSAPI_API_PROVIDER",
    "OPENAI_COMPATIBLE_API_PROVIDER",
    "OPENROUTER_API_PROVIDER",
    "RECOMMENDED_ROUTING",
    "ApiProviderConfig",
    "ApiProviderSpec",
    "ProviderRouting",
    "api_provider_options",
    "chat_completion_options",
    "default_routing",
    "first_run_api_configs",
    "get_api_provider",
    "provider_default_config",
]
