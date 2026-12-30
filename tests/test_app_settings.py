from __future__ import annotations

import json
from pathlib import Path

import pytest

import app_settings
from api_providers import (
    DEFAULT_API_MODEL,
    GPTSAPI_API_PROVIDER,
    DEEPSEEK_API_PROVIDER,
    OPENAI_COMPATIBLE_API_PROVIDER,
    OPENROUTER_API_PROVIDER,
    ApiProviderConfig,
    ProviderRouting,
    get_api_provider,
    provider_default_config,
)
from app_settings import (
    AppSettings,
    DEFAULT_SETTINGS,
    DEFAULT_SHOW_WINDOW_SHORTCUT,
    DEFAULT_SNIP_SHORTCUT,
    SettingsDataError,
    ShortcutBinding,
    keyboard_shortcut,
    load_settings,
    mouse_shortcut,
    save_settings_atomic,
)


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_missing_settings_returns_enabled_xbutton1_default(tmp_path: Path):
    path = tmp_path / "settings.json"

    settings = load_settings(path)

    assert settings == DEFAULT_SETTINGS
    assert settings.enabled is True
    assert settings.shortcut == mouse_shortcut("xbutton1")
    assert settings.shortcut.display == "XButton1"
    assert settings.show_window_shortcut == keyboard_shortcut(
        0x57,
        ("ctrl", "alt"),
        "Ctrl+Alt+W",
    )
    assert settings.snip_shortcut == keyboard_shortcut(
        0x4F,
        ("ctrl", "alt"),
        "Ctrl+Alt+O",
    )
    assert not path.exists()


@pytest.mark.parametrize(
    "settings",
    [
        AppSettings(enabled=False, shortcut=mouse_shortcut("xbutton2")),
        AppSettings(enabled=True, shortcut=mouse_shortcut("middle")),
        AppSettings(
            enabled=True,
            shortcut=mouse_shortcut("xbutton1"),
            show_window_shortcut=mouse_shortcut("xbutton2"),
        ),
        AppSettings(
            enabled=True,
            shortcut=keyboard_shortcut(
                0x54,
                ("shift", "CTRL", "alt", "ctrl"),
                "Ctrl+Alt+Shift+T",
            ),
        ),
        AppSettings(enabled=False, shortcut=keyboard_shortcut(0x70, (), "F1")),
        AppSettings(enabled=True, shortcut=keyboard_shortcut(0x87, (), "F24")),
        AppSettings(api_provider=OPENROUTER_API_PROVIDER),
        AppSettings(api_provider=OPENAI_COMPATIBLE_API_PROVIDER),
        AppSettings(
            api_provider=OPENAI_COMPATIBLE_API_PROVIDER,
            api_configs={
                OPENAI_COMPATIBLE_API_PROVIDER: ApiProviderConfig(
                    "http://localhost:1234/v1", "local-model", False,
                ),
                GPTSAPI_API_PROVIDER: ApiProviderConfig(
                    "https://example.org/v1", "chosen-model", True,
                ),
            },
        ),
        AppSettings(
            enabled=True,
            shortcut=mouse_shortcut("xbutton1"),
            show_window_shortcut=keyboard_shortcut(
                0x52,
                ("ctrl", "shift"),
                "Ctrl+Shift+R",
            ),
            api_provider=DEEPSEEK_API_PROVIDER,
        ),
        AppSettings(back_translation=True),
        AppSettings(completion_notifications=False),
        AppSettings(ui_language="zh-CN"),
        AppSettings(snip_shortcut=keyboard_shortcut(0x53, ("ctrl", "shift"), "Ctrl+Shift+S")),
        AppSettings(snip_shortcut=mouse_shortcut("middle")),
    ],
)
def test_settings_round_trip_is_utf8_and_canonical(
    tmp_path: Path, settings: AppSettings
):
    path = tmp_path / "data" / "settings.json"

    save_settings_atomic(path, settings)

    assert load_settings(path) == settings
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload) == {
        "enabled",
        "shortcut",
        "show_window_shortcut",
        "api_provider",
        "api_configs",
        "back_translation",
        "completion_notifications",
        "ui_language",
        "snip_shortcut",
    }
    assert payload["api_provider"] == settings.api_provider
    assert payload["back_translation"] is settings.back_translation
    assert payload["completion_notifications"] is settings.completion_notifications
    assert payload["ui_language"] == settings.ui_language
    assert set(payload["api_configs"]) == set(settings.api_configs)
    assert set(payload["shortcut"]) == {
        "kind",
        "mouse_button",
        "virtual_key",
        "modifiers",
        "display",
    }
    assert set(payload["show_window_shortcut"]) == {
        "kind",
        "mouse_button",
        "virtual_key",
        "modifiers",
        "display",
    }
    serialized = path.read_text(encoding="utf-8").casefold()
    assert "api_key" not in serialized
    assert "apikey" not in serialized
    assert not list(path.parent.glob("settings.json.*.tmp"))


def test_keyboard_factory_canonicalizes_modifiers():
    binding = keyboard_shortcut(
        0x41,
        ("WIN", "shift", "ctrl", "ALT", "ctrl"),
        "Ctrl+Alt+Shift+Win+A",
    )

    assert binding.modifiers == ("ctrl", "alt", "shift", "win")


@pytest.mark.parametrize("virtual_key", [0, 255, -1, True, 1.5, "65"])
def test_keyboard_factory_rejects_invalid_virtual_key(virtual_key: object):
    with pytest.raises(SettingsDataError):
        keyboard_shortcut(virtual_key, ("ctrl",), "Ctrl+A")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("virtual_key", "modifiers", "display"),
    [
        (0x41, (), "A"),
        (0x41, ("meta",), "Meta+A"),
        (0x41, "ctrl", "Ctrl+A"),
        (0x41, ("ctrl", 1), "Ctrl+A"),
        (0x41, ("ctrl",), ""),
        (0x41, ("ctrl",), " Ctrl+A"),
        (0x41, ("ctrl",), "Ctrl+A\n"),
        (0x6F, (), "F0"),
        (0x88, (), "F25"),
    ],
)
def test_keyboard_factory_rejects_invalid_binding(
    virtual_key: int, modifiers: object, display: str
):
    with pytest.raises(SettingsDataError):
        keyboard_shortcut(virtual_key, modifiers, display)  # type: ignore[arg-type]


@pytest.mark.parametrize("button", ["", "left", "right", "xbutton3", 1, None])
def test_mouse_factory_rejects_invalid_button(button: object):
    with pytest.raises(SettingsDataError):
        mouse_shortcut(button)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "constructor",
    [
        lambda: AppSettings(enabled=1),
        lambda: AppSettings(shortcut=None),
        lambda: AppSettings(shortcut="xbutton1"),
        lambda: AppSettings(show_window_shortcut="Ctrl+Alt+W"),
        lambda: AppSettings(api_provider="unknown"),
        lambda: AppSettings(api_provider=1),
        lambda: ShortcutBinding("touch", None, None, (), "Touch"),
        lambda: ShortcutBinding("mouse", "xbutton1", 1, (), "XButton1"),
        lambda: ShortcutBinding("mouse", "xbutton1", None, ("ctrl",), "XButton1"),
        lambda: ShortcutBinding("mouse", "xbutton1", None, (), "xbutton1"),
        lambda: ShortcutBinding("keyboard", "xbutton1", 0x41, ("ctrl",), "Ctrl+A"),
        lambda: ShortcutBinding("keyboard", None, 0x41, ("shift", "ctrl"), "Ctrl+Shift+A"),
        lambda: ShortcutBinding("keyboard", None, 0x41, (), "A"),
    ],
)
def test_dataclasses_reject_invalid_direct_construction(constructor):
    with pytest.raises(SettingsDataError):
        constructor()


def _valid_mouse_payload() -> dict[str, object]:
    return {
        "enabled": True,
        "shortcut": {
            "kind": "mouse",
            "mouse_button": "xbutton1",
            "virtual_key": None,
            "modifiers": [],
            "display": "XButton1",
        },
    }


def test_load_migrates_legacy_payload_to_default_provider(tmp_path: Path):
    path = tmp_path / "settings.json"
    _write_json(path, _valid_mouse_payload())

    settings = load_settings(path)

    assert settings.api_provider == GPTSAPI_API_PROVIDER
    assert settings.shortcut == mouse_shortcut("xbutton1")
    assert settings.show_window_shortcut == DEFAULT_SHOW_WINDOW_SHORTCUT
    assert not settings.api_configs


def test_a_new_installation_uses_openrouter_with_deepseek_1214(tmp_path: Path):
    settings = load_settings(tmp_path / "settings.json")

    assert settings.api_provider == OPENROUTER_API_PROVIDER
    assert settings.config_for(OPENROUTER_API_PROVIDER) == provider_default_config(
        OPENROUTER_API_PROVIDER
    )
    provider = settings.resolved_provider()
    assert provider.model == DEFAULT_API_MODEL
    assert provider.routing.order == ("morph/fp8", "particle-ai/us", "deepinfra/fp8")
    assert provider.supports_vision is True
    assert provider.disable_thinking is True
    assert settings.config_for(GPTSAPI_API_PROVIDER) == provider_default_config(
        GPTSAPI_API_PROVIDER
    )


def test_the_first_run_model_is_saved_with_the_first_settings(tmp_path: Path):
    path = tmp_path / "settings.json"

    save_settings_atomic(path, DEFAULT_SETTINGS)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["api_provider"] == OPENROUTER_API_PROVIDER
    assert payload["api_configs"][OPENROUTER_API_PROVIDER]["model"] == DEFAULT_API_MODEL
    assert load_settings(path) == DEFAULT_SETTINGS


def test_saved_openrouter_settings_without_a_model_follow_the_preset(tmp_path: Path):
    path = tmp_path / "settings.json"
    _write_json(path, {**_valid_mouse_payload(), "api_provider": OPENROUTER_API_PROVIDER})

    settings = load_settings(path)

    assert settings.resolved_provider().model == DEFAULT_API_MODEL
    assert settings.resolved_provider().disable_thinking is True


def _openrouter_payload(**config) -> dict:
    return {
        **_valid_mouse_payload(),
        "api_provider": OPENROUTER_API_PROVIDER,
        "show_window_shortcut": None,
        "api_configs": {OPENROUTER_API_PROVIDER: {
            "base_url": "https://openrouter.ai/api/v1",
            "model": "openai/gpt-6-luna",
            "supports_vision": True,
            "disable_thinking": True,
            **config,
        }},
    }


def test_a_model_saved_before_providers_could_be_chosen_is_kept(tmp_path: Path):
    path = tmp_path / "settings.json"
    _write_json(path, _openrouter_payload())

    settings = load_settings(path)

    assert settings.resolved_provider().model == "openai/gpt-6-luna"
    assert settings.resolved_provider().routing == ProviderRouting()
    save_settings_atomic(path, settings)
    # Left out, so an earlier version can still read the file.
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert "routing" not in saved["api_configs"][OPENROUTER_API_PROVIDER]


@pytest.mark.parametrize("routing", [
    ProviderRouting(("together/spot", "morph/fp8"), False, False),
    ProviderRouting(("morph/fp8",), True, True),
    ProviderRouting(zdr=True),
])
def test_chosen_providers_round_trip(tmp_path: Path, routing: ProviderRouting):
    path = tmp_path / "settings.json"
    settings = AppSettings(api_configs={OPENROUTER_API_PROVIDER: ApiProviderConfig(
        "https://openrouter.ai/api/v1", "some/model", True, False, routing,
    )})

    save_settings_atomic(path, settings)

    assert load_settings(path) == settings
    assert load_settings(path).resolved_provider().routing == routing


@pytest.mark.parametrize("routing", [
    None,
    [],
    {},
    {"order": ["morph"], "allow_fallbacks": True},
    {"order": ["morph"], "allow_fallbacks": True, "zdr": True, "sort": "price"},
    {"order": "morph", "allow_fallbacks": True, "zdr": True},
    {"order": [["morph"]], "allow_fallbacks": True, "zdr": True},
    {"order": ["morph", "morph"], "allow_fallbacks": True, "zdr": True},
    {"order": ["morph"], "allow_fallbacks": "yes", "zdr": True},
])
def test_invalid_saved_routing_is_rejected(tmp_path: Path, routing):
    path = tmp_path / "settings.json"
    _write_json(path, _openrouter_payload(routing=routing))

    with pytest.raises(SettingsDataError):
        load_settings(path)


def test_cleared_show_window_shortcut_round_trips_as_json_null(tmp_path: Path):
    path = tmp_path / "settings.json"
    settings = AppSettings(show_window_shortcut=None)

    save_settings_atomic(path, settings)

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert "show_window_shortcut" in payload
    assert payload["show_window_shortcut"] is None
    restored = load_settings(path)
    assert restored == settings
    assert restored.show_window_shortcut is None
    assert restored.shortcut == DEFAULT_SETTINGS.shortcut


@pytest.mark.parametrize("include_api_configs", [False, True])
def test_load_accepts_null_show_window_shortcut_in_supported_schemas(
    tmp_path: Path, include_api_configs: bool,
):
    path = tmp_path / "settings.json"
    payload = {
        **_valid_mouse_payload(),
        "api_provider": GPTSAPI_API_PROVIDER,
        "show_window_shortcut": None,
    }
    if include_api_configs:
        payload["api_configs"] = {}
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.show_window_shortcut is None
    assert settings.shortcut == DEFAULT_SETTINGS.shortcut


@pytest.mark.parametrize("value", [False, True, 0, 1, "", "Ctrl+Alt+W", [], {}])
def test_dataclass_rejects_invalid_optional_show_window_shortcut(value: object):
    with pytest.raises(SettingsDataError, match="show_window_shortcut"):
        AppSettings(show_window_shortcut=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("include_api_configs", [False, True])
@pytest.mark.parametrize(
    "value",
    [
        False, True, 0, 1, "", "Ctrl+Alt+W", [], {},
        {**_valid_mouse_payload()["shortcut"], "extra": True},
        {**_valid_mouse_payload()["shortcut"], "display": "XBUTTON1"},
    ],
)
def test_load_rejects_invalid_show_window_shortcut_in_supported_schemas(
    tmp_path: Path, include_api_configs: bool, value: object,
):
    path = tmp_path / "settings.json"
    payload = {
        **_valid_mouse_payload(),
        "api_provider": GPTSAPI_API_PROVIDER,
        "show_window_shortcut": value,
    }
    if include_api_configs:
        payload["api_configs"] = {}
    _write_json(path, payload)

    with pytest.raises(SettingsDataError):
        load_settings(path)


@pytest.mark.parametrize("include_api_configs", [False, True])
def test_null_translation_shortcut_is_rejected_when_show_shortcut_is_cleared(
    tmp_path: Path, include_api_configs: bool,
):
    path = tmp_path / "settings.json"
    payload = {
        "enabled": True,
        "shortcut": None,
        "show_window_shortcut": None,
        "api_provider": GPTSAPI_API_PROVIDER,
    }
    if include_api_configs:
        payload["api_configs"] = {}
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="shortcut must be an object"):
        load_settings(path)


def test_current_schema_still_requires_show_window_shortcut_field(tmp_path: Path):
    path = tmp_path / "settings.json"
    _write_json(path, {
        **_valid_mouse_payload(),
        "api_provider": GPTSAPI_API_PROVIDER,
        "api_configs": {},
    })

    with pytest.raises(SettingsDataError, match="supported schema"):
        load_settings(path)


@pytest.mark.parametrize("provider_id", [DEEPSEEK_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_load_migrates_provider_payload_to_default_show_shortcut(
    tmp_path: Path, provider_id: str,
):
    path = tmp_path / "settings.json"
    _write_json(
        path,
        {
            **_valid_mouse_payload(),
            "api_provider": provider_id,
        },
    )

    settings = load_settings(path)

    assert settings.api_provider == provider_id
    assert settings.show_window_shortcut == DEFAULT_SHOW_WINDOW_SHORTCUT
    assert not settings.api_configs


@pytest.mark.parametrize("api_provider", ["unknown", "DeepSeek", 1, None, []])
def test_load_rejects_unsupported_api_provider(
    tmp_path: Path,
    api_provider: object,
):
    path = tmp_path / "settings.json"
    _write_json(
        path,
        {**_valid_mouse_payload(), "api_provider": api_provider},
    )

    with pytest.raises(SettingsDataError):
        load_settings(path)


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        {},
        {"enabled": True},
        {"enabled": 1, "shortcut": _valid_mouse_payload()["shortcut"]},
        {**_valid_mouse_payload(), "api_key": "must-never-be-accepted"},
        {"enabled": True, "shortcut": None},
        {
            "enabled": True,
            "shortcut": {
                **_valid_mouse_payload()["shortcut"],
                "api_key": "must-never-be-accepted",
            },
        },
        {
            "enabled": True,
            "shortcut": {
                **_valid_mouse_payload()["shortcut"],
                "display": "XBUTTON1",
            },
        },
        {
            "enabled": True,
            "shortcut": {
                "kind": "keyboard",
                "mouse_button": None,
                "virtual_key": 0x41,
                "modifiers": [],
                "display": "A",
            },
        },
        {
            "enabled": True,
            "shortcut": {
                "kind": "keyboard",
                "mouse_button": None,
                "virtual_key": 0x41,
                "modifiers": ["shift", "ctrl"],
                "display": "Ctrl+Shift+A",
            },
        },
    ],
)
def test_load_rejects_malformed_or_secret_bearing_payload(
    tmp_path: Path, payload: object
):
    path = tmp_path / "settings.json"
    _write_json(path, payload)

    with pytest.raises(SettingsDataError):
        load_settings(path)


@pytest.mark.parametrize(
    "contents",
    [
        "{broken",
        '{"enabled":true,"enabled":false,"shortcut":{}}',
    ],
)
def test_load_rejects_invalid_json_and_duplicate_fields(
    tmp_path: Path, contents: str
):
    path = tmp_path / "settings.json"
    path.write_text(contents, encoding="utf-8")

    with pytest.raises(SettingsDataError):
        load_settings(path)


def test_load_rejects_invalid_utf8(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_bytes(b"\xff\xfe\x00")

    with pytest.raises(SettingsDataError):
        load_settings(path)


def test_atomic_replace_failure_preserves_old_settings_and_cleans_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "settings.json"
    old_settings = AppSettings(enabled=True, shortcut=mouse_shortcut("xbutton1"))
    new_settings = AppSettings(enabled=False, shortcut=mouse_shortcut("middle"))
    save_settings_atomic(path, old_settings)
    original_bytes = path.read_bytes()

    def fail_replace(_source, _destination):
        raise OSError("synthetic replace failure")

    monkeypatch.setattr(app_settings.os, "replace", fail_replace)

    with pytest.raises(OSError, match="synthetic replace failure"):
        save_settings_atomic(path, new_settings)

    assert path.read_bytes() == original_bytes
    assert load_settings(path) == old_settings
    assert not list(tmp_path.glob("settings.json.*.tmp"))


def test_save_rejects_non_settings_without_creating_file(tmp_path: Path):
    path = tmp_path / "settings.json"

    with pytest.raises(SettingsDataError):
        save_settings_atomic(path, {"api_key": "secret"})  # type: ignore[arg-type]

    assert not path.exists()


def test_settings_defensively_copy_provider_configurations():
    config = ApiProviderConfig("https://example.org/v1", "custom-model", True)
    supplied = {GPTSAPI_API_PROVIDER: config}

    settings = AppSettings(api_provider=GPTSAPI_API_PROVIDER, api_configs=supplied)
    supplied.clear()

    assert settings.config_for(GPTSAPI_API_PROVIDER) == config
    assert settings.resolved_provider().model == "custom-model"
    assert settings.resolved_provider(DEEPSEEK_API_PROVIDER) == get_api_provider(
        DEEPSEEK_API_PROVIDER,
    )
    assert settings.config_for(OPENAI_COMPATIBLE_API_PROVIDER) == provider_default_config(
        OPENAI_COMPATIBLE_API_PROVIDER,
    )
    with pytest.raises(TypeError):
        settings.api_configs[GPTSAPI_API_PROVIDER] = config  # type: ignore[index]


@pytest.mark.parametrize(
    "configs",
    [
        None,
        [],
        {"unknown": ApiProviderConfig("https://example.org", "model", False)},
        {GPTSAPI_API_PROVIDER: {}},
        {GPTSAPI_API_PROVIDER: ApiProviderConfig("https://example.org", "", False)},
        {
            OPENAI_COMPATIBLE_API_PROVIDER: provider_default_config(
                OPENAI_COMPATIBLE_API_PROVIDER,
            ),
        },
    ],
)
def test_settings_reject_invalid_explicit_configurations(configs: object):
    with pytest.raises(SettingsDataError):
        AppSettings(api_configs=configs)  # type: ignore[arg-type]


def test_load_migrates_window_shortcut_payload_without_configs(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(api_provider=DEEPSEEK_API_PROVIDER))
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["api_configs"]
    del payload["back_translation"]
    del payload["completion_notifications"]
    del payload["ui_language"]
    del payload["snip_shortcut"]
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.api_provider == DEEPSEEK_API_PROVIDER
    assert not settings.api_configs
    assert settings.resolved_provider() == get_api_provider(DEEPSEEK_API_PROVIDER)


def _valid_api_config_payload() -> dict[str, object]:
    return {
        "base_url": "https://example.org/v1",
        "model": "custom-model",
        "supports_vision": True,
        "disable_thinking": False,
    }


@pytest.mark.parametrize(
    "configs",
    [
        None,
        [],
        {"unknown": _valid_api_config_payload()},
        {GPTSAPI_API_PROVIDER: None},
        {GPTSAPI_API_PROVIDER: {}},
        {GPTSAPI_API_PROVIDER: {**_valid_api_config_payload(), "model": " "}},
        {GPTSAPI_API_PROVIDER: {**_valid_api_config_payload(), "model": "a\nb"}},
        {GPTSAPI_API_PROVIDER: {**_valid_api_config_payload(), "supports_vision": 1}},
        {GPTSAPI_API_PROVIDER: {**_valid_api_config_payload(), "disable_thinking": 0}},
        {GPTSAPI_API_PROVIDER: {**_valid_api_config_payload(), "api_key": "secret"}},
        {
            GPTSAPI_API_PROVIDER: {
                **_valid_api_config_payload(),
                "base_url": "https://user:secret@example.org/v1",
            },
        },
    ],
)
def test_load_rejects_invalid_provider_configuration_payload(
    tmp_path: Path, configs: object,
):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["api_configs"] = configs
    _write_json(path, payload)

    with pytest.raises(SettingsDataError):
        load_settings(path)


def test_loading_configuration_normalizes_fields(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(api_provider=OPENAI_COMPATIBLE_API_PROVIDER))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["api_configs"] = {
        OPENAI_COMPATIBLE_API_PROVIDER: {
            **_valid_api_config_payload(),
            "base_url": " https://example.org/v1/// ",
            "model": " custom-model ",
        },
    }
    _write_json(path, payload)

    provider = load_settings(path).resolved_provider()

    assert provider.base_url == "https://example.org/v1"
    assert provider.model == "custom-model"
    assert provider.credential_target == "SnipDoTranslate/OpenAICompatible"


def test_load_migrates_config_payload_with_back_translation_off(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(api_provider=DEEPSEEK_API_PROVIDER))
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["back_translation"]
    del payload["completion_notifications"]
    del payload["ui_language"]
    del payload["snip_shortcut"]
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.api_provider == DEEPSEEK_API_PROVIDER
    assert settings.back_translation is False
    assert settings.completion_notifications is True


def test_load_migrates_back_translation_payload_with_notifications_on(
    tmp_path: Path,
):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(back_translation=True))
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["completion_notifications"]
    del payload["ui_language"]
    del payload["snip_shortcut"]
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.back_translation is True
    assert settings.completion_notifications is True


def test_payload_with_notifications_needs_back_translation(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["back_translation"]
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="schema"):
        load_settings(path)


@pytest.mark.parametrize("value", [None, 0, 1, "true", []])
def test_back_translation_must_be_a_boolean(tmp_path: Path, value: object):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["back_translation"] = value
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="back_translation"):
        load_settings(path)
    with pytest.raises(SettingsDataError, match="back_translation"):
        AppSettings(back_translation=value)  # type: ignore[arg-type]


@pytest.mark.parametrize("value", [None, 0, 1, "false", []])
def test_completion_notifications_must_be_a_boolean(tmp_path: Path, value: object):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["completion_notifications"] = value
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="completion_notifications"):
        load_settings(path)
    with pytest.raises(SettingsDataError, match="completion_notifications"):
        AppSettings(completion_notifications=value)  # type: ignore[arg-type]


def test_default_ui_language_is_english():
    assert DEFAULT_SETTINGS.ui_language == "en"


def test_ui_language_persists(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(ui_language="zh-CN"))

    assert json.loads(path.read_text(encoding="utf-8"))["ui_language"] == "zh-CN"
    assert load_settings(path).ui_language == "zh-CN"


def test_settings_written_before_the_language_option_load_as_english(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(
        path,
        AppSettings(back_translation=True, completion_notifications=False),
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["ui_language"]
    del payload["snip_shortcut"]
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.ui_language == "en"
    assert settings.back_translation is True
    assert settings.completion_notifications is False


def test_language_from_a_newer_release_falls_back_to_english(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(back_translation=True))
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["ui_language"] = "ja"
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.ui_language == "en"
    assert settings.back_translation is True


@pytest.mark.parametrize("value", [None, 0, True, [], {}])
def test_ui_language_must_be_a_string(tmp_path: Path, value: object):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["ui_language"] = value
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="ui_language"):
        load_settings(path)


@pytest.mark.parametrize("value", [None, "", "ja", "zh", "EN", 1])
def test_settings_reject_unsupported_ui_language(value: object):
    with pytest.raises(SettingsDataError, match="ui_language"):
        AppSettings(ui_language=value)  # type: ignore[arg-type]


def test_ui_language_needs_the_notification_field(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["completion_notifications"]
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="schema"):
        load_settings(path)


def test_cleared_snip_shortcut_round_trips_as_json_null(tmp_path: Path):
    path = tmp_path / "settings.json"
    settings = AppSettings(snip_shortcut=None)

    save_settings_atomic(path, settings)

    assert json.loads(path.read_text(encoding="utf-8"))["snip_shortcut"] is None
    restored = load_settings(path)
    assert restored == settings
    assert restored.snip_shortcut is None


def test_settings_written_before_the_snip_shortcut_get_the_default(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings(ui_language="zh-CN", snip_shortcut=None))
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["snip_shortcut"]
    _write_json(path, payload)

    settings = load_settings(path)

    assert settings.snip_shortcut == DEFAULT_SNIP_SHORTCUT
    assert settings.ui_language == "zh-CN"


def test_snip_shortcut_needs_the_language_field(tmp_path: Path):
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    del payload["ui_language"]
    _write_json(path, payload)

    with pytest.raises(SettingsDataError, match="schema"):
        load_settings(path)


@pytest.mark.parametrize("value", [False, True, 0, "", "Ctrl+Alt+O", [], {}])
def test_snip_shortcut_rejects_invalid_values(tmp_path: Path, value: object):
    with pytest.raises(SettingsDataError, match="snip_shortcut"):
        AppSettings(snip_shortcut=value)  # type: ignore[arg-type]
    path = tmp_path / "settings.json"
    save_settings_atomic(path, AppSettings())
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["snip_shortcut"] = value
    _write_json(path, payload)

    with pytest.raises(SettingsDataError):
        load_settings(path)
