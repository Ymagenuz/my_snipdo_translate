from __future__ import annotations

import traceback
from datetime import date

import httpx
import pytest

import openrouter_catalog
from openrouter_catalog import (
    CatalogError,
    ModelHost,
    UnknownModelError,
    fetch_model_details,
    looks_like_model_id,
)

BASE = "https://openrouter.example.test/api/v1"
MODEL = "deepseek/flash-1214"


def endpoint(tag, name, prompt="0.0000001", completion="0.0000003", **values):
    return {
        "tag": tag,
        "provider_name": name,
        "pricing": {"prompt": prompt, "completion": completion, "discount": 0},
        "service_tier": None,
        "latency_last_30m": None,
        "throughput_last_30m": None,
        "uptime_last_1d": 99.95,
        **values,
    }


class Service:
    """OpenRouter's three public lists, and what was asked of it."""

    def __init__(self, *endpoints, model=MODEL, private=(), **listed):
        self.requests = []
        self.answers = {
            f"/api/v1/models/{model}/endpoints": {"data": {
                "id": model,
                "name": "DeepSeek: Flash 1214",
                "created": 1797250980,
                "architecture": {"input_modalities": ["text", "image"]},
                "endpoints": list(endpoints),
            }},
            "/api/v1/models": {"data": [
                {"id": "other/model", "reasoning": {"mandatory": True}},
                {"id": model, **listed},
            ]},
            "/api/v1/endpoints/zdr": {"data": [
                {"model_id": "other/model", "tag": "keeper"},
                *({"model_id": model, "tag": tag} for tag in private),
            ]},
        }

    def __call__(self, request):
        self.requests.append(request)
        answer = self.answers.get(request.url.path)
        if isinstance(answer, httpx.Response):
            return answer
        if answer is None:
            return httpx.Response(404, json={"error": {"message": "secret text"}})
        return httpx.Response(200, json=answer)

    def fetch(self, model=MODEL, api_key=""):
        return fetch_model_details(
            BASE, model, api_key, transport=httpx.MockTransport(self)
        )


def test_a_model_is_described_with_its_providers():
    service = Service(
        endpoint(
            "morph/fp8", "Morph", "0.00000012", "0.00000027",
            latency_last_30m={"p50": 420}, throughput_last_30m={"p50": 205.4},
        ),
        endpoint("keeper", "Keeper", pricing={
            "prompt": "0.000000015", "completion": "0.00000006", "discount": 0.9,
        }),
        private=("morph/fp8",),
        reasoning={"mandatory": False, "supported_efforts": ["high", "none"]},
    )

    details = service.fetch()

    assert details.name == "Flash 1214"
    assert details.released == date(2026, 12, 14)
    assert details.reads_images is True
    assert details.thinks is True
    assert details.can_skip_thinking is True
    morph, keeper = details.hosts
    assert (morph.slug, morph.name) == ("morph/fp8", "Morph")
    assert morph.input_price == pytest.approx(0.12)
    assert morph.output_price == pytest.approx(0.27)
    assert morph.first_text_seconds == pytest.approx(0.42)
    assert morph.tokens_per_second == pytest.approx(205.4)
    assert morph.keeps_no_text is True
    # Being private for another model says nothing about this one.
    assert keeper.keeps_no_text is False
    assert keeper.discount == pytest.approx(0.9)
    assert keeper.first_text_seconds is None


@pytest.mark.parametrize(
    ("listed", "thinks", "can_skip"),
    [
        ({"reasoning": None}, False, False),
        ({}, False, False),
        ({"reasoning": {"mandatory": True, "supported_efforts": ["high"]}}, True, False),
        ({"reasoning": {"mandatory": False}}, True, True),
        ({"reasoning": {"mandatory": False, "supported_efforts": ["high"]}}, True, False),
    ],
)
def test_whether_thinking_can_be_turned_off(listed, thinks, can_skip):
    details = Service(endpoint("a", "A"), **listed).fetch()

    assert (details.thinks, details.can_skip_thinking) == (thinks, can_skip)


def test_faster_and_slower_tiers_are_left_out():
    hosts = Service(
        endpoint("particle-ai/us", "Particle AI"),
        endpoint("particle-ai/us/fast", "Particle AI", service_tier="priority"),
        endpoint("fireworks/flex", "Fireworks", service_tier="flex"),
    ).fetch().hosts

    assert [host.slug for host in hosts] == ["particle-ai/us"]
    # Alone, a provider needs no "(US)" to be told apart.
    assert hosts[0].name == "Particle AI"


def test_offers_of_one_provider_get_names_that_differ():
    hosts = Service(
        endpoint("doubleword/fp8", "Doubleword"),
        endpoint("doubleword/fp8/eu", "Doubleword"),
        endpoint("fireworks/us/spot", "Fireworks"),
        endpoint("fireworks/spot", "Fireworks"),
        endpoint("deepinfra/fp8", "DeepInfra"),
        endpoint("deepinfra/fp4", "DeepInfra"),
    ).fetch().hosts

    assert [host.name for host in hosts] == [
        "Doubleword", "Doubleword (EU)", "Fireworks (US, spot)", "Fireworks (spot)",
        "DeepInfra (fp8)", "DeepInfra (fp4)",
    ]


@pytest.mark.parametrize(
    ("slug", "low"),
    [("a/fp8", False), ("a", False), ("a/bf16", False), ("a/fp4/us", True), ("a/mxfp4", True)],
)
def test_low_precision_is_read_from_the_slug(slug, low):
    assert ModelHost(slug, "A", 1.0, 1.0).low_precision is low


def test_costs_are_for_a_thousand_requests():
    host = ModelHost("a", "A", input_price=0.10, output_price=0.30)

    assert host.cost_per_thousand((460, 310)) == pytest.approx(0.046 + 0.093)


@pytest.mark.parametrize("broken", [
    None,
    "text",
    {},
    endpoint("", "A"),
    endpoint(None, "A"),
    endpoint("a", " "),
    endpoint("a", "A", prompt="-1"),
    endpoint("a", "A", prompt="nan"),
    endpoint("a", "A", prompt="free"),
    endpoint("a", "A", pricing=None),
])
def test_an_unreadable_offer_is_skipped(broken):
    hosts = Service(broken, endpoint("good", "Good")).fetch().hosts

    assert [host.slug for host in hosts] == ["good"]


def test_the_key_goes_only_with_the_request_it_changes():
    service = Service(endpoint("a", "A"))

    service.fetch(api_key="sk-test")

    sent = {request.url.path: request.headers.get("authorization") for request in service.requests}
    assert sent == {
        f"/api/v1/models/{MODEL}/endpoints": "Bearer sk-test",
        "/api/v1/models": None,
        "/api/v1/endpoints/zdr": None,
    }


def test_a_refused_key_still_gets_the_public_details():
    service = Service(endpoint("a", "A"))

    def refuse_keys(request):
        if "authorization" in request.headers:
            return httpx.Response(401, json={"error": {"message": "bad key"}})
        return service(request)

    details = fetch_model_details(
        BASE, MODEL, "sk-mistyped", transport=httpx.MockTransport(refuse_keys)
    )

    assert [host.slug for host in details.hosts] == ["a"]


def test_the_lists_for_all_models_are_downloaded_once(monkeypatch):
    service = Service(endpoint("a", "A"))
    service.fetch()
    service.fetch()
    paths = [request.url.path for request in service.requests]

    assert paths.count("/api/v1/models") == 1
    assert paths.count("/api/v1/endpoints/zdr") == 1
    assert paths.count(f"/api/v1/models/{MODEL}/endpoints") == 2

    # Prices and promises change; they aren't remembered for the whole session.
    monkeypatch.setattr(openrouter_catalog, "SHARED_LIST_SECONDS", -1)
    service.fetch()
    assert [request.url.path for request in service.requests].count("/api/v1/models") == 2


def test_a_routing_shortcut_is_looked_up_without_it():
    details = Service(endpoint("a", "A")).fetch(model=f"{MODEL}:nitro")

    assert details.model == f"{MODEL}:nitro"
    assert details.hosts


def test_a_variant_with_its_own_entry_keeps_its_suffix():
    assert Service(endpoint("a", "A"), model=f"{MODEL}:free").fetch(model=f"{MODEL}:free").hosts


def test_an_unknown_model_is_told_apart_from_a_failure():
    service = Service(endpoint("a", "A"))
    with pytest.raises(UnknownModelError):
        service.fetch(model="nobody/none")

    service.answers["/api/v1/endpoints/zdr"] = httpx.Response(503, text="secret text")
    openrouter_catalog._shared_lists.clear()
    with pytest.raises(CatalogError) as failure:
        service.fetch()
    assert not isinstance(failure.value, UnknownModelError)
    assert "secret text" not in "".join(traceback.format_exception(failure.value))


@pytest.mark.parametrize("answer", [
    httpx.Response(200, text="<html>"),
    httpx.Response(200, json=[]),
    httpx.Response(200, json={"data": "text"}),
])
def test_an_unexpected_answer_is_a_failure(answer):
    service = Service(endpoint("a", "A"))
    service.answers[f"/api/v1/models/{MODEL}/endpoints"] = answer

    with pytest.raises(CatalogError):
        service.fetch()


def test_no_network_is_a_failure():
    # The suite's own guard: without a transport nothing gets out.
    with pytest.raises(CatalogError):
        fetch_model_details("https://openrouter.ai/api/v1", MODEL)


@pytest.mark.parametrize(
    ("text", "possible"),
    [
        (MODEL, True), (" a/b:free ", True), ("~a/b-latest", True),
        ("", False), ("gpt", False), ("a/", False), ("/b", False), ("a/b c", False),
    ],
)
def test_half_typed_ids_are_not_looked_up(text, possible):
    assert looks_like_model_id(text) is possible
