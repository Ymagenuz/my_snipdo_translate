from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from api_providers import (
    API_PROVIDER_IDS,
    AUTOMATIC_ROUTING,
    DEFAULT_API_MODEL,
    DEFAULT_API_PROVIDER,
    GPTSAPI_API_PROVIDER,
    DEEPSEEK_API_PROVIDER,
    OPENAI_COMPATIBLE_API_PROVIDER,
    OPENROUTER_API_PROVIDER,
    RECOMMENDED_ROUTING,
    ApiProviderConfig,
    ProviderRouting,
    api_provider_options,
    chat_completion_options,
    default_routing,
    first_run_api_configs,
    get_api_provider,
    provider_default_config,
)


def test_generic_provider_has_independent_identity_and_credentials():
    generic = get_api_provider(OPENAI_COMPATIBLE_API_PROVIDER)
    gptsapi = get_api_provider(GPTSAPI_API_PROVIDER)

    assert GPTSAPI_API_PROVIDER == "gptsapi"
    assert gptsapi.display_name == "GPTSAPI"
    assert gptsapi.base_url == "https://api.gptsapi.net/v1"
    assert gptsapi.model == "gpt-5.4-nano"
    assert gptsapi.environment_variable == "GPTSAPI_API_KEY"
    assert gptsapi.credential_target == "SnipDoTranslate/GPTSAPI"
    assert generic.base_url == "https://api.openai.com/v1"
    assert generic.model == ""
    assert generic.environment_variable == "OPENAI_API_KEY"
    assert generic.credential_target == "SnipDoTranslate/OpenAICompatible"
    assert generic.supports_vision is False
    assert generic in api_provider_options()


# Accepted by OpenRouter in a live test on 2026-12-30.
RECOMMENDED_REQUEST = {
    "reasoning": {"effort": "none"},
    "provider": {
        "order": ["morph/fp8", "particle-ai/us", "deepinfra/fp8"],
        "allow_fallbacks": True,
        "zdr": True,
    },
    "service_tier": "default",
}


def test_a_new_installation_starts_on_openrouter_with_deepseek_1214():
    configs = first_run_api_configs()

    assert DEFAULT_API_PROVIDER == OPENROUTER_API_PROVIDER
    assert DEFAULT_API_MODEL == "deepseek/deepseek-v4.1-flash-1214"
    assert configs == {
        OPENROUTER_API_PROVIDER: ApiProviderConfig(
            "https://openrouter.ai/api/v1", DEFAULT_API_MODEL, True, True,
            ProviderRouting(("morph/fp8", "particle-ai/us", "deepinfra/fp8"), True, True),
        ),
    }
    provider = get_api_provider(DEFAULT_API_PROVIDER, configs[DEFAULT_API_PROVIDER])
    assert chat_completion_options(provider) == {
        "model": DEFAULT_API_MODEL,
        "extra_body": RECOMMENDED_REQUEST,
    }


def test_openrouter_presets_the_same_model_a_new_installation_starts_with():
    preset = provider_default_config(OPENROUTER_API_PROVIDER)

    assert preset.model == DEFAULT_API_MODEL
    # The model thinks at high effort unless told not to.
    assert preset.disable_thinking is True
    assert preset == first_run_api_configs()[OPENROUTER_API_PROVIDER]


def test_first_run_configurations_are_fresh_copies():
    first = first_run_api_configs()
    first.clear()

    assert first_run_api_configs()


@pytest.mark.parametrize("provider_id", sorted(API_PROVIDER_IDS))
def test_default_configuration_reconstructs_provider(provider_id: str):
    default = provider_default_config(provider_id)

    assert get_api_provider(provider_id, default) == get_api_provider(provider_id)


def test_resolving_configuration_preserves_provider_credential_identity():
    original = get_api_provider(DEEPSEEK_API_PROVIDER)
    custom = ApiProviderConfig(
        " https://example.org/custom/v1/// ",
        " chosen-model ",
        True,
        False,
    )

    resolved = get_api_provider(DEEPSEEK_API_PROVIDER, custom)

    assert resolved.provider_id == original.provider_id
    assert resolved.environment_variable == original.environment_variable
    assert resolved.credential_target == original.credential_target
    assert resolved.base_url == "https://example.org/custom/v1"
    assert resolved.model == "chosen-model"
    assert resolved.supports_vision is True
    assert resolved.disable_thinking is False
    assert chat_completion_options(resolved) == {"model": "chosen-model"}
    assert get_api_provider(DEEPSEEK_API_PROVIDER) == original


def test_configured_thinking_option_is_used_in_request_options():
    provider = get_api_provider(
        OPENAI_COMPATIBLE_API_PROVIDER,
        ApiProviderConfig("http://localhost:8080/v1", "local-model", False, True),
    )

    assert chat_completion_options(provider, streaming=True) == {
        "model": "local-model",
        "extra_headers": {"Accept": "text/event-stream"},
        "extra_body": {"thinking": {"type": "disabled"}},
    }


def test_openrouter_disables_thinking_with_its_reasoning_parameter():
    default = provider_default_config(OPENROUTER_API_PROVIDER)
    provider = get_api_provider(
        OPENROUTER_API_PROVIDER,
        ApiProviderConfig(default.base_url, "openai/gpt-6-luna", True, True),
    )

    assert chat_completion_options(provider, streaming=True) == {
        "model": "openai/gpt-6-luna",
        "extra_headers": {"Accept": "text/event-stream"},
        "extra_body": {"reasoning": {"effort": "none"}},
    }


def _openrouter_request(routing, *, disable_thinking=False):
    base_url = provider_default_config(OPENROUTER_API_PROVIDER).base_url
    return chat_completion_options(get_api_provider(
        OPENROUTER_API_PROVIDER,
        ApiProviderConfig(base_url, "some/model", True, disable_thinking, routing),
    )).get("extra_body")


def test_automatic_routing_adds_nothing_to_the_request():
    assert _openrouter_request(AUTOMATIC_ROUTING) is None
    assert _openrouter_request(AUTOMATIC_ROUTING, disable_thinking=True) == {
        "reasoning": {"effort": "none"},
    }


@pytest.mark.parametrize(
    ("routing", "choice"),
    [
        (
            ProviderRouting(("b", "a/fp8")),
            {"order": ["b", "a/fp8"], "allow_fallbacks": True},
        ),
        (
            ProviderRouting(("a/fp8/us",), allow_fallbacks=False),
            {"order": ["a/fp8/us"], "allow_fallbacks": False},
        ),
        (ProviderRouting(zdr=True), {"zdr": True}),
    ],
    ids=["list with others", "only the list", "any private one"],
)
def test_chosen_providers_reach_the_request_at_standard_prices(routing, choice):
    assert _openrouter_request(routing) == {"provider": choice, "service_tier": "default"}


def test_only_openrouter_is_told_about_providers():
    config = ApiProviderConfig(
        "https://example.org/v1", "m", False, False, ProviderRouting(("morph/fp8",), zdr=True)
    )

    for provider_id in API_PROVIDER_IDS - {OPENROUTER_API_PROVIDER}:
        assert chat_completion_options(get_api_provider(provider_id, config)) == {"model": "m"}


def test_only_tested_models_start_with_chosen_providers():
    recommended = default_routing(OPENROUTER_API_PROVIDER, f" {DEFAULT_API_MODEL} ")

    assert recommended == RECOMMENDED_ROUTING[DEFAULT_API_MODEL]
    assert default_routing(OPENROUTER_API_PROVIDER, "openai/gpt-6-luna") == AUTOMATIC_ROUTING
    assert default_routing(DEEPSEEK_API_PROVIDER, DEFAULT_API_MODEL) == AUTOMATIC_ROUTING


def test_without_a_list_there_is_nothing_to_fall_back_from():
    # OpenRouter would take it as "only the provider ranked first".
    assert ProviderRouting((), allow_fallbacks=False) == AUTOMATIC_ROUTING
    assert ProviderRouting(zdr=True).is_automatic is False


@pytest.mark.parametrize(
    "values",
    [
        {"order": "morph"},
        {"order": None},
        {"order": ("morph", "morph")},
        {"order": ("Morph",)},
        {"order": ("morph/",)},
        {"order": ("",)},
        {"order": (["morph"],)},
        {"order": ("morph",), "allow_fallbacks": 1},
        {"zdr": None},
    ],
)
def test_invalid_routing_is_rejected(values):
    with pytest.raises(ValueError):
        ProviderRouting(**values)


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:1234/v1/",
        "https://example.org/v1",
        "http://127.0.0.1:8080",
        "http://[::1]:8080/v1",
    ],
)
def test_configuration_accepts_remote_and_local_http_endpoints(url: str):
    assert ApiProviderConfig(url, "model", False).base_url == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        None,
        123,
        "",
        "/v1",
        "example.org/v1",
        "ftp://example.org/v1",
        "https:///v1",
        "https://",
        "https://user:secret@example.org/v1",
        "https://user@example.org/v1",
        "https://@example.org/v1",
        "https://example.org/v1?api_key=secret",
        "https://example.org/v1?",
        "https://example.org/v1#secret",
        "https://example.org/v1#",
        "https://example.org:wrong/v1",
        "https://example.org:70000/v1",
        "https://[::1/v1",
        "https://example.org/my path",
        "https://example.org\\v1",
        "https://example.org/\n",
        "\thttps://example.org/v1",
        "https://example.org/\x00",
        "https://example.org/\x7f",
        "https://example.org/\x85",
    ],
)
def test_configuration_rejects_invalid_or_secret_bearing_urls(url: object):
    with pytest.raises(ValueError):
        ApiProviderConfig(url, "model", False)  # type: ignore[arg-type]


@pytest.mark.parametrize("model", [None, 1, "model\n", "model\x7f", "model\x85"])
def test_configuration_rejects_invalid_models(model: object):
    with pytest.raises(ValueError):
        ApiProviderConfig("https://example.org/v1", model, False)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [0, 1, None, "false", [], {}])
@pytest.mark.parametrize("field", ["supports_vision", "disable_thinking"])
def test_configuration_requires_boolean_options(field: str, value: object):
    fields = {
        "base_url": "https://example.org/v1",
        "model": "model",
        "supports_vision": False,
        "disable_thinking": False,
        field: value,
    }

    with pytest.raises(ValueError):
        ApiProviderConfig(**fields)  # type: ignore[arg-type]


def test_configuration_is_immutable():
    config = provider_default_config(GPTSAPI_API_PROVIDER)

    with pytest.raises(FrozenInstanceError):
        config.model = "replacement"  # type: ignore[misc]


@pytest.mark.parametrize("provider_id", [None, [], "missing"])
def test_provider_lookup_rejects_unknown_provider(provider_id: object):
    with pytest.raises(ValueError, match="unsupported API provider"):
        get_api_provider(provider_id)  # type: ignore[arg-type]


def test_provider_lookup_rejects_non_config_override():
    with pytest.raises(ValueError, match="ApiProviderConfig"):
        get_api_provider(GPTSAPI_API_PROVIDER, {})  # type: ignore[arg-type]
