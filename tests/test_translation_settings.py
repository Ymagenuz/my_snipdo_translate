from __future__ import annotations

import gc
import importlib.machinery
import importlib.util
import json
import sys
from collections import deque
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import httpx
from openai import OpenAI as SdkOpenAI
from PyQt6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRect, QSize, Qt
from PyQt6.QtGui import (
    QHelpEvent,
    QMouseEvent,
    QPalette,
    QResizeEvent,
    QTextCursor,
    QTextFormat,
    QWheelEvent,
)
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QDialogButtonBox,
    QStyledItemDelegate,
    QToolTip,
    QWidget,
)

from app_paths import AppPaths
from api_providers import (
    GPTSAPI_API_PROVIDER,
    DEEPSEEK_API_PROVIDER,
    OPENROUTER_API_PROVIDER,
    OPENAI_COMPATIBLE_API_PROVIDER,
    ApiProviderConfig,
    get_api_provider,
)
from app_settings import (
    AppSettings,
    DEFAULT_SETTINGS,
    keyboard_shortcut,
    load_settings,
    mouse_shortcut,
)
from app_i18n import set_ui_language
import ui_controls
import ui_links
from ui_controls import ModernScrollBar, suit_text_to_screen
from ui_rich_text import LINK_COLOR
from window_placement import WindowPlacement, fresh_place, save_window_placement_atomic

# Settings saved while GPTSAPI was selected, with no models of their own.
GPTSAPI_SETTINGS = replace(DEFAULT_SETTINGS, api_provider=GPTSAPI_API_PROVIDER, api_configs={})


# What OpenRouter's preset adds to every request.
OPENROUTER_PRESET_OPTIONS = {
    "reasoning": {"effort": "none"},
    "provider": {
        "order": ["morph/fp8", "particle-ai/us", "deepinfra/fp8"],
        "allow_fallbacks": True,
        "zdr": True,
    },
    "service_tier": "default",
}


def sent_with(provider_id):
    return OPENROUTER_PRESET_OPTIONS if provider_id == OPENROUTER_API_PROVIDER else {}


@pytest.fixture(scope="module")
def app_module():
    """Load the GUI entry point without invoking main()."""
    module_path = Path(__file__).resolve().parents[1] / "snipdo_translate.pyw"
    module_name = "_snipdo_translate_settings_target"
    loader = importlib.machinery.SourceFileLoader(module_name, str(module_path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        loader.exec_module(module)
        yield module
    finally:
        sys.modules.pop(module_name, None)


@pytest.fixture
def app(app_module, monkeypatch):
    def forbidden_openai(*_args, **_kwargs):
        raise AssertionError("settings tests must not create a real API client")

    monkeypatch.setattr(app_module, "OpenAI", forbidden_openai)
    return app_module


class _Win32Harness:
    def __init__(self):
        self.async_key_calls = []
        self.async_key_results = deque()
        self.register_calls = []
        self.unregister_calls = []
        self.register_results = deque()
        self.unregister_results = deque()
        self.foreground_window = 0x1111
        self.window_threads = {0x1111: 11}
        self.show_window_calls = []
        self.attach_thread_calls = []
        self.bring_to_top_calls = []
        self.set_foreground_calls = []
        self.set_active_calls = []
        self.set_focus_calls = []
        self.iconic_windows = set()

    def GetAsyncKeyState(self, virtual_key):
        self.async_key_calls.append(virtual_key)
        return self.async_key_results.popleft() if self.async_key_results else 0

    def RegisterHotKey(self, hwnd, hotkey_id, modifiers, virtual_key):
        self.register_calls.append((hwnd, hotkey_id, modifiers, virtual_key))
        return self.register_results.popleft() if self.register_results else True

    def UnregisterHotKey(self, hwnd, hotkey_id):
        self.unregister_calls.append((hwnd, hotkey_id))
        return (
            self.unregister_results.popleft()
            if self.unregister_results
            else True
        )

    def IsIconic(self, hwnd):
        return hwnd in self.iconic_windows

    def ShowWindow(self, hwnd, command):
        self.show_window_calls.append((hwnd, command))
        return True

    def GetForegroundWindow(self):
        return self.foreground_window

    def GetWindowThreadProcessId(self, hwnd, _process_id):
        return self.window_threads.get(hwnd, 99)

    def AttachThreadInput(self, source_thread, target_thread, attach):
        self.attach_thread_calls.append(
            (source_thread, target_thread, bool(attach))
        )
        return True

    def BringWindowToTop(self, hwnd):
        self.bring_to_top_calls.append(hwnd)
        return True

    def SetForegroundWindow(self, hwnd):
        self.set_foreground_calls.append(hwnd)
        self.foreground_window = hwnd
        return True

    def SetActiveWindow(self, hwnd):
        self.set_active_calls.append(hwnd)
        return hwnd

    def SetFocus(self, hwnd):
        self.set_focus_calls.append(hwnd)
        return hwnd


class _MouseHookBackend:
    def __init__(self, harness, button, on_trigger):
        self.harness = harness
        self.button = button
        self.on_trigger = on_trigger
        self.running = False
        self.start_calls = 0
        self.stop_calls = 0

    def start(self):
        self.start_calls += 1
        result = (
            self.harness.start_results.popleft()
            if self.harness.start_results
            else True
        )
        self.running = bool(result)
        return self.running

    def stop(self, timeout=2.0):
        self.stop_calls += 1
        self.harness.stop_timeouts.append(timeout)
        result = (
            self.harness.stop_results.popleft()
            if self.harness.stop_results
            else True
        )
        if result:
            self.running = False
        return bool(result)

    def is_running(self):
        return self.running

    def fire(self):
        self.on_trigger()


class _MouseHookHarness:
    def __init__(self):
        self.instances = []
        self.start_results = deque()
        self.stop_results = deque()
        self.stop_timeouts = []

    def factory(self, button, on_trigger):
        backend = _MouseHookBackend(self, button, on_trigger)
        self.instances.append(backend)
        return backend


@pytest.fixture
def mocked_win32(app, monkeypatch):
    harness = _Win32Harness()
    monkeypatch.setattr(app, "user32", harness)
    return harness


@pytest.fixture
def mocked_mouse_hook(app, monkeypatch):
    harness = _MouseHookHarness()
    monkeypatch.setattr(app, "WindowsMouseShortcutHook", harness.factory)
    return harness


class _ShortcutManagerStub:
    def __init__(self, *results: bool):
        self.calls = []
        self._results = deque(results)

    def configure(self, binding, enabled):
        self.calls.append((binding, enabled))
        return self._results.popleft() if self._results else True


def _app_paths(tmp_path: Path) -> AppPaths:
    data_dir = tmp_path / "data"
    return AppPaths(
        bundle_dir=tmp_path,
        executable_dir=tmp_path,
        data_dir=data_dir,
        history_path=data_dir / "translation_history.json",
        log_dir=data_dir / "logs",
        icon_path=tmp_path / "missing-icon.png",
        legacy_dirs=(tmp_path,),
    )


def _settings_window_stub(
    settings_path: Path,
    settings: AppSettings,
    manager,
    *,
    credential_store=None,
    show_window_manager=None,
):
    refreshes = []
    window = SimpleNamespace(
        app_settings=settings,
        shortcut_manager=manager,
        show_window_shortcut_manager=show_window_manager,
        settings_path=settings_path,
        credential_store=credential_store,
        force_quit=False,
        refresh_shortcut_status=lambda: refreshes.append(settings_path),
    )
    return window, refreshes


def test_main_settings_gear_and_dialog_display_shortcuts(
    app, monkeypatch, qapp, tmp_path: Path
):
    class TrayStub:
        @staticmethod
        def setToolTip(_text):
            pass

    monkeypatch.setattr(
        app.TranslationWindow,
        "setup_tray_icon",
        lambda self: setattr(self, "tray_icon", TrayStub()),
    )
    monkeypatch.setattr(
        app.TranslationWindow,
        "setup_translation_shortcut",
        lambda self: None,
    )

    window = app.TranslationWindow(_app_paths(tmp_path), object())
    dialog = app.SettingsDialog(
        DEFAULT_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
        parent=window,
    )
    try:
        assert app.APP_DISPLAY_NAME == "SnipDo Translate"
        assert window.windowTitle() == f"{app.APP_DISPLAY_NAME} {app.APP_VERSION}"
        assert window.app_settings == DEFAULT_SETTINGS
        assert window.btn_settings.text() == ""
        assert not window.btn_settings.icon().isNull()
        assert window.btn_settings.accessibleName() == "Settings"
        # Mouse buttons read by name rather than as XButton1.
        assert "Mouse back button" in window.btn_settings.toolTip()
        assert dialog.shortcut_button.text() == "Mouse back button"
        assert dialog.show_window_shortcut_button.text() == "Ctrl+Alt+W"
        assert dialog.candidate_settings() == DEFAULT_SETTINGS
        dialog.show_window_shortcut_button.set_binding(
            mouse_shortcut("xbutton2")
        )
        assert (
            dialog.candidate_settings().show_window_shortcut
            == mouse_shortcut("xbutton2")
        )
    finally:
        dialog.deleteLater()
        window.deleteLater()
        qapp.processEvents()


def test_settings_dialog_groups_options_into_pages(app, qapp):
    dialog = app.SettingsDialog(
        DEFAULT_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        names = [
            dialog.page_list.item(index).text()
            for index in range(dialog.page_list.count())
        ]
        assert names == ["General", "Shortcuts", "Translation", "API", "About"]
        assert dialog.pages.count() == len(names)

        def page_of(widget):
            return next(
                names[index]
                for index in range(dialog.pages.count())
                if dialog.pages.widget(index).isAncestorOf(widget)
            )

        assert page_of(dialog.chk_enabled) == "General"
        assert page_of(dialog.chk_startup) == "General"
        assert page_of(dialog.chk_completion_notifications) == "General"
        assert page_of(dialog.shortcut_button) == "Shortcuts"
        assert page_of(dialog.show_window_shortcut_button) == "Shortcuts"
        assert page_of(dialog.chk_back_translation) == "Translation"
        for widget in (
            dialog.api_provider_combo,
            dialog.api_key_input,
            dialog.base_url_input,
            dialog.model_combo,
            dialog.vision_checkbox,
            dialog.disable_thinking_checkbox,
            dialog.status_label,
        ):
            assert page_of(widget) == "API"

        assert dialog.pages.currentIndex() == 0
        dialog.page_list.setCurrentRow(names.index("Translation"))
        assert dialog.pages.currentIndex() == names.index("Translation")

        dialog.shortcut_button.capture_error.emit("无法识别该按键")
        assert dialog.shortcut_status_label.text() == "无法识别该按键"
        assert page_of(dialog.shortcut_status_label) == "Shortcuts"

        assert not dialog.chk_back_translation.isChecked()
        dialog.chk_back_translation.setChecked(True)
        assert dialog.candidate_settings() == replace(
            DEFAULT_SETTINGS, back_translation=True
        )
    finally:
        dialog.deleteLater()
        qapp.processEvents()


def test_settings_pages_fade_in_and_the_changelog_glides(
    app, qapp, motion_on, wait_until
):
    dialog = app.SettingsDialog(
        DEFAULT_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        # The first page is simply there when Settings opens.
        assert dialog.pages.currentWidget().graphicsEffect() is None
        dialog.show()
        qapp.processEvents()

        dialog.page_list.setCurrentRow(dialog._api_page)

        page = dialog.pages.currentWidget()
        assert dialog.pages.currentIndex() == dialog._api_page
        assert page.graphicsEffect().isEnabled()
        assert page.graphicsEffect().opacity() < 1
        wait_until(lambda: not page.graphicsEffect().isEnabled())
        assert dialog.changelog_view.findChild(app.SmoothScroller) is not None
    finally:
        dialog.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize("back_translation", [False, True])
def test_settings_dialog_shows_saved_back_translation_choice(
    app, qapp, back_translation
):
    settings = replace(DEFAULT_SETTINGS, back_translation=back_translation)
    dialog = app.SettingsDialog(
        settings,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        assert dialog.chk_back_translation.isChecked() is back_translation
        assert dialog.candidate_settings() == settings
    finally:
        dialog.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize("provider_id", [DEEPSEEK_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_settings_dialog_lists_api_providers_and_returns_stable_id(
    app, qapp, provider_id
):
    dialog = app.SettingsDialog(
        GPTSAPI_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        provider_ids = [
            dialog.api_provider_combo.itemData(index)
            for index in range(dialog.api_provider_combo.count())
        ]
        assert provider_ids == [
            GPTSAPI_API_PROVIDER,
            DEEPSEEK_API_PROVIDER,
            OPENROUTER_API_PROVIDER,
            OPENAI_COMPATIBLE_API_PROVIDER,
        ]
        assert dialog.selected_api_provider() == GPTSAPI_API_PROVIDER

        provider_index = dialog.api_provider_combo.findData(provider_id)
        dialog.api_provider_combo.setCurrentIndex(provider_index)

        assert (
            dialog.candidate_settings().api_provider
            == provider_id
        )
        provider = get_api_provider(provider_id)
        assert ("image OCR isn't available" in dialog.status_label.text()) is (
            not provider.supports_vision
        )
        assert provider.environment_variable in dialog.status_label.text()
    finally:
        dialog.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize(
    ("provider_id", "base_url", "options"),
    [
        (
            DEEPSEEK_API_PROVIDER,
            "https://api.deepseek.com",
            {
                "model": "deepseek-v4-flash",
                "extra_body": {"thinking": {"type": "disabled"}},
            },
        ),
        (
            OPENROUTER_API_PROVIDER,
            "https://openrouter.ai/api/v1",
            {
                "model": "deepseek/deepseek-v4.1-flash-1214",
                "extra_body": OPENROUTER_PRESET_OPTIONS,
            },
        ),
    ],
)
def test_create_api_client_uses_selected_provider_endpoint(
    app, monkeypatch, provider_id, base_url, options
):
    calls = []
    http_client_calls = []
    limits_calls = []
    expected_client = object()
    expected_http_client = object()
    expected_limits = object()

    def fake_openai(**kwargs):
        calls.append(kwargs)
        return expected_client

    def fake_http_client(**kwargs):
        http_client_calls.append(kwargs)
        return expected_http_client

    def fake_limits(**kwargs):
        limits_calls.append(kwargs)
        return expected_limits

    monkeypatch.setattr(app, "OpenAI", fake_openai)
    monkeypatch.setattr(app, "DefaultHttpxClient", fake_http_client)
    monkeypatch.setattr(app, "Limits", fake_limits)

    result = app.create_api_client("provider-test-key", provider_id)

    assert result is expected_client
    assert calls == [
        {
            "api_key": "provider-test-key",
            "base_url": base_url,
            "timeout": app.REQUEST_TIMEOUT_SECONDS,
            "max_retries": 0,
            "http_client": expected_http_client,
        }
    ]
    assert limits_calls == [
        {
            "max_connections": 1000,
            "max_keepalive_connections": 100,
            "keepalive_expiry": app.HTTP_KEEPALIVE_SECONDS,
        }
    ]
    assert http_client_calls == [
        {
            "timeout": app.REQUEST_TIMEOUT_SECONDS,
            "limits": expected_limits,
        }
    ]
    provider = get_api_provider(provider_id)
    assert app.chat_completion_options(provider) == options


@pytest.mark.parametrize(
    ("provider_id", "model"),
    [
        (GPTSAPI_API_PROVIDER, "gpt-5.4-nano"),
        (OPENROUTER_API_PROVIDER, "openai/gpt-6-luna"),
    ],
)
def test_streaming_options_request_sse_without_redundant_reasoning(
    app, provider_id, model
):
    base_url = get_api_provider(provider_id).base_url
    provider = get_api_provider(
        provider_id, ApiProviderConfig(base_url, model, True, False)
    )

    assert app.chat_completion_options(provider) == {
        "model": model,
    }
    assert app.chat_completion_options(provider, streaming=True) == {
        "model": model,
        "extra_headers": {"Accept": "text/event-stream"},
    }


def test_openrouter_reasoning_option_reaches_the_wire(app):
    captured = {}
    default = get_api_provider(OPENROUTER_API_PROVIDER)
    provider = get_api_provider(
        OPENROUTER_API_PROVIDER,
        ApiProviderConfig(default.base_url, default.model, True, True, default.routing),
    )

    def handler(request):
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"data: [DONE]\n\n",
        )

    api_client = SdkOpenAI(
        api_key="sk-wire-contract-test",
        base_url=provider.base_url,
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    try:
        list(api_client.chat.completions.create(
            messages=[{"role": "user", "content": "hello"}],
            stream=True,
            **app.chat_completion_options(provider, streaming=True),
        ))
    finally:
        api_client.close()

    assert captured["body"]["reasoning"] == {"effort": "none"}
    assert "thinking" not in captured["body"]
    assert captured["body"]["provider"] == {
        "order": ["morph/fp8", "particle-ai/us", "deepinfra/fp8"],
        "allow_fallbacks": True,
        "zdr": True,
    }
    assert captured["body"]["service_tier"] == "default"


def test_created_client_warms_its_connection_without_credentials(app, monkeypatch):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(404)

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(app, "DefaultHttpxClient", lambda **_kwargs: http_client)
    monkeypatch.setattr(app, "OpenAI", SdkOpenAI)
    api_client = app.create_api_client("sk-never-sent-by-warm-up", OPENROUTER_API_PROVIDER)
    try:
        warmer = app.connection_warmer(api_client)
        assert warmer is not None
        assert warmer.warm()
        assert warmer.wait(5)
    finally:
        api_client.close()

    assert [(request.method, str(request.url)) for request in requests] == [
        ("HEAD", "https://openrouter.ai/api/v1")
    ]
    assert "authorization" not in requests[0].headers
    assert requests[0].content == b""


@pytest.mark.parametrize("provider_id", [GPTSAPI_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_streaming_options_reach_the_wire_as_mobile_compatible_sse(app, provider_id):
    captured = {}
    provider = get_api_provider(provider_id)

    def handler(request):
        captured["url"] = str(request.url)
        captured["accept"] = request.headers.get("accept")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=b"data: [DONE]\n\n",
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    api_client = SdkOpenAI(
        api_key="sk-wire-contract-test",
        base_url=provider.base_url,
        max_retries=0,
        http_client=http_client,
    )
    try:
        stream = api_client.chat.completions.create(
            messages=[{"role": "user", "content": "hello"}],
            stream=True,
            **app.chat_completion_options(
                provider,
                streaming=True,
            ),
        )
        list(stream)
    finally:
        api_client.close()

    assert captured == {
        "url": provider.base_url + "/chat/completions",
        "accept": "text/event-stream",
        "body": {
            "messages": [{"role": "user", "content": "hello"}],
            "model": provider.model,
            "stream": True,
            **sent_with(provider_id),
        },
    }


@pytest.mark.parametrize(
    ("provider_id", "environment_variable", "credential_target"),
    [
        (DEEPSEEK_API_PROVIDER, "DEEPSEEK_API_KEY", "SnipDoTranslate/DeepSeek"),
        (OPENROUTER_API_PROVIDER, "OPENROUTER_API_KEY", "SnipDoTranslate/OpenRouter"),
    ],
)
def test_initialize_provider_credentials_uses_separate_sources(
    app,
    monkeypatch,
    tmp_path: Path,
    provider_id,
    environment_variable,
    credential_target,
):
    store = object()
    resolutions = []
    configurations = []
    events = []
    monkeypatch.setenv("GPTSAPI_API_KEY", "wrong-default-provider-key")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "wrong-other-provider-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "wrong-other-provider-key")
    monkeypatch.setenv(environment_variable, "selected-provider-env-key")
    monkeypatch.setattr(
        app,
        "create_credential_store",
        lambda provider: (
            store
            if provider == provider_id
            else pytest.fail("unexpected provider")
        ),
    )

    def fake_resolve(environment_key, selected_store, legacy_dirs):
        resolutions.append((environment_key, selected_store, legacy_dirs))
        return SimpleNamespace(
            key="selected-provider-env-key",
            source="environment",
            persisted=False,
            migrated=False,
        )

    monkeypatch.setattr(app, "resolve_api_key", fake_resolve)
    monkeypatch.setattr(
        app,
        "configure_api_client",
        lambda key, provider: configurations.append((key, provider)) or True,
    )
    monkeypatch.setattr(app, "record_event", events.append)

    result = app.initialize_credentials(
        _app_paths(tmp_path),
        provider_id,
    )

    assert result is store
    assert resolutions == [("selected-provider-env-key", store, ())]
    assert configurations == [
        ("selected-provider-env-key", provider_id)
    ]
    assert events == [app.AppEvent.CREDENTIAL_AVAILABLE]
    assert get_api_provider(provider_id).credential_target == credential_target


def test_only_gptsapi_looks_for_the_old_key_file(app, monkeypatch, tmp_path: Path):
    legacy = []
    monkeypatch.setattr(app, "create_credential_store", lambda _provider: object())

    def fake_resolve(_environment_key, _store, legacy_dirs):
        legacy.append(legacy_dirs)
        return SimpleNamespace(key="", source="none", persisted=False, migrated=False)

    monkeypatch.setattr(app, "resolve_api_key", fake_resolve)
    monkeypatch.setattr(app, "record_event", lambda _event: None)
    paths = _app_paths(tmp_path)

    app.initialize_credentials(paths, GPTSAPI_API_PROVIDER)
    app.initialize_credentials(paths, OPENROUTER_API_PROVIDER)

    assert legacy == [paths.legacy_dirs, ()]


@pytest.mark.parametrize("provider_id", [GPTSAPI_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_translation_thread_keeps_creation_time_api_runtime(
    app,
    qapp,
    provider_id,
):
    old_calls = []
    new_calls = []

    class CompletionsStub:
        def __init__(self, calls):
            self.calls = calls

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return []

    old_client = SimpleNamespace(
        chat=SimpleNamespace(completions=CompletionsStub(old_calls))
    )
    new_client = SimpleNamespace(
        chat=SimpleNamespace(completions=CompletionsStub(new_calls))
    )
    app.activate_api_runtime(provider_id, old_client)
    thread = app.TranslationThread("runtime snapshot")
    app.activate_api_runtime(DEEPSEEK_API_PROVIDER, new_client)

    thread.run()

    assert len(old_calls) == 1
    assert old_calls[0]["model"] == get_api_provider(provider_id).model
    assert old_calls[0]["extra_headers"] == {"Accept": "text/event-stream"}
    assert "reasoning_effort" not in old_calls[0]
    assert old_calls[0].get("extra_body", {}) == sent_with(provider_id)
    assert new_calls == []


@pytest.mark.parametrize(
    ("text", "source_lang", "target_lang", "expected"),
    [
        ("A direct English sentence.", "auto", "default", "en2zh"),
        ("这是一段直接的中文。", "auto", "default", "zh2en"),
        ("これは日本語です。", "auto", "default", "en2zh"),
        ("이것은 한국어입니다.", "auto", "default", "en2zh"),
        ("Это русское предложение.", "auto", "default", "en2zh"),
        (
            "This English sentence explains 和 as a conjunction.",
            "auto",
            "default",
            "en2zh",
        ),
        (
            "这段中文提到カタカナ但主体仍是中文。",
            "auto",
            "default",
            "zh2en",
        ),
        ("mixed text", "zh", "default", "zh2en"),
        ("混合 text", "en", "default", "en2zh"),
        ("任意文本", "auto", "en", "zh2en"),
        ("any text", "auto", "zh", "en2zh"),
        ("any text", "auto", "ja", "auto"),
    ],
)
def test_auto_translation_direction_is_resolved_locally(
    app,
    text,
    source_lang,
    target_lang,
    expected,
):
    assert app.resolve_auto_translation_mode(
        text,
        source_lang,
        target_lang,
    ) == expected


def test_auto_prompt_uses_one_explicit_destination(app, qapp):
    english_prompt = app.TranslationThread(
        "A direct English sentence.",
        "auto",
    ).build_prompt()
    chinese_prompt = app.TranslationThread(
        "这是一段直接的中文。",
        "auto",
    ).build_prompt()

    assert "翻译成地道的简体中文" in english_prompt
    assert "翻译成地道的英文" in chinese_prompt
    for prompt in (english_prompt, chinese_prompt):
        assert "请先自动识别下方原文的主要语言" not in prompt
        assert "如果原文主要是中文" not in prompt


def test_dictionary_prompt_requires_clear_markdown_sections(app, qapp):
    prompt = app.TranslationThread(
        "serendipity",
        "dictionary",
        "en",
        "zh",
    ).build_prompt()

    assert "不要使用 markdown 语法" not in prompt.lower()
    assert "原文语言：English" in prompt
    assert "释义/对应表达语言：中文" in prompt
    assert "# {待查词条}" in prompt
    assert "> **语言**：{原文语言}" in prompt
    assert "> **读音**：" in prompt
    assert "## 对应表达" in prompt
    assert "## 释义" in prompt
    assert "## 用法" in prompt
    assert "## 例句" in prompt
    assert "不要使用 Markdown 表格、代码块" in prompt
    assert prompt.index("## 对应表达") < prompt.index("## 释义")
    assert prompt.index("## 释义") < prompt.index("## 用法")
    assert prompt.index("## 用法") < prompt.index("## 例句")


def test_dictionary_markdown_renders_as_distinct_sections(app, qapp):
    markdown = """# serendipity

> **语言**：English
>
> **读音**：/ˌserənˈdɪpəti/

## 对应表达
1. **意外发现美好事物的能力** — 常用对应表达

## 释义
- **名词**：意外发现有价值或美好事物的机缘。

## 用法
- **常见搭配**：pure serendipity
- **语气与场景**：中性，常用于积极语境。

## 例句
1. We met by serendipity.
   - **译文**：我们因缘际会地相遇了。
"""
    widget = app.QTextEdit()
    window = SimpleNamespace(
        apply_markdown_document_style=lambda *_args: None,
        compact_markdown_list_indents=lambda *_args: None,
        apply_markdown_block_formats=lambda *_args: None,
    )

    assert app.TranslationWindow.render_markdown_text(
        window,
        widget,
        markdown,
        "result",
    ) is True

    headings = []
    block = widget.document().firstBlock()
    while block.isValid():
        level = block.blockFormat().headingLevel()
        if level:
            headings.append((level, block.text()))
        block = block.next()

    assert headings == [
        (1, "serendipity"),
        (2, "对应表达"),
        (2, "释义"),
        (2, "用法"),
        (2, "例句"),
    ]
    assert "语言：English" in widget.toPlainText()
    assert "译文：我们因缘际会地相遇了。" in widget.toPlainText()


def test_translation_shows_bold_beside_chinese_punctuation(app, qapp):
    markdown = (
        "**注意：**请勿关闭。这是**“引号”**文字和**粗体**。\n\n"
        "Keep **this** bold and *this* italic."
    )
    widget = app.QTextEdit()
    window = SimpleNamespace(
        apply_markdown_document_style=lambda *_args: None,
        compact_markdown_list_indents=lambda *_args: None,
        apply_markdown_block_formats=lambda *_args: None,
    )

    assert app.TranslationWindow.render_markdown_text(
        window, widget, markdown, "result",
    ) is True

    runs = []
    block = widget.document().begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            fmt = fragment.charFormat()
            if fmt.fontWeight() >= app.QFont.Weight.DemiBold.value:
                runs.append(("bold", fragment.text()))
            elif fmt.fontItalic():
                runs.append(("italic", fragment.text()))
            iterator += 1
        block = block.next()

    assert runs == [
        ("bold", "注意："),
        ("bold", "“引号”"),
        ("bold", "粗体"),
        ("bold", "this"),
        ("italic", "this"),
    ]
    assert "*" not in widget.toPlainText()
    # The spaces that told Qt which way each mark faces are gone again.
    assert "请勿关闭。这是“引号”文字和粗体。" in widget.toPlainText()


@pytest.mark.parametrize(
    "text",
    (
        "serendipity",
        "machine learning",
        "机器学习",
    ),
)
def test_auto_mode_uses_dictionary_for_short_lookup_terms(app, text):
    window = SimpleNamespace(
        content_mode_override="auto",
        current_dictionary_languages=lambda: ("auto", "default"),
    )

    assert app.TranslationWindow.resolve_effective_mode(
        window,
        text,
    ) == "dictionary"


@pytest.mark.parametrize(
    ("text", "expected"),
    (
        ("A direct English sentence.", "en2zh"),
        ("这是一段直接的中文。", "zh2en"),
        ("first line\nsecond line", "en2zh"),
        ("# Title", "en2zh"),
        ("123", "en2zh"),
    ),
)
def test_auto_mode_keeps_sentences_and_multiline_text_in_translation(
    app,
    text,
    expected,
):
    window = SimpleNamespace(
        content_mode_override="auto",
        current_dictionary_languages=lambda: ("auto", "default"),
    )

    assert app.TranslationWindow.resolve_effective_mode(window, text) == expected


def test_explicit_dictionary_mode_always_forces_lookup(app):
    window = SimpleNamespace(
        content_mode_override="dictionary",
        current_dictionary_languages=lambda: ("auto", "default"),
    )

    window.content_mode_override = "dictionary"
    assert app.TranslationWindow.resolve_effective_mode(
        window,
        "This is a complete sentence that would normally be translated.",
    ) == "dictionary"


def test_content_mode_toggle_has_only_auto_and_explicit_dictionary(app):
    labels = []
    refreshes = []
    starts = []
    window = SimpleNamespace(
        content_mode_override="auto",
        source_mode="manual",
        txt_origin=SimpleNamespace(toPlainText=lambda: "serendipity"),
        update_content_mode_button_text=lambda: labels.append(
            window.content_mode_override
        ),
        apply_manual_mode_ui=lambda *, reset_content: refreshes.append(
            reset_content
        ),
        start_manual_translation=lambda: starts.append(
            window.content_mode_override
        ),
    )

    app.TranslationWindow.toggle_content_mode(window)
    app.TranslationWindow.toggle_content_mode(window)

    assert labels == ["dictionary", "auto"]
    assert refreshes == [False, False]
    assert starts == ["dictionary", "auto"]


def test_dictionary_language_change_reruns_nonempty_manual_text(app):
    events = []
    window = SimpleNamespace(
        source_mode="manual",
        txt_origin=SimpleNamespace(toPlainText=lambda: "serendipity"),
        current_dictionary_languages=lambda: events.append("languages")
        or ("en", "zh"),
        apply_manual_mode_ui=lambda *, reset_content: events.append(
            ("refresh", reset_content)
        ),
        start_manual_translation=lambda: events.append("start"),
    )

    app.TranslationWindow.on_dictionary_language_changed(window, 1)

    assert events == ["languages", ("refresh", False), "start"]


def test_manual_mode_changes_do_not_rerun_empty_text(app):
    starts = []
    window = SimpleNamespace(
        content_mode_override="auto",
        source_mode="manual",
        txt_origin=SimpleNamespace(toPlainText=lambda: " \n "),
        update_content_mode_button_text=lambda: None,
        current_dictionary_languages=lambda: ("auto", "default"),
        apply_manual_mode_ui=lambda *, reset_content: None,
        start_manual_translation=lambda: starts.append(True),
    )

    app.TranslationWindow.toggle_content_mode(window)
    app.TranslationWindow.on_dictionary_language_changed(window, 1)

    assert starts == []


@pytest.fixture
def edit_window(app, monkeypatch, qapp, tmp_path):
    class Signal:
        def __init__(self):
            self.callbacks = []

        def connect(self, callback):
            self.callbacks.append(callback)

        def emit(self, *args):
            for callback in self.callbacks:
                callback(*args)

    workers = []

    class TranslationWorker:
        def __init__(self, text, mode, *_args):
            self.text = text
            self.mode = mode
            self.running = False
            self.stop_requested = False
            self.chunk_received = Signal()
            self.finished = Signal()
            workers.append(self)

        def start(self):
            self.running = True

        def isRunning(self):
            return self.running

        def request_stop(self):
            self.stop_requested = True

        def wait(self, _timeout):
            # Leave queued worker signals deliverable after cancellation.
            self.running = False
            return True

        def complete(self):
            self.running = False
            self.finished.emit(True, "")

    monkeypatch.setattr(app, "TranslationThread", TranslationWorker)
    monkeypatch.setattr(app, "record_event", lambda _event: None)
    monkeypatch.setattr(app.TranslationWindow, "setup_tray_icon", lambda self: None)
    monkeypatch.setattr(
        app.TranslationWindow, "setup_translation_shortcut", lambda self: None
    )
    monkeypatch.setattr(app.TranslationWindow, "force_show_window", lambda self: None)
    monkeypatch.setattr(
        app.TranslationWindow, "notify_translation_completed", lambda self: None
    )
    monkeypatch.setattr(
        app.TranslationWindow, "ensure_api_key", lambda self, **_kwargs: True
    )
    window = app.TranslationWindow(_app_paths(tmp_path), object())
    try:
        yield window, workers
    finally:
        window.cancel_current_translation()
        window.update_notifications.stop()
        window.deleteLater()
        qapp.processEvents()


def test_translation_with_math_warms_formula_rendering_in_background(
    app, edit_window, monkeypatch
):
    window, workers = edit_window
    warmups = []
    monkeypatch.setattr(app, "warm_up_math_rendering", lambda: warmups.append(True))

    assert window.handle_new_request("A plain sentence to translate.")
    assert warmups == []
    assert window.handle_new_request(r"Energy is \(E=mc^2\) in this frame.")
    assert warmups == [True]
    assert len(workers) == 2


def test_translation_starts_connection_keep_warm_checks(app, edit_window, monkeypatch):
    window, _workers = edit_window
    refreshes = []

    class Warmer:
        def keep_warm(self):
            refreshes.append(True)
            return len(refreshes) < 2

    monkeypatch.setattr(app, "connection_warmer", lambda _client: Warmer())
    assert not window.connection_refresh_timer.isActive()

    assert window.handle_new_request("A plain sentence to translate.")
    assert window.connection_refresh_timer.isActive()
    assert window.connection_refresh_timer.interval() == app.CONNECTION_REFRESH_CHECK_MS
    window.refresh_api_connection()
    assert window.connection_refresh_timer.isActive()
    window.refresh_api_connection()
    assert not window.connection_refresh_timer.isActive()


def test_stream_renders_markdown_at_once_then_throttles(app, edit_window, monkeypatch):
    window, workers = edit_window
    monkeypatch.setattr(app, "LIVE_RENDER_INTERVAL_SECONDS", 60.0)
    assert window.handle_new_request("serendipity")
    monkeypatch.setattr(
        app, "record_event", lambda _event: pytest.fail("chunks must not log to disk"),
    )

    workers[-1].chunk_received.emit("# serendipity\n\n> **语言**：英语")
    assert window.txt_result.toPlainText() == "serendipity\n语言：英语"

    workers[-1].chunk_received.emit("\n\n## 对应表达")
    assert window.live_render_timer.isActive()
    assert "对应表达" not in window.txt_result.toPlainText()
    window.on_live_render_timer()
    assert window.txt_result.toPlainText().endswith("\n对应表达")
    assert not window.live_render_timer.isActive()


@pytest.mark.parametrize(
    ("source", "dictionary"),
    [("serendipity", True), ("A plain sentence to translate.", False)],
)
def test_stream_and_final_render_keep_the_reader_in_place(
    app, edit_window, qapp, source, dictionary
):
    window, workers = edit_window
    window.show()
    qapp.processEvents()
    assert window.handle_new_request(source)
    assert (window.active_translation_mode == "dictionary") is dictionary

    workers[-1].chunk_received.emit(
        "# 结果\n\n" + "".join(f"- **第 {index} 项**：说明\n" for index in range(60))
    )
    qapp.processEvents()
    scroll_bar = window.txt_result.verticalScrollBar()
    assert scroll_bar.maximum() > 0
    assert scroll_bar.value() == 0

    scroll_bar.setValue(scroll_bar.maximum() // 2)
    position = scroll_bar.value()
    workers[-1].chunk_received.emit("- **第 60 项**：说明\n")
    window.flush_live_translation()
    qapp.processEvents()
    assert "第 60 项" in window.txt_result.toPlainText()
    assert scroll_bar.value() == position

    workers[-1].complete()
    qapp.processEvents()
    assert window.btn_copy.isEnabled()
    assert scroll_bar.value() == position


def test_scroll_handle_can_be_dragged_while_text_streams_in(app, edit_window, qapp):
    window, workers = edit_window
    window.show()
    qapp.processEvents()
    assert window.handle_new_request("A plain sentence to translate.")
    workers[-1].chunk_received.emit("A paragraph of the translation.\n\n" * 60)
    qapp.processEvents()
    bar = window.txt_result.verticalScrollBar()

    def mouse(kind, y):
        position = QPointF(bar.width() - 4, y)
        QApplication.sendEvent(bar, QMouseEvent(
            kind, position, QPointF(bar.mapToGlobal(position)),
            Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        ))

    mouse(QEvent.Type.MouseButtonPress, 14)
    values = [bar.value()]
    for step in range(1, 5):
        workers[-1].chunk_received.emit("Another paragraph.\n\n")
        window.flush_live_translation()
        mouse(QEvent.Type.MouseMove, 14 + 5 * step)
        values.append(bar.value())

    assert values[0] == 0
    assert values == sorted(set(values))
    mouse(QEvent.Type.MouseButtonRelease, 34)
    window.hide()


def test_a_list_starting_under_a_paragraph_does_not_flash_a_heading(app, edit_window):
    window, workers = edit_window
    assert window.handle_new_request("A plain sentence to translate.")

    def heading_levels():
        document = window.txt_result.document()
        blocks = (document.findBlockByNumber(n) for n in range(document.blockCount()))
        return [block.blockFormat().headingLevel() for block in blocks]

    workers[-1].chunk_received.emit("Three steps:")
    for chunk in ("\n-", " ", "first", "\n-"):
        workers[-1].chunk_received.emit(chunk)
        window.flush_live_translation()
        assert not any(heading_levels())
    assert window.txt_result.toPlainText() == "Three steps:\nfirst"

    # A finished translation shows as written, underlined headings included.
    workers[-1].chunk_received.emit(" second\n\nTitle\n---")
    workers[-1].complete()
    assert heading_levels()[-1] == 2


def test_text_does_not_wrap_anew_when_the_result_fills_its_box(app, edit_window, qapp):
    window, workers = edit_window
    window.show()
    qapp.processEvents()
    assert window.handle_new_request("A plain sentence to translate.")
    workers[-1].chunk_received.emit("A paragraph of the translation.\n\n")
    qapp.processEvents()
    bar = window.txt_result.verticalScrollBar()
    width = window.txt_result.viewport().width()
    assert bar.maximum() == 0

    workers[-1].chunk_received.emit("A paragraph of the translation.\n\n" * 60)
    window.flush_live_translation()
    qapp.processEvents()

    assert bar.maximum() > 0
    assert window.txt_result.viewport().width() == width
    window.hide()


@pytest.mark.parametrize("ending", ["complete", "stop", "failure", "edit"])
def test_a_streamed_table_grows_by_whole_rows(app, edit_window, ending):
    window, workers = edit_window
    assert window.handle_new_request("A plain sentence to translate.")

    def streamed(chunk):
        workers[-1].chunk_received.emit(chunk)
        window.flush_live_translation()
        return window.txt_result.toPlainText().split()

    # Until there is something to show, the box says what it waits for.
    assert streamed("| Name | Value |\n| --- |") == []
    assert window.result_busy.is_active()
    assert streamed(" --- |\n| alpha | one |\n| be") == ["Name", "Value", "alpha", "one"]
    assert not window.result_busy.is_active()

    # However it ends, what arrived of the last row shows as well.
    if ending == "complete":
        workers[-1].complete()
    elif ending == "stop":
        window.stop_translation()
    elif ending == "failure":
        workers[-1].finished.emit(False, "network down")
    else:
        window.btn_edit_origin.click()
    assert window.txt_result.toPlainText().split() == ["Name", "Value", "alpha", "one", "be"]


def test_live_render_shows_formula_source_until_the_final_render(
    app, edit_window, monkeypatch
):
    window, workers = edit_window
    rendered = []
    monkeypatch.setattr(app, "warm_up_math_rendering", lambda: None)
    monkeypatch.setattr(
        app,
        "render_math_fragments_in_document",
        lambda _widget, fragments, **_kwargs: (
            rendered.append(len(fragments)) or SimpleNamespace(fallback=0)
        ),
    )
    assert window.handle_new_request("A plain sentence to translate.")

    workers[-1].chunk_received.emit(r"能量为 \(E=mc^2\)。")
    assert window.txt_result.toPlainText() == r"能量为 \(E=mc^2\)。"
    assert rendered == []

    workers[-1].complete()
    assert rendered == [1]


@pytest.mark.parametrize("interruption", ["failure", "edit"])
def test_interrupted_stream_shows_every_received_chunk(
    app, edit_window, monkeypatch, interruption
):
    window, workers = edit_window
    monkeypatch.setattr(app, "LIVE_RENDER_INTERVAL_SECONDS", 60.0)
    assert window.handle_new_request("The selected original sentence.")
    workers[-1].chunk_received.emit("Partial")
    workers[-1].chunk_received.emit(" translation")
    assert window.live_render_timer.isActive()

    if interruption == "failure":
        workers[-1].finished.emit(False, "network down")
        assert window.lbl_notice.text() == "Translation failed: network down"
    else:
        window.btn_edit_origin.click()

    assert window.txt_result.toPlainText() == "Partial translation"
    assert not window.live_render_timer.isActive()


@pytest.mark.parametrize("use_pending_text", [True, False])
def test_edit_selection_preserves_source_syntax_and_completed_result(
    app, edit_window, qapp, use_pending_text
):
    window, workers = edit_window
    source = "# Source\n\n- **Bold item**\n\nEnergy: $E=mc^2$."
    result = "# Translation\n\n- **Translated item**\n\nEnergy: $E=mc^2$."
    assert window.handle_new_request(source)
    workers[-1].chunk_received.emit(result)
    workers[-1].complete()
    rendered_result = window.txt_result.toHtml()
    assert window.txt_origin.toPlainText() != source
    assert not window.btn_edit_origin.isHidden()
    assert not window.btn_clear_origin.isHidden()
    if not use_pending_text:
        window.pending_snipdo_text = ""

    window.show()
    qapp.processEvents()
    clear_position = window.btn_clear_origin.pos()
    # Clear holds the corner; Edit sits just to its right.
    assert window.btn_edit_origin.x() > window.btn_clear_origin.geometry().right()
    assert window.btn_edit_origin.y() == window.btn_clear_origin.y()
    window.btn_edit_origin.click()
    qapp.processEvents()

    assert window.source_mode == "manual"
    assert not window.txt_origin.isReadOnly()
    # The Markdown shows as formatting, with the marks of the heading the
    # caret is on; the source comes back untouched.
    assert window.txt_origin.source_text() == source
    assert window.txt_origin.toPlainText().splitlines() == [
        "# Source", "Bold item", "Energy: $E=mc^2$."
    ]
    assert window.txt_origin.document().begin().blockFormat().headingLevel() == 1
    assert window.txt_result.isReadOnly()
    assert window.txt_result.toHtml() == rendered_result
    assert window.full_translation == result
    assert window.result_opacity_effect.isEnabled()
    assert 0 < window.result_opacity_effect.opacity() < 1
    assert window.btn_edit_origin.isHidden()
    assert not window.btn_clear_origin.isHidden()
    assert window.btn_clear_origin.pos() == clear_position
    assert window.btn_clear_origin.isEnabled()
    assert not window.btn_translate.isHidden()
    assert window.btn_translate.isEnabled()
    assert window.btn_translate.text() == "Translate (Ctrl+Enter)"
    assert not window.btn_copy.isEnabled()


def test_pasted_rich_text_is_translated_as_markdown(edit_window):
    window, workers = edit_window
    mime = QMimeData()
    mime.setHtml(
        '<h2 style="font-size:30px;color:red">Notes</h2>'
        '<ul><li><span style="font-weight:700;font-family:Georgia">First</span>'
        " point</li><li>Second</li></ul>"
    )
    mime.setText("Notes First point Second")
    window.txt_origin.insertFromMimeData(mime)

    assert window.txt_origin.toPlainText() == "Notes\nFirst point\nSecond"
    window.start_manual_translation()

    assert workers[-1].text == "## Notes\n\n- **First** point\n- Second"
    assert window.current_request_is_structured
    assert window.original_paragraphs == ["## Notes", "- **First** point", "- Second"]


_PAST_ENTRIES = [
    {"time": "2026-11-12 14:02:11", "mode": "en2zh",
     "source": "Attention cost grows with length.", "result": "注意力开销随长度增长。"},
    {"time": "2026-11-11 22:18:40", "mode": "zh2en",
     "source": "请把合同发给法务部门。", "result": "Please send the contract to legal."},
]


def _history_rows(panel):
    return [
        panel.list.item(row) for row in range(panel.list.count())
        if panel.list.item(row).data(Qt.ItemDataRole.UserRole) is not None
    ]


def test_history_opens_beside_the_window_and_the_translation_keeps_running(
    edit_window, qapp
):
    window, workers = edit_window
    window.translation_history = [dict(entry) for entry in _PAST_ENTRIES]
    window.show()
    qapp.processEvents()
    window.txt_origin.setPlainText("这是第一句。")
    window.start_manual_translation()
    worker = workers[-1]
    worker.chunk_received.emit("This is the first")

    window.btn_history.click()
    qapp.processEvents()
    panel = window.history_panel

    # A window of its own beside this one, rather than a menu or an overlay.
    assert panel.isVisible()
    assert panel.isWindow()
    assert panel.parentWidget() is window
    assert window.btn_history.isChecked()
    assert panel.frameGeometry().top() == window.frameGeometry().top()
    assert "Translation keeps running" in panel.status.text()

    # Reading an entry leaves the window and the translation alone.
    row = _history_rows(panel)[1]
    QTest.mouseClick(
        panel.list.viewport(), Qt.MouseButton.LeftButton,
        pos=panel.list.visualItemRect(row).center(),
    )
    assert panel.result_view.toPlainText() == "Please send the contract to legal."
    assert not worker.stop_requested
    assert window.trans_thread is worker
    assert window.txt_origin.source_text() == "这是第一句。"

    worker.chunk_received.emit(" sentence.")
    worker.complete()
    qapp.processEvents()

    # It lands at the top of History while the entry stays open to read.
    assert window.translation_history[0]["result"] == "This is the first sentence."
    assert panel.shown_entry()["source"] == "请把合同发给法务部门。"
    panel.show_list()
    assert _history_rows(panel)[0].data(Qt.ItemDataRole.UserRole) == 0
    assert "Finished translation added to the top" in panel.status.text()

    window.btn_history.click()
    assert panel.isHidden()
    assert not window.btn_history.isChecked()
    window.hide()


def test_opening_a_history_entry_asks_before_it_stops_a_translation(edit_window, qapp):
    window, workers = edit_window
    window.translation_history = [dict(entry) for entry in _PAST_ENTRIES]
    window.show()
    window.txt_origin.setPlainText("这是第一句。")
    window.start_manual_translation()
    worker = workers[-1]
    window.btn_history.click()
    panel = window.history_panel
    panel.show_entry(window.translation_history[0])

    panel.btn_open.click()
    assert not worker.stop_requested
    assert not panel.open_bar.isHidden()

    panel.open_bar.yes.click()
    qapp.processEvents()

    assert worker.stop_requested
    # History stays open beside the window, to keep referring to.
    assert panel.isVisible()
    assert window.btn_history.isChecked()
    assert window.txt_origin.source_text() == "Attention cost grows with length."
    assert window.full_translation == "注意力开销随长度增长。"
    window.hide()


def test_history_stays_open_for_a_new_selection_and_closes_with_the_window(
    edit_window, qapp
):
    window, _workers = edit_window
    window.translation_history = [dict(entry) for entry in _PAST_ENTRIES]
    window.show()
    window.btn_history.click()
    assert window.history_panel.isVisible()

    assert window.handle_new_request("A selected sentence to translate.")
    assert window.history_panel.isVisible()
    assert window.btn_history.isChecked()

    window.btn_hide.click()
    assert window.history_panel.isHidden()
    assert not window.btn_history.isChecked()
    window.show()
    qapp.processEvents()
    assert window.history_panel.isHidden()
    window.hide()


def test_typing_in_the_window_leaves_history_open(edit_window, qapp):
    window, _workers = edit_window
    window.translation_history = [dict(entry) for entry in _PAST_ENTRIES]
    window.show()
    qapp.processEvents()
    panel = window.history_panel

    window.btn_history.click()
    assert panel.isVisible()
    # Clicking and typing in the source box leaves History open beside it.
    QTest.mouseClick(window.txt_origin.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(8, 8))
    QTest.keyClicks(window.txt_origin, "Typed beside History")
    assert panel.isVisible()
    assert window.btn_history.isChecked()
    assert window.txt_origin.source_text() == "Typed beside History"

    # The History button opens and closes it; so does its own close button.
    QTest.mouseClick(window.btn_history, Qt.MouseButton.LeftButton)
    assert panel.isHidden()
    assert not window.btn_history.isChecked()
    QTest.mouseClick(window.btn_history, Qt.MouseButton.LeftButton)
    assert panel.isVisible()
    panel.close()
    assert panel.isHidden()
    assert not window.btn_history.isChecked()
    window.hide()


def test_history_follows_the_window_it_sits_beside(edit_window, qapp):
    window, _workers = edit_window
    window.show()
    qapp.processEvents()
    window.btn_history.click()
    panel = window.history_panel

    window.move(window.x() + 25, window.y() + 15)
    qapp.processEvents()

    assert panel.frameGeometry().top() == window.frameGeometry().top()
    window.hide()


def test_clearing_history_from_the_panel_empties_the_file(edit_window, qapp):
    window, _workers = edit_window
    window.translation_history = [dict(entry) for entry in _PAST_ENTRIES]
    window.save_translation_history()
    window.show()
    window.btn_history.click()
    panel = window.history_panel

    panel.btn_clear.click()
    panel.clear_bar.yes.click()

    assert window.translation_history == []
    assert json.loads(window.app_paths.history_path.read_text(encoding="utf-8")) == []
    assert not panel.empty.isHidden()
    assert panel.empty.text() == "Translations you finish show up here"
    window.hide()


def test_history_entry_with_markdown_keeps_its_source(edit_window):
    window, workers = edit_window
    source = "# Heading\n\n* starred item\n\nEnergy: $a_1*b$."
    window.load_history_entry({"source": source, "result": "# 标题\n\n* 星号项"})

    assert window.txt_origin.document().begin().blockFormat().headingLevel() == 1
    assert window.txt_origin.source_text() == source
    assert window.alignment_feature_enabled()

    window.start_manual_translation()
    assert workers[-1].text == source


def test_main_views_and_dropdowns_use_the_slim_controls(app, edit_window):
    window, _workers = edit_window

    for view in (window.txt_origin, window.txt_result, window.txt_back_translation):
        # Each view replaces its style sheet; the scroll bar keeps its own.
        assert isinstance(view.verticalScrollBar(), ModernScrollBar)
        assert view.verticalScrollBar().styleSheet()
    for combo in (window.cbo_dictionary_source, window.cbo_dictionary_target):
        assert isinstance(combo, app.DropdownComboBox)
        assert app.DROPDOWN_STYLE in combo.styleSheet()


def test_settings_dropdowns_and_lists_use_the_slim_controls(app, qapp):
    dialog = app.SettingsDialog(
        DEFAULT_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        gc.collect()  # The custom parts must outlive their temporary wrappers.
        for combo in (dialog.language_combo, dialog.api_provider_combo, dialog.model_combo):
            assert isinstance(combo, app.DropdownComboBox)
            assert isinstance(combo.view().verticalScrollBar(), ModernScrollBar)
        suggestions = dialog.model_combo.completer().popup()
        assert isinstance(suggestions.verticalScrollBar(), ModernScrollBar)
        assert type(suggestions.itemDelegate()) is QStyledItemDelegate
        assert isinstance(dialog.changelog_view.verticalScrollBar(), ModernScrollBar)
    finally:
        dialog.deleteLater()
        qapp.processEvents()


def test_card_shadow_is_rendered_once_per_size_instead_of_every_frame(
    app, edit_window, monkeypatch, qapp
):
    window, _workers = edit_window
    renders = []
    render = app.render_card_shadow

    def counting_render(*args):
        renders.append(args)
        return render(*args)

    monkeypatch.setattr(app, "render_card_shadow", counting_render)
    window.show()
    qapp.processEvents()

    # As a graphics effect, the shadow redrew and blurred the card every scroll frame.
    assert window.card_frame.graphicsEffect() is None
    card = window.card_frame.geometry()
    beside_card = window.grab().toImage().pixelColor(card.right() + 4, card.center().y())
    assert beside_card.red() < 0xF5  # Shaded, unlike the plain #F5F7FA background.
    window.repaint()
    window.repaint()
    assert len(renders) == 1

    window.resize(window.width() + 40, window.height())
    window.repaint()
    assert len(renders) == 2


def test_editing_the_selection_fades_the_result_back(
    edit_window, qapp, motion_on, wait_until
):
    window, workers = edit_window
    assert window.handle_new_request("The selected original sentence.")
    workers[-1].chunk_received.emit("Previous translation")
    workers[-1].complete()
    window.show()
    qapp.processEvents()

    window.btn_edit_origin.click()

    effect = window.result_opacity_effect
    assert effect.isEnabled()
    assert effect.opacity() > 0.45
    wait_until(lambda: effect.opacity() == pytest.approx(0.45))


@pytest.mark.parametrize("submit_with_keyboard", [False, True])
def test_edit_streaming_selection_ignores_late_worker_signals_and_submits_edits(
    app, edit_window, submit_with_keyboard
):
    from PyQt6.QtTest import QTest

    window, workers = edit_window
    assert window.handle_new_request("The selected original sentence.")
    old_worker = workers[-1]
    old_worker.chunk_received.emit("Partial translation")

    window.btn_edit_origin.click()
    old_worker.chunk_received.emit(" stale text")
    old_worker.complete()

    assert old_worker.stop_requested
    assert window.trans_thread is None
    assert window.full_translation == "Partial translation"
    assert window.txt_result.toPlainText() == "Partial translation"
    assert not window.btn_copy.isEnabled()
    assert window.result_opacity_effect.isEnabled()

    edited_source = "# Edited source\n\nA new sentence with $x^2$."
    window.txt_origin.setPlainText(edited_source)
    if submit_with_keyboard:
        QTest.keyClick(
            window.txt_origin,
            app.Qt.Key.Key_Return,
            app.Qt.KeyboardModifier.ControlModifier,
        )
    else:
        window.btn_translate.click()

    assert len(workers) == 2
    assert workers[-1].text == edited_source
    assert window.trans_thread is workers[-1]
    assert not window.result_opacity_effect.isEnabled()
    assert window.txt_result.toPlainText() == ""
    assert window.full_translation == ""
    assert not window.btn_translate.isEnabled()
    workers[-1].chunk_received.emit("Fresh translation")
    workers[-1].complete()
    assert window.full_translation == "Fresh translation"
    assert window.btn_translate.isEnabled()
    assert window.btn_copy.isEnabled()


@pytest.mark.parametrize("next_action", ["clear", "selection", "history"])
def test_edit_result_dimming_is_reset_by_replacing_content(edit_window, next_action):
    window, workers = edit_window
    assert window.handle_new_request("The selected original sentence.")
    workers[-1].chunk_received.emit("Previous translation")
    workers[-1].complete()
    window.btn_edit_origin.click()
    assert window.result_opacity_effect.isEnabled()

    if next_action == "clear":
        window.btn_clear_origin.click()
        assert window.txt_origin.toPlainText() == ""
        assert window.txt_result.toPlainText() == ""
        assert window.full_translation == ""
    elif next_action == "selection":
        assert window.handle_new_request("A newly selected sentence.")
        assert window.source_mode == "snipdo"
        assert not window.btn_edit_origin.isHidden()
        assert not window.btn_clear_origin.isHidden()
        assert window.txt_origin.isReadOnly()
        assert window.txt_result.toPlainText() == ""
    else:
        window.load_history_entry(
            {"source": "Historical source", "result": "Historical translation"}
        )
        assert window.txt_origin.toPlainText() == "Historical source"
        assert window.txt_result.toPlainText() == "Historical translation"
        assert window.btn_copy.isEnabled()
    assert not window.result_opacity_effect.isEnabled()


@pytest.mark.parametrize("finished", [True, False])
def test_clearing_a_selection_leaves_an_empty_box_to_type_in(edit_window, finished):
    window, workers = edit_window
    assert window.handle_new_request("The selected original sentence.")
    worker = workers[-1]
    worker.chunk_received.emit("Previous translation")
    if finished:
        worker.complete()
    assert window.btn_clear_origin.isEnabled()

    window.btn_clear_origin.click()
    worker.chunk_received.emit(" stale text")

    assert window.source_mode == "manual"
    assert not window.txt_origin.isReadOnly()
    assert window.txt_origin.toPlainText() == ""
    assert window.txt_result.toPlainText() == ""
    assert window.full_translation == ""
    assert window.original_paragraphs == []
    assert window.pending_snipdo_text == ""
    assert window.trans_thread is None
    assert window.btn_edit_origin.isHidden()
    assert not window.btn_clear_origin.isHidden()
    assert not window.btn_translate.isHidden()
    assert window.btn_translate.isEnabled()
    assert not window.btn_copy.isEnabled()


@pytest.mark.parametrize(
    "source",
    ["The selected original sentence.", "# Heading\n\n- **Bold item**"],
)
def test_clear_drops_formatting_left_in_the_input(app, edit_window, source):
    from PyQt6.QtTest import QTest

    window, workers = edit_window
    assert window.handle_new_request(source)
    workers[-1].chunk_received.emit("Previous translation")
    workers[-1].complete()
    window.btn_edit_origin.click()

    window.btn_clear_origin.click()
    QTest.keyClicks(window.txt_origin, "typed")

    assert window.txt_origin.toPlainText() == "typed"
    assert window.txt_origin.font().pixelSize() == 14
    assert window.txt_origin.document().defaultFont().pixelSize() == 14
    cursor = app.QTextCursor(window.txt_origin.document())
    cursor.setPosition(len("typed"))
    assert cursor.charFormat() == app.QTextCharFormat()
    assert cursor.blockFormat() == app.QTextBlockFormat()


def _select_text(widget, text, app):
    start = widget.toPlainText().index(text)
    cursor = widget.textCursor()
    cursor.setPosition(start)
    cursor.setPosition(start + len(text), app.QTextCursor.MoveMode.KeepAnchor)
    widget.setTextCursor(cursor)


def test_history_window_entries_offer_locate_and_keep_search_marks(
    app, edit_window, monkeypatch, qapp
):
    alignments = []

    class AlignmentWorker:
        def __init__(self, source_text, target_text, selected_text, *_args):
            alignments.append((source_text, target_text, selected_text))
            self.finished = SimpleNamespace(connect=self.connect)
            self.workers.append(self)

        def connect(self, callback):
            self.callback = callback

        def start(self):
            return None

        def isRunning(self):
            return False

    AlignmentWorker.workers = []
    monkeypatch.setattr(app, "AlignmentThread", AlignmentWorker)
    window, workers = edit_window
    window.translation_history = [
        {"time": "2026-11-12 14:02:11", "mode": "en2zh",
         "source": "First sentence. Second sentence.", "result": "第一句。第二句。"},
        {"time": "2026-11-12 13:47:00", "mode": "dictionary",
         "source": "ubiquitous", "result": "adj. 无处不在的"},
    ]
    window.show()
    # A translation running in the main window doesn't stand in the way.
    window.txt_origin.setPlainText("这是第一句。")
    window.start_manual_translation()
    window.btn_history.click()
    panel = window.history_panel
    locator = window.history_locator
    panel.search.setText("second")
    panel.show_entry(window.translation_history[0])
    qapp.processEvents()

    _select_text(panel.source_view, "Second sentence.", app)
    assert not locator.button.isHidden()
    assert locator.button.text() == "Locate in translation"
    assert locator.button.parentWidget() is panel
    assert window.btn_align_selection.isHidden()

    locator.button.click()
    AlignmentWorker.workers[-1].callback(True, {"text": "第二句。"}, "")

    assert alignments == [
        ("First sentence. Second sentence.", "第一句。第二句。", "Second sentence.")
    ]
    located = [
        (item.cursor.selectedText(), item.format.background().color().name())
        for item in panel.result_view.extraSelections()
    ]
    assert located == [("第二句。", "#d2f1ed")]
    # The search's mark in the source stays beside the located selection's
    # tint, and the main window is untouched.
    assert [
        item.cursor.selectedText() for item in panel.source_view.extraSelections()
    ] == ["Second", "Second sentence."]
    assert locator.button.isHidden()
    assert window.txt_result.extraSelections() == []
    assert not workers[-1].stop_requested

    # A click in either text drops the located pair but keeps the search marks.
    QTest.mouseClick(panel.result_view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    assert panel.result_view.extraSelections() == []
    assert [item.cursor.selectedText() for item in panel.source_view.extraSelections()] == ["Second"]

    # Dictionary entries don't offer it, as in the main window.
    panel.show_entry(window.translation_history[1])
    _select_text(panel.source_view, "ubiquitous", app)
    assert locator.button.isHidden()
    window.hide()


def test_history_entry_locates_the_counterpart_text(
    app, edit_window, monkeypatch, qapp
):
    alignments = []

    class AlignmentWorker:
        def __init__(self, source_text, target_text, selected_text, *_args):
            alignments.append((source_text, target_text, selected_text))
            self.finished = SimpleNamespace(connect=self.connect)
            self.workers.append(self)

        def connect(self, callback):
            self.callback = callback

        def start(self):
            return None

        def isRunning(self):
            return False

    AlignmentWorker.workers = []

    monkeypatch.setattr(app, "AlignmentThread", AlignmentWorker)
    window, _workers = edit_window
    window.show()
    window.load_history_entry({
        "mode": "en2zh",
        "source": "First sentence. Second sentence.",
        "result": "第一句。第二句。",
    })
    qapp.processEvents()

    _select_text(window.txt_origin, "Second sentence.", app)
    assert not window.btn_align_selection.isHidden()
    assert window.btn_align_selection.text() == "Locate in translation"

    window.btn_align_selection.click()
    AlignmentWorker.workers[-1].callback(True, {"text": "第二句。"}, "")

    assert alignments == [
        ("First sentence. Second sentence.", "第一句。第二句。", "Second sentence.")
    ]
    highlights = window.txt_result.extraSelections()
    assert [item.cursor.selectedText() for item in highlights] == ["第二句。"]
    assert window.btn_align_selection.isHidden()

    _select_text(window.txt_result, "第一句。", app)
    assert window.btn_align_selection.text() == "Locate in original"
    assert not window.btn_align_selection.isHidden()


def test_locate_is_unavailable_once_history_source_is_edited(edit_window):
    window, _workers = edit_window
    window.load_history_entry({
        "mode": "en2zh",
        "source": "First sentence.",
        "result": "第一句。",
    })
    assert window.alignment_feature_enabled()

    window.txt_origin.setPlainText("A different sentence.")
    assert not window.alignment_feature_enabled()

    window.load_history_entry({
        "mode": "dictionary",
        "source": "serendipity",
        "result": "意外发现珍奇事物的本领",
    })
    assert not window.alignment_feature_enabled()


@pytest.fixture
def alignment_workers(app, monkeypatch):
    workers = []

    class AlignmentWorker:
        def __init__(self, *_args):
            self.finished = SimpleNamespace(connect=self.connect)
            self.running = True
            self.stop_requested = False
            workers.append(self)

        def connect(self, callback):
            self.callback = callback

        def start(self):
            return None

        def isRunning(self):
            return self.running

        def request_stop(self):
            self.stop_requested = True

        def wait(self, _timeout):
            return True

        def answer(self, text):
            self.running = False
            self.callback(True, {"text": text}, "")

    monkeypatch.setattr(app, "AlignmentThread", AlignmentWorker)
    return workers


def _locate_history_counterpart(app, window, workers, qapp, result):
    window.show()
    window.load_history_entry({
        "mode": "en2zh",
        "source": "First sentence. Second sentence.",
        "result": result,
    })
    qapp.processEvents()
    _select_text(window.txt_origin, "Second", app)
    window.btn_align_selection.click()
    workers[-1].answer("第二句")
    assert [
        item.cursor.selectedText() for item in window.txt_result.extraSelections()
    ] == ["第二句"]


@pytest.mark.parametrize("clicked", ["txt_origin", "txt_result"])
def test_click_in_either_text_clears_the_located_highlight(
    app, edit_window, alignment_workers, qapp, clicked
):
    window, _workers = edit_window
    _locate_history_counterpart(app, window, alignment_workers, qapp, "第一句。第二句。")
    assert window.txt_origin.textCursor().hasSelection()

    QTest.mouseClick(
        getattr(window, clicked).viewport(),
        Qt.MouseButton.LeftButton,
        pos=QPoint(4, 4),
    )

    assert window.txt_result.extraSelections() == []
    assert window.txt_origin.extraSelections() == []
    assert not window.txt_origin.textCursor().hasSelection()
    assert window.btn_align_selection.isHidden()


def _point_in(view, text, app):
    start = view.toPlainText().index(text)
    cursor = app.QTextCursor(view.document())
    cursor.setPosition(start + len(text) // 2)
    return view.cursorRect(cursor).center()


def test_links_in_a_translation_show_as_links(app, edit_window, qapp):
    window, _workers = edit_window

    window.render_markdown_text(
        window.txt_result, "See [the docs](https://example.com/docs) here.", "result"
    )

    block = window.txt_result.document().begin()
    iterator = block.begin()
    formats = {}
    while not iterator.atEnd():
        fragment = iterator.fragment()
        formats[fragment.text()] = fragment.charFormat()
        iterator += 1
    assert formats["the docs"].anchorHref() == "https://example.com/docs"
    assert formats["the docs"].foreground().color().name() == LINK_COLOR.lower()
    assert formats["the docs"].fontUnderline()
    assert formats["See "].foreground().color().name() == "#2c3e50"


@pytest.mark.parametrize("view_name", ["txt_result", "txt_back_translation", "txt_origin"])
def test_every_text_box_opens_links_with_ctrl_click(app, edit_window, view_name):
    window, _workers = edit_window

    assert isinstance(getattr(window, view_name).link_opener, ui_links.LinkOpener)
    assert isinstance(window.history_panel.source_view.link_opener, ui_links.LinkOpener)
    assert isinstance(window.history_panel.result_view.link_opener, ui_links.LinkOpener)


def test_ctrl_click_on_a_link_opens_it_and_keeps_the_located_pair(
    app, edit_window, alignment_workers, qapp, monkeypatch
):
    window, _workers = edit_window
    opened = []
    monkeypatch.setattr(
        ui_links,
        "QDesktopServices",
        SimpleNamespace(openUrl=lambda url: opened.append(url.toString()) or True),
    )
    _locate_history_counterpart(
        app, window, alignment_workers, qapp, "First line. [第二句](https://example.com/2) end."
    )

    QTest.mouseClick(
        window.txt_result.viewport(),
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.ControlModifier,
        _point_in(window.txt_result, "第二句", app),
    )

    assert opened == ["https://example.com/2"]
    assert [
        item.cursor.selectedText() for item in window.txt_result.extraSelections()
    ] == ["第二句"]
    assert window.txt_origin.extraSelections()


def test_scrolling_keeps_the_located_highlight(
    app, edit_window, alignment_workers, qapp
):
    window, _workers = edit_window
    filler = "\n\n".join(f"第{index}段。" for index in range(80))
    _locate_history_counterpart(
        app, window, alignment_workers, qapp, f"第一句。第二句。\n\n{filler}",
    )
    viewport = window.txt_result.viewport()
    scroll_bar = window.txt_result.verticalScrollBar()
    assert scroll_bar.maximum() > 0

    QApplication.sendEvent(viewport, QWheelEvent(
        QPointF(10, 10), QPointF(viewport.mapToGlobal(QPoint(10, 10))),
        QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False,
    ))
    QTest.mouseClick(scroll_bar, Qt.MouseButton.LeftButton)
    scroll_bar.setValue(scroll_bar.maximum())
    qapp.processEvents()

    assert scroll_bar.value() > 0
    assert [
        item.cursor.selectedText() for item in window.txt_result.extraSelections()
    ] == ["第二句"]
    assert window.txt_origin.textCursor().hasSelection()


def test_locate_button_fades_in_and_the_view_glides_to_the_counterpart(
    app, edit_window, alignment_workers, qapp, motion_on, wait_until
):
    window, _workers = edit_window
    filler = "\n\n".join(f"第{index}段。" for index in range(80))
    window.show()
    window.load_history_entry({
        "mode": "en2zh",
        "source": "First sentence. Second sentence.",
        "result": f"第一句。\n\n{filler}\n\n第二句。",
    })
    qapp.processEvents()

    _select_text(window.txt_origin, "Second", app)
    button_effect = window.btn_align_selection.graphicsEffect()
    assert button_effect.isEnabled()
    assert button_effect.opacity() < 1
    wait_until(lambda: not button_effect.isEnabled())

    window.btn_align_selection.click()
    alignment_workers[-1].answer("第二句")
    scroller = window.txt_result.smooth_scroller
    assert window.txt_result.verticalScrollBar().value() == 0
    assert scroller.is_scrolling()
    wait_until(lambda: not scroller.is_scrolling())

    highlight = window.txt_result.extraSelections()[0].cursor
    assert highlight.selectedText() == "第二句"
    assert window.txt_result.viewport().rect().contains(
        window.txt_result.cursorRect(highlight).center()
    )


def _start_locating(app, window, workers, qapp, source="First sentence. Second sentence."):
    window.show()
    window.load_history_entry({
        "mode": "en2zh",
        "source": source,
        "result": "第一句。第二句。",
    })
    qapp.processEvents()
    _select_text(window.txt_origin, "Second", app)
    window.btn_align_selection.click()
    assert window.locator.state == "locating"
    return workers[-1]


def _marked(view):
    return [item.cursor.selectedText() for item in view.extraSelections()]


@pytest.mark.parametrize("clicked", ["txt_origin", "txt_result"])
def test_click_while_locating_keeps_it_going(
    app, edit_window, alignment_workers, qapp, clicked
):
    window, _workers = edit_window
    worker = _start_locating(app, window, alignment_workers, qapp)
    button = window.btn_align_selection
    assert button.text() == "Locating..."
    assert button.toolTip() == "Cancel (Esc)"
    assert button.is_busy()
    # What is being located is tinted from the click on.
    assert _marked(window.txt_origin) == ["Second"]

    QTest.mouseClick(
        getattr(window, clicked).viewport(), Qt.MouseButton.LeftButton, pos=QPoint(4, 4)
    )

    assert not worker.stop_requested
    assert not button.isHidden()
    assert button.text() == "Locating..."
    assert _marked(window.txt_origin) == ["Second"]

    worker.answer("第二句")

    assert _marked(window.txt_result) == ["第二句"]
    assert _marked(window.txt_origin) == ["Second"]
    assert button.isHidden()
    assert not button.is_busy()


def test_new_selection_while_locating_drops_the_old_answer(
    app, edit_window, alignment_workers, qapp
):
    window, _workers = edit_window
    worker = _start_locating(app, window, alignment_workers, qapp)

    _select_text(window.txt_origin, "First", app)

    assert worker.stop_requested
    assert window.btn_align_selection.text() == "Locate in translation"
    assert not window.btn_align_selection.isHidden()
    assert not window.btn_align_selection.is_busy()
    assert window.txt_origin.extraSelections() == []

    worker.answer("第二句")

    assert window.txt_result.extraSelections() == []
    assert window.locator.state == "offered"


def test_esc_cancels_locating_then_clears_the_located_pair(
    app, edit_window, alignment_workers, qapp
):
    window, _workers = edit_window
    worker = _start_locating(app, window, alignment_workers, qapp)

    QTest.keyClick(window.txt_origin, Qt.Key.Key_Escape)

    assert worker.stop_requested
    assert window.btn_align_selection.isHidden()
    assert window.txt_origin.extraSelections() == []
    worker.answer("第二句")
    assert window.txt_result.extraSelections() == []

    _select_text(window.txt_origin, "First", app)
    window.btn_align_selection.click()
    alignment_workers[-1].answer("第一句")
    assert _marked(window.txt_result) == ["第一句"]

    QTest.keyClick(window.txt_result, Qt.Key.Key_Escape)

    assert window.txt_result.extraSelections() == []
    assert window.txt_origin.extraSelections() == []
    assert not window.txt_origin.textCursor().hasSelection()
    assert window.locator.state == "idle"


def test_the_busy_button_spins_and_a_click_on_it_cancels(
    app, edit_window, alignment_workers, qapp, motion_on
):
    window, _workers = edit_window
    worker = _start_locating(app, window, alignment_workers, qapp)
    button = window.btn_align_selection
    assert button.is_spinning()

    button.click()

    assert worker.stop_requested
    assert button.isHidden()
    assert not button.is_spinning()
    assert window.txt_origin.extraSelections() == []
    assert window.locator.state == "idle"


@pytest.mark.parametrize(
    ("succeeded", "answer", "message"),
    [(True, "不存在", "No match found"), (False, "", "Couldn't locate")],
)
def test_locate_says_for_a_moment_when_it_finds_nothing(
    app, edit_window, alignment_workers, qapp, motion_on, wait_until,
    monkeypatch, succeeded, answer, message,
):
    window, _workers = edit_window
    locator = window.locator
    monkeypatch.setattr(locator, "NOTICE_MS", 20)
    worker = _start_locating(app, window, alignment_workers, qapp)
    button = window.btn_align_selection

    worker.running = False
    worker.callback(succeeded, {"text": answer}, "" if succeeded else "Connection error")

    assert button.text() == message
    assert not button.isHidden()
    assert not button.is_busy()
    assert locator.state == "notice"
    assert window.txt_origin.extraSelections() == []
    assert window.txt_result.extraSelections() == []

    wait_until(button.isHidden)
    assert locator.state == "idle"
    effect = button.graphicsEffect()
    assert effect.opacity() == 1
    assert not effect.isEnabled()

    # The next selection offers Locate again, in its own colours.
    _select_text(window.txt_origin, "First", app)
    assert button.text() == "Locate in translation"
    assert not button.isHidden()


def test_locate_button_stays_beside_its_selection_as_the_text_scrolls(
    app, edit_window, alignment_workers, qapp
):
    window, _workers = edit_window
    filler = " ".join(f"Sentence number {index}." for index in range(150))
    window.show()
    window.load_history_entry({
        "mode": "en2zh",
        "source": f"First sentence. Second sentence. {filler}",
        "result": "第一句。第二句。",
    })
    qapp.processEvents()
    _select_text(window.txt_origin, "Sentence number 60.", app)
    window.txt_origin.ensureCursorVisible()
    qapp.processEvents()
    button = window.btn_align_selection
    scroll_bar = window.txt_origin.verticalScrollBar()
    assert not button.isHidden()
    assert scroll_bar.value() + 10 <= scroll_bar.maximum()

    before = button.pos()
    scroll_bar.setValue(scroll_bar.value() + 10)
    assert button.pos() == before - QPoint(0, 10)

    # While it locates too.
    button.click()
    assert window.locator.state == "locating"
    before = button.pos()
    scroll_bar.setValue(scroll_bar.value() + 10)
    assert button.pos() == before - QPoint(0, 10)


def test_esc_in_history_cancels_locating_before_going_back(
    app, edit_window, alignment_workers, qapp
):
    window, _workers = edit_window
    window.translation_history = [
        {"time": "2026-11-12 14:02:11", "mode": "en2zh",
         "source": "First sentence. Second sentence.", "result": "第一句。第二句。"},
    ]
    window.show()
    window.btn_history.click()
    panel = window.history_panel
    locator = window.history_locator
    panel.show_entry(window.translation_history[0])
    qapp.processEvents()
    _select_text(panel.source_view, "Second", app)
    locator.button.click()
    worker = alignment_workers[-1]
    assert locator.state == "locating"

    QTest.keyClick(panel, Qt.Key.Key_Escape)

    assert worker.stop_requested
    assert locator.button.isHidden()
    assert panel.pages.currentIndex() == 1

    QTest.keyClick(panel, Qt.Key.Key_Escape)
    assert panel.pages.currentIndex() == 0
    window.hide()


@pytest.fixture
def back_workers(app, monkeypatch):
    class Signal:
        def __init__(self):
            self.callbacks = []

        def connect(self, callback):
            self.callbacks.append(callback)

        def emit(self, *args):
            for callback in self.callbacks:
                callback(*args)

    workers = []

    class BackTranslationWorker:
        def __init__(self, text, language):
            self.text = text
            self.language = language
            self.running = False
            self.stop_requested = False
            self.chunk_received = Signal()
            self.finished = Signal()
            workers.append(self)

        def start(self):
            self.running = True

        def isRunning(self):
            return self.running

        def request_stop(self):
            self.stop_requested = True

        def wait(self, _timeout):
            self.running = False
            return True

        def complete(self, text="", success=True, error=""):
            if text:
                self.chunk_received.emit(text)
            self.running = False
            self.finished.emit(success, error)

    monkeypatch.setattr(app, "BackTranslationThread", BackTranslationWorker)
    return workers


def _translate_manually(window, workers, source, result):
    window.txt_origin.setPlainText(source)
    window.start_manual_translation()
    workers[-1].chunk_received.emit(result)
    workers[-1].complete()


def test_back_translation_follows_a_completed_translation_when_enabled(
    edit_window, back_workers
):
    window, workers = edit_window
    window.app_settings = replace(window.app_settings, back_translation=True)
    window.txt_origin.setPlainText("这是一个测试句子。")
    window.start_manual_translation()
    workers[-1].chunk_received.emit("This is a test sentence.")

    assert back_workers == []
    assert window.back_translation_panel.isHidden()

    workers[-1].complete()

    assert [(worker.text, worker.language) for worker in back_workers] == [
        ("This is a test sentence.", "简体中文")
    ]
    assert not window.back_translation_panel.isHidden()
    assert window.lbl_back_translation.text() == "BACK TRANSLATION · Chinese"
    assert window.txt_back_translation.toPlainText() == "Back-translating…"
    assert back_workers[0] in window.translation_threads

    back_workers[0].complete("这是一个测试的句子。")

    assert window.txt_back_translation.toPlainText() == "这是一个测试的句子。"
    assert back_workers[0] not in window.translation_threads
    assert window.full_translation == "This is a test sentence."
    assert window.alignment_feature_enabled()


def test_back_translation_is_off_by_default_and_skips_dictionary_results(
    edit_window, back_workers
):
    window, workers = edit_window
    assert window.app_settings.back_translation is False
    assert not window.btn_back_translation.isChecked()
    _translate_manually(window, workers, "这是一个测试句子。", "This is a test.")
    assert back_workers == []
    assert window.back_translation_panel.isHidden()

    window.app_settings = replace(window.app_settings, back_translation=True)
    _translate_manually(window, workers, "serendipity", "# serendipity\n\n意外发现")

    assert workers[-1].mode == "dictionary"
    assert back_workers == []
    assert window.back_translation_panel.isHidden()


def test_back_translation_reports_failures_and_same_language_results(
    edit_window, back_workers
):
    window, workers = edit_window
    window.app_settings = replace(window.app_settings, back_translation=True)
    _translate_manually(window, workers, "这是一个测试句子。", "This is a test.")
    back_workers[-1].complete("这是一", success=False, error="timeout")

    assert window.txt_back_translation.toPlainText() == "这是一\n\n[Back-translation error: timeout]"

    window.cbo_dictionary_target.setCurrentIndex(
        window.cbo_dictionary_target.findData("en")
    )
    _translate_manually(window, workers, "This sentence is English.", "This is English.")

    assert len(back_workers) == 1
    assert not window.back_translation_panel.isHidden()
    assert window.txt_back_translation.toPlainText() == (
        "The source and the translation are in the same language; there's "
        "nothing to back-translate."
    )


def test_new_request_cancels_the_back_translation_and_drops_its_output(
    edit_window, back_workers
):
    window, workers = edit_window
    window.app_settings = replace(window.app_settings, back_translation=True)
    _translate_manually(window, workers, "这是一个测试句子。", "This is a test.")
    stale = back_workers[-1]

    window.txt_origin.setPlainText("另一个句子。")
    window.start_manual_translation()

    assert stale.stop_requested
    assert window.back_translation_panel.isHidden()
    stale.complete("过期的回译")
    assert window.txt_back_translation.toPlainText() == ""
    assert stale not in window.translation_threads


def test_back_translation_toggle_persists_and_applies_to_the_shown_result(
    edit_window, back_workers
):
    window, _workers = edit_window
    window.load_history_entry({
        "mode": "zh2en",
        "source": "这是一个测试句子。",
        "result": "This is a test sentence.",
    })
    assert back_workers == []

    window.btn_back_translation.click()

    assert window.btn_back_translation.isChecked()
    assert window.app_settings.back_translation is True
    assert load_settings(window.settings_path).back_translation is True
    assert [worker.text for worker in back_workers] == ["This is a test sentence."]
    assert not window.back_translation_panel.isHidden()

    window.load_history_entry({
        "mode": "zh2en",
        "source": "另一个句子。",
        "result": "Another sentence.",
    })
    assert back_workers[0].stop_requested
    assert back_workers[-1].text == "Another sentence."

    window.btn_back_translation.click()

    assert not window.btn_back_translation.isChecked()
    assert load_settings(window.settings_path).back_translation is False
    assert back_workers[-1].stop_requested
    assert window.back_translation_panel.isHidden()


def test_failed_save_reverts_the_back_translation_toggle(
    app, edit_window, back_workers, monkeypatch
):
    window, _workers = edit_window
    warnings = []

    def failing_save(_path, _settings):
        raise OSError("disk full")

    monkeypatch.setattr(app, "save_settings_atomic", failing_save)
    monkeypatch.setattr(app, "show_warning", lambda *args: warnings.append(args[1]))
    window.load_history_entry({
        "mode": "zh2en",
        "source": "这是一个测试句子。",
        "result": "This is a test sentence.",
    })

    window.btn_back_translation.click()

    assert not window.btn_back_translation.isChecked()
    assert window.app_settings.back_translation is False
    assert warnings == ["Couldn't save settings"]
    assert back_workers == []


def test_settings_dialog_save_starts_or_stops_back_translation(
    app, edit_window, back_workers, monkeypatch
):
    window, _workers = edit_window
    monkeypatch.setattr(window, "refresh_shortcut_status", lambda: None)
    window.load_history_entry({
        "mode": "zh2en",
        "source": "这是一个测试句子。",
        "result": "This is a test sentence.",
    })

    enabled = replace(window.app_settings, back_translation=True)
    assert window.apply_settings(enabled)
    assert window.btn_back_translation.isChecked()
    assert len(back_workers) == 1

    # Saving other settings leaves a running back-translation alone.
    assert window.apply_settings(replace(enabled, enabled=False))
    assert len(back_workers) == 1
    assert not back_workers[0].stop_requested

    assert window.apply_settings(replace(enabled, back_translation=False))
    assert not window.btn_back_translation.isChecked()
    assert back_workers[0].stop_requested
    assert window.back_translation_panel.isHidden()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("这是一个测试句子。", "zh"),
        ("The weather is nice and the sun is out.", "en"),
        ("これはテストです。", "ja"),
        ("이것은 테스트입니다.", "ko"),
        ("Это проверка связи.", "ru"),
        ("Le chat est sur la table et il dort.", "fr"),
        ("Der Hund ist nicht in der Küche.", "de"),
        ("El perro está en la casa con los niños.", "es"),
        ("Il gatto non è sul tavolo della cucina.", "it"),
        ("12345", "en"),
    ],
)
def test_source_language_for_back_translation_is_detected_locally(
    app, text, expected
):
    assert app.detect_text_language(text) == expected


def test_back_translation_prompt_sees_only_the_translation(app, qapp):
    worker = app.BackTranslationThread("This is a test sentence.", "简体中文")

    prompt = worker.build_prompt()

    assert worker.mode == "back"
    assert "翻译成简体中文" in prompt
    assert "This is a test sentence." in prompt
    assert "忠实直译" in prompt


@pytest.mark.parametrize("provider_id", [GPTSAPI_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_translation_thread_streams_markdown_over_explicit_sse(
    app,
    qapp,
    provider_id,
):
    calls = []

    class CompletionsStub:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            return [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(delta=SimpleNamespace(content="# 译文"))
                    ]
                ),
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(delta=SimpleNamespace(content="\n\n- 项目"))
                    ]
                ),
            ]

    api_client = SimpleNamespace(
        chat=SimpleNamespace(completions=CompletionsStub())
    )
    app.activate_api_runtime(provider_id, api_client)
    thread = app.TranslationThread("# Title\n\n- Item", "auto")
    chunks = []
    outcomes = []
    thread.chunk_received.connect(chunks.append)
    thread.finished.connect(lambda success, error: outcomes.append((success, error)))

    thread.run()

    assert chunks == ["# 译文", "\n\n- 项目"]
    assert outcomes == [(True, "")]
    assert len(calls) == 1
    assert calls[0]["stream"] is True
    assert calls[0]["model"] == get_api_provider(provider_id).model
    assert calls[0]["extra_headers"] == {"Accept": "text/event-stream"}
    assert "reasoning_effort" not in calls[0]
    assert calls[0].get("extra_body", {}) == sent_with(provider_id)
    prompt = calls[0]["messages"][0]["content"]
    assert "请保留标题层级、段落、列表、表格、链接和代码块结构" in prompt
    assert "翻译成地道的简体中文" in prompt


def test_latex_input_preserves_source_and_builds_protection_prompt(app):
    source = r"""\section{Energy}
The relation is $E = mc^2$; see \ref{eq:mass}.
%20 must remain a literal LaTeX comment.
""".strip()

    assert app.is_structured_text(source) is True
    assert app.is_dictionary_mode(source) is False
    assert app.normalize_input_text(source) == [source]

    instruction = app.markdown_format_instruction(source)
    assert "输入文本包含 LaTeX" in instruction
    assert "不要翻译公式、注释、引用键、标签" in instruction
    assert "[[SNIPDO_LATEX_0000]]" in instruction

    thread = app.TranslationThread(source, "auto")
    prompt = thread.build_prompt()
    assert r"\section{Energy}" in prompt
    assert "$E = mc^2$" not in prompt
    assert r"\ref{eq:mass}" not in prompt
    assert "[[SNIPDO_LATEX_" in prompt

    chinese_source = r"""\documentclass{article}
\usepackage{amsmath}
\section{实验说明}
\begin{equation}
abcdefghijklmnopqrstuvwxyz = E + mc^2
\end{equation}
这是用于验证语言方向的中文正文。
"""
    assert app.resolve_auto_translation_mode(chinese_source) == "zh2en"


def test_clipboard_prefers_exact_latex_plain_text_over_html(app, qapp):
    source = r"\section{Energy}\nThe relation is $E = mc^2$."
    mime_data = app.QMimeData()
    mime_data.setText(source)
    mime_data.setHtml("<p>Browser-rendered fallback without TeX source</p>")

    assert app.clipboard_mime_to_formatted_text(mime_data) == source


def test_latex_streaming_restores_formula_before_emitting(app, qapp):
    calls = []
    source = r"Energy is $E = mc^2$."

    class CompletionsStub:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            prompt = kwargs["messages"][0]["content"]
            token_start = prompt.index("[[SNIPDO_LATEX_")
            token_end = prompt.index("]]", token_start) + 2
            token = prompt[token_start:token_end]
            pieces = ["能量关系为 ", token[:8], token[8:], "。"]
            return [
                SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            delta=SimpleNamespace(content=piece)
                        )
                    ]
                )
                for piece in pieces
            ]

    api_client = SimpleNamespace(
        chat=SimpleNamespace(completions=CompletionsStub())
    )
    app.activate_api_runtime(GPTSAPI_API_PROVIDER, api_client)
    thread = app.TranslationThread(source, "auto")
    chunks = []
    outcomes = []
    thread.chunk_received.connect(chunks.append)
    thread.finished.connect(
        lambda success, error: outcomes.append((success, error))
    )

    thread.run()

    assert "".join(chunks) == r"能量关系为 $E = mc^2$。"
    assert outcomes == [(True, "")]
    assert len(calls) == 1


def test_latex_rendering_formats_math_and_retains_source_as_image_alt_text(
    app,
    qapp,
):
    latex = r"""\section{Energy}
The relation is $E_i = m_i c^2$.
\[F = ma\]
""".strip()
    widget = app.QTextEdit()
    window = SimpleNamespace(
        apply_markdown_document_style=lambda *_args: None,
        compact_markdown_list_indents=lambda *_args: pytest.fail(
            "LaTeX must not pass through Markdown parsing"
        ),
        apply_markdown_block_formats=lambda *_args: None,
    )

    assert app.TranslationWindow.render_markdown_text(
        window,
        widget,
        latex,
        "result",
    ) is True
    assert widget.toHtml().count("<img") == 2
    assert widget.toPlainText().count("\ufffc") == 2
    assert r"\section{Energy}" in widget.toPlainText()

    image_alt_texts = []
    block = widget.document().firstBlock()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid() and fragment.charFormat().isImageFormat():
                image_alt_texts.append(
                    fragment.charFormat().property(
                        app.QTextFormat.Property.ImageAltText
                    )
                )
            iterator += 1
        block = block.next()

    assert image_alt_texts == [r"$E_i = m_i c^2$", r"\[F = ma\]"]


def test_cancelled_translation_thread_never_calls_api(app, qapp):
    calls = []

    class CompletionsStub:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs)
            return []

    api_client = SimpleNamespace(
        chat=SimpleNamespace(completions=CompletionsStub())
    )
    app.activate_api_runtime(GPTSAPI_API_PROVIDER, api_client)
    thread = app.TranslationThread("cancel before run")
    thread.request_stop()

    thread.run()

    assert calls == []


def test_tray_menu_hover_style_has_explicit_foreground_and_background(
    app, monkeypatch, qapp, tmp_path: Path
):
    monkeypatch.setattr(
        app.TranslationWindow,
        "setup_translation_shortcut",
        lambda self: None,
    )
    window = app.TranslationWindow(_app_paths(tmp_path), object())
    try:
        assert window.tray_icon.toolTip() == app.APP_DISPLAY_NAME
        assert window.toggle_translation_action.text() == "Disable"
        assert window.toggle_translation_action.isCheckable()
        assert not window.toggle_translation_action.isChecked()
        compact_style = "".join(window.tray_menu.styleSheet().split()).lower()
        assert window.tray_icon.contextMenu() is window.tray_menu
        assert window.tray_menu.parent() is window
        assert "qmenu::item:selected{" in compact_style
        selected_style = compact_style.split(
            "qmenu::item:selected{", 1
        )[1].split("}", 1)[0]
        assert "background-color:#eaf1fe;" in selected_style
        assert "color:#303133;" in selected_style
    finally:
        window.tray_icon.hide()
        window.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize(
    ("enabled", "installed", "expected_icon", "tooltip_fragment"),
    (
        (True, True, "enabled", "Mouse back button"),
        (True, False, "disabled", "Shortcut inactive"),
        (False, False, "disabled", "Global selection translation is off"),
    ),
)
def test_tray_icon_tracks_actual_shortcut_state(
    app, enabled: bool, installed: bool, expected_icon: str, tooltip_fragment: str
):
    tray_icons = []
    window_icons = []
    tooltips = []
    disabled_checks = []
    window = SimpleNamespace(
        app_settings=replace(DEFAULT_SETTINGS, enabled=enabled),
        shortcut_manager=SimpleNamespace(is_installed=lambda: installed),
        enabled_app_icon="enabled",
        disabled_app_icon="disabled",
        tray_icon=SimpleNamespace(
            setIcon=lambda icon: tray_icons.append(icon),
            setToolTip=lambda tooltip: tooltips.append(tooltip),
        ),
        toggle_translation_action=SimpleNamespace(
            setChecked=lambda checked: disabled_checks.append(checked)
        ),
        setWindowIcon=lambda icon: window_icons.append(icon),
    )
    window.refresh_notification_visuals = lambda: (
        window.tray_icon.setIcon(window._base_app_icon),
        window.setWindowIcon(window._base_app_icon),
        window.tray_icon.setToolTip(window._base_tray_tooltip),
    )

    app.TranslationWindow.refresh_shortcut_status(window)

    assert tray_icons == [expected_icon]
    assert window_icons == [expected_icon]
    assert disabled_checks == [not enabled]
    assert len(tooltips) == 1
    assert tooltip_fragment in tooltips[0]


@pytest.mark.parametrize("enabled", (True, False))
def test_tray_disable_action_toggles_and_persists_through_apply_settings(
    app, enabled: bool
):
    candidates = []
    window = SimpleNamespace(
        app_settings=replace(DEFAULT_SETTINGS, enabled=enabled),
        apply_settings=lambda candidate: candidates.append(candidate) or True,
    )

    app.TranslationWindow.toggle_global_translation(window)

    assert len(candidates) == 1
    assert candidates[0] == replace(window.app_settings, enabled=not enabled)


def test_shortcut_selection_is_forwarded_directly_to_translation(
    app, monkeypatch, qapp
):
    requests = []
    scheduled = []
    monkeypatch.setattr(
        app,
        "QTimer",
        SimpleNamespace(
            singleShot=lambda delay, callback: scheduled.append((delay, callback))
        ),
    )
    window = SimpleNamespace(
        app_settings=DEFAULT_SETTINGS,
        selection_capture_busy=True,
        _selection_capture_is_current=lambda: True,
        _selection_suspended_managers=[],
        _resume_selection_shortcuts=lambda _managers: None,
        capture_current_selection_text=lambda: "selected text",
        handle_new_request=lambda text: requests.append(text) or True,
    )
    window._finish_selection_capture = lambda: (
        app.TranslationWindow._finish_selection_capture(window)
    )

    app.TranslationWindow.translate_current_selection(window)

    assert requests == ["selected text"]
    assert window.selection_capture_busy is False
    assert [delay for delay, _callback in scheduled] == [150]


def test_empty_shortcut_selection_does_not_open_main_window(
    app, monkeypatch, qapp
):
    messages = []
    scheduled = []
    monkeypatch.setattr(
        app,
        "QTimer",
        SimpleNamespace(
            singleShot=lambda delay, callback: scheduled.append((delay, callback))
        ),
    )
    window = SimpleNamespace(
        app_settings=DEFAULT_SETTINGS,
        selection_capture_busy=True,
        _selection_capture_is_current=lambda: True,
        _selection_suspended_managers=[],
        _resume_selection_shortcuts=lambda _managers: None,
        capture_current_selection_text=lambda: "",
        handle_new_request=lambda _text: pytest.fail(
            "empty selection must not start translation"
        ),
        tray_icon=SimpleNamespace(
            showMessage=lambda *args: messages.append(args)
        ),
    )
    window._finish_selection_capture = lambda: (
        app.TranslationWindow._finish_selection_capture(window)
    )

    app.TranslationWindow.translate_current_selection(window)

    assert len(messages) == 1
    assert "No selected text found" in messages[0][1]
    assert window.selection_capture_busy is False
    assert [delay for delay, _callback in scheduled] == [150]


def test_shortcut_manager_enable_suspend_resume_disable_lifecycle(
    app, mocked_mouse_hook, qapp
):
    binding = mouse_shortcut("xbutton1")
    manager = app.TranslationShortcutManager(binding=binding)

    assert manager.configure(binding, True) is True
    assert manager.enabled is True
    assert manager.is_installed() is True
    assert [hook.button for hook in mocked_mouse_hook.instances] == ["xbutton1"]

    assert manager.suspend() is True
    assert manager.is_installed() is False
    assert mocked_mouse_hook.instances[0].stop_calls == 1

    assert manager.suspend() is True
    assert manager.resume() is True
    assert manager.is_installed() is False

    assert manager.resume() is True
    assert manager.is_installed() is True
    assert [hook.button for hook in mocked_mouse_hook.instances] == [
        "xbutton1",
        "xbutton1",
    ]

    assert manager.configure(binding, False) is True
    assert manager.enabled is False
    assert manager.is_installed() is False

    assert manager.resume() is True
    assert manager.is_installed() is False


@pytest.mark.parametrize(
    "button_name",
    ["xbutton1", "xbutton2", "middle"],
)
def test_mouse_hook_notifications_are_queued_and_debounced(
    app,
    mocked_mouse_hook,
    monkeypatch,
    qapp,
    button_name,
):
    trigger_times = iter((10.0, 10.1, 11.0))
    monkeypatch.setattr(app.time, "monotonic", lambda: next(trigger_times))

    manager = app.TranslationShortcutManager(binding=mouse_shortcut(button_name))
    emitted = []
    manager.triggered.connect(lambda: emitted.append(button_name))
    assert manager.install() is True

    backend = mocked_mouse_hook.instances[-1]
    backend.fire()
    backend.fire()
    backend.fire()
    qapp.processEvents()

    assert emitted == [button_name, button_name]
    assert manager.uninstall() is True


def test_queued_mouse_notification_from_old_binding_is_ignored(
    app, mocked_mouse_hook, qapp
):
    manager = app.TranslationShortcutManager(
        binding=mouse_shortcut("xbutton1")
    )
    emitted = []
    manager.triggered.connect(
        lambda: emitted.append(manager.binding.mouse_button)
    )
    assert manager.install() is True

    old_backend = mocked_mouse_hook.instances[-1]
    old_backend.fire()
    assert manager.configure(mouse_shortcut("xbutton2"), True) is True
    qapp.processEvents()
    assert emitted == []

    new_backend = mocked_mouse_hook.instances[-1]
    new_backend.fire()
    qapp.processEvents()
    assert emitted == ["xbutton2"]
    assert manager.uninstall() is True


def test_mouse_hook_isolated_from_gui_thread_and_callback_work():
    source = (
        Path(__file__).resolve().parents[1] / "snipdo_translate.pyw"
    ).read_text(encoding="utf-8")
    hook_source = (
        Path(__file__).resolve().parents[1] / "windows_mouse_hook.py"
    ).read_text(encoding="utf-8")

    assert "SetWindowsHookEx" not in source
    assert "GetMessageW" not in source
    assert 'name="SnipDoTranslateMouseHook"' in hook_source
    assert "SetWindowsHookExW" in hook_source
    assert "GetMessageW" in hook_source
    hook_callback = hook_source.split("    def _hook_proc", 1)[1].split(
        "    def _call_next", 1
    )[0]
    assert "return 1" in hook_callback
    assert not any(
        forbidden in hook_callback
        for forbidden in ("clipboard", "sleep(", "join(", "translation")
    )
    assert "app.aboutToQuit.connect(window.shutdown_translation_shortcut)" in source
    assert "    def nativeEvent(self, event_type, message):" not in source

    constructor = source.split("class TranslationWindow(QWidget):", 1)[1].split(
        "    def load_app_settings", 1
    )[0]
    assert ".winId()" not in constructor


def test_keyboard_native_filter_never_returns_a_null_result_pointer(app):
    class ManagerStub:
        @staticmethod
        def handle_native_message(_message):
            return False

    event_filter = app._KeyboardHotkeyEventFilter(ManagerStub())

    handled, result = event_filter.nativeEventFilter(b"windows_generic_MSG", 0)

    assert handled is False
    assert result == 0
    assert isinstance(result, int)


def test_mouse_hook_install_failure_does_not_report_active(
    app, mocked_mouse_hook, qapp
):
    mocked_mouse_hook.start_results.append(False)
    manager = app.TranslationShortcutManager(
        binding=mouse_shortcut("xbutton1")
    )

    assert manager.install() is False
    assert manager.is_installed() is False
    assert mocked_mouse_hook.instances[0].stop_calls == 1
    assert manager.uninstall() is True


def test_quit_path_deactivates_shortcut_before_qapplication_quit(app, monkeypatch):
    events = []
    window = SimpleNamespace(
        force_quit=False,
        shortcut_manager=SimpleNamespace(
            uninstall=lambda: events.append("shortcut-stop") or True
        ),
        tray_icon=SimpleNamespace(hide=lambda: events.append("tray-hide")),
        screen_snip=SimpleNamespace(stop=lambda: events.append("snip-stop")),
        cancel_current_ocr=lambda: events.append("cancel-ocr"),
        cancel_current_translation=lambda: events.append("cancel-translation"),
        cancel_current_back_translation=lambda wait_ms=0: events.append(
            ("cancel-back-translation", wait_ms)
        ),
        save_window_placement=lambda: events.append("placement-saved"),
    )
    window.shutdown_translation_shortcut = lambda: (
        app.TranslationWindow.shutdown_translation_shortcut(window)
    )
    monkeypatch.setattr(
        app,
        "QApplication",
        SimpleNamespace(quit=lambda: events.append("qt-quit")),
    )

    app.TranslationWindow.quit_app(window)

    assert window.force_quit is True
    assert ("cancel-back-translation", 800) in events
    assert events.index("shortcut-stop") < events.index("qt-quit")
    assert events.index("snip-stop") < events.index("qt-quit")
    assert events[-3:] == ["tray-hide", "placement-saved", "qt-quit"]


def test_shutdown_shortcut_is_idempotent_for_explicit_and_about_to_quit_paths(
    app, mocked_mouse_hook, qapp
):
    manager = app.TranslationShortcutManager(
        binding=mouse_shortcut("xbutton1")
    )
    assert manager.install() is True
    window = SimpleNamespace(shortcut_manager=manager)

    app.TranslationWindow.shutdown_translation_shortcut(window)
    app.TranslationWindow.shutdown_translation_shortcut(window)

    assert manager.enabled is False
    assert manager.is_installed() is False
    assert mocked_mouse_hook.instances[0].stop_calls == 1


def test_keyboard_hotkey_uses_win32_flags_and_rolls_back_on_conflict(
    app, mocked_win32, qapp
):
    class HostWindow(app.QObject):
        def winId(self):
            return 0xBEEF

    host = HostWindow()
    previous = keyboard_shortcut(
        0x54,
        ("ctrl", "alt"),
        "Ctrl+Alt+T",
    )
    conflicting = keyboard_shortcut(
        0x59,
        ("ctrl", "shift", "win"),
        "Ctrl+Shift+Win+Y",
    )
    mocked_win32.register_results.extend((True, False, True))
    manager = app.TranslationShortcutManager(host, previous)

    assert manager.configure(previous, True) is True
    assert manager.configure(conflicting, True) is False

    previous_flags = app.MOD_NOREPEAT | app.MOD_CONTROL | app.MOD_ALT
    conflicting_flags = (
        app.MOD_NOREPEAT | app.MOD_CONTROL | app.MOD_SHIFT | app.MOD_WIN
    )
    assert mocked_win32.register_calls == [
        (0xBEEF, app.TRANSLATION_HOTKEY_ID, previous_flags, 0x54),
        (0xBEEF, app.TRANSLATION_HOTKEY_ID, conflicting_flags, 0x59),
        (0xBEEF, app.TRANSLATION_HOTKEY_ID, previous_flags, 0x54),
    ]
    assert mocked_win32.unregister_calls == [
        (0xBEEF, app.TRANSLATION_HOTKEY_ID)
    ]
    assert manager.binding == previous
    assert manager.enabled is True
    assert manager.is_installed() is True
    assert manager._native_filter_installed is True
    assert manager.uninstall() is True
    assert manager._native_filter_installed is False


def test_show_window_hotkey_uses_an_independent_registration_id(
    app, mocked_win32, qapp
):
    class HostWindow(app.QObject):
        def winId(self):
            return 0xCAFE

    binding = keyboard_shortcut(0x57, ("ctrl", "alt"), "Ctrl+Alt+W")
    manager = app.TranslationShortcutManager(
        HostWindow(),
        binding,
        hotkey_id=app.SHOW_WINDOW_HOTKEY_ID,
        log_name="show-window",
    )

    assert manager.configure(binding, True) is True
    assert mocked_win32.register_calls == [
        (
            0xCAFE,
            app.SHOW_WINDOW_HOTKEY_ID,
            app.MOD_NOREPEAT | app.MOD_CONTROL | app.MOD_ALT,
            0x57,
        )
    ]
    assert manager.uninstall() is True


def test_show_window_shortcut_manager_supports_mouse_buttons(
    app, mocked_mouse_hook, qapp
):
    binding = mouse_shortcut("xbutton2")
    manager = app.TranslationShortcutManager(
        binding=binding,
        hotkey_id=app.SHOW_WINDOW_HOTKEY_ID,
        log_name="show-window",
    )

    assert manager.configure(binding, True) is True
    assert manager.is_installed() is True
    assert mocked_mouse_hook.instances[-1].button == "xbutton2"
    assert manager.uninstall() is True


def test_show_window_shortcut_restores_without_resetting_content(app):
    calls = []
    window = SimpleNamespace(force_show_window=lambda: calls.append("show"))

    app.TranslationWindow.on_show_window_shortcut_triggered(window)

    assert calls == ["show"]


def test_win32_foreground_activation_attaches_to_the_focused_thread(
    app, mocked_win32
):
    target_hwnd = 0xCAFE
    mocked_win32.window_threads[target_hwnd] = 22

    assert app.win32_force_foreground(target_hwnd) is True

    assert mocked_win32.show_window_calls == [(target_hwnd, app.SW_SHOW)]
    assert mocked_win32.attach_thread_calls == [
        (22, 11, True),
        (22, 11, False),
    ]
    assert mocked_win32.bring_to_top_calls == [target_hwnd]
    assert mocked_win32.set_foreground_calls == [target_hwnd]
    assert mocked_win32.set_active_calls == [target_hwnd]
    assert mocked_win32.set_focus_calls == [target_hwnd]


def test_force_show_keeps_an_already_visible_window_state_while_focusing(
    app, monkeypatch
):
    events = []
    scheduled = []
    window = SimpleNamespace(
        isVisible=lambda: True,
        isMinimized=lambda: False,
        width=lambda: 560,
        height=lambda: 680,
        move=lambda *_args: events.append("move"),
        showNormal=lambda: events.append("show-normal"),
        show=lambda: events.append("show"),
        setHidden=lambda hidden: events.append(("hidden", hidden)),
        raise_=lambda: events.append("raise"),
        activateWindow=lambda: events.append("activate"),
        winId=lambda: 0xCAFE,
        x=lambda: 10,
        y=lambda: 20,
        _force_activate_only=lambda: None,
    )
    monkeypatch.setattr(
        app,
        "QApplication",
        SimpleNamespace(primaryScreen=lambda: None),
    )
    monkeypatch.setattr(
        app,
        "QTimer",
        SimpleNamespace(
            singleShot=lambda delay, callback: scheduled.append(
                (delay, callback)
            )
        ),
    )
    monkeypatch.setattr(
        app,
        "win32_force_foreground",
        lambda hwnd: events.append(("foreground", hwnd)) or True,
    )

    app.TranslationWindow.force_show_window(window)

    assert "move" not in events
    assert "show-normal" not in events
    assert events == [
        "show",
        ("hidden", False),
        "raise",
        "activate",
        ("foreground", 0xCAFE),
    ]
    assert scheduled == [(120, window._force_activate_only)]


@pytest.mark.parametrize("maximized", [False, True])
def test_force_show_leaves_a_hidden_window_where_it_was_left(
    app, monkeypatch, maximized
):
    checks = []
    geometry = QRect(2700, 80, 640, 760)
    window = SimpleNamespace(
        _show_geometry=None,
        isVisible=lambda: False,
        isMinimized=lambda: False,
        isMaximized=lambda: maximized,
        geometry=lambda: QRect(geometry),
        keep_window_on_screen=lambda: checks.append("keep-on-screen"),
        showNormal=lambda: None,
        show=lambda: None,
        setHidden=lambda _hidden: None,
        raise_=lambda: None,
        activateWindow=lambda: None,
        winId=lambda: 0xCAFE,
        x=lambda: 10,
        y=lambda: 20,
        _force_activate_only=lambda: None,
    )
    monkeypatch.setattr(
        app,
        "QTimer",
        SimpleNamespace(singleShot=lambda _delay, _callback: None),
    )
    monkeypatch.setattr(app, "win32_force_foreground", lambda _hwnd: True)

    app.TranslationWindow.force_show_window(window)

    if maximized:
        # Moving would un-maximize it and leave it shifted off-screen.
        assert checks == []
        assert window._show_geometry is None
    else:
        # It is only checked, not centred on the primary screen.
        assert checks == ["keep-on-screen"]
        assert window._show_geometry == geometry


def test_reshown_window_undoes_a_monitor_scale_resize(
    app, monkeypatch, qapp, tmp_path: Path
):
    class SystemResizeEvent(QResizeEvent):
        def spontaneous(self):
            return True

    monkeypatch.setattr(app.TranslationWindow, "setup_tray_icon", lambda self: None)
    monkeypatch.setattr(
        app.TranslationWindow, "setup_translation_shortcut", lambda self: None
    )
    monkeypatch.setattr(app, "win32_force_foreground", lambda _hwnd: True)
    window = app.TranslationWindow(_app_paths(tmp_path), object())
    size = QSize(app.NORMAL_WINDOW_WIDTH, app.NORMAL_WINDOW_HEIGHT)
    geometry = QRect(QPoint(1000, 346), size)
    rescaled = QSize(636, 717)
    try:
        window.setGeometry(geometry)
        window._show_geometry = QRect(geometry)

        # Qt's own resizes and ones that already match are left alone.
        window.resizeEvent(QResizeEvent(rescaled, size))
        window.resizeEvent(SystemResizeEvent(size, size))
        assert window._show_geometry == geometry

        window.setGeometry(997, 331, rescaled.width(), rescaled.height())
        window.resizeEvent(SystemResizeEvent(rescaled, size))
        assert window.geometry() == geometry
        assert window._show_geometry is None

        # Once settled, later resizes (e.g. by the user) are kept.
        window.resize(820, 900)
        window.resizeEvent(SystemResizeEvent(QSize(820, 900), size))
        assert window.size() == QSize(820, 900)

        window._show_geometry = QRect(geometry)
        window._force_activate_only()
        assert window._show_geometry is None
    finally:
        window.hide()
        window.update_notifications.stop()
        window.deleteLater()
        qapp.processEvents()


def test_apply_settings_persists_successful_configuration(
    app, tmp_path: Path
):
    previous = DEFAULT_SETTINGS
    candidate = AppSettings(
        enabled=False,
        shortcut=mouse_shortcut("middle"),
        show_window_shortcut=keyboard_shortcut(
            0x52,
            ("ctrl", "shift"),
            "Ctrl+Shift+R",
        ),
    )
    manager = _ShortcutManagerStub()
    show_window_manager = _ShortcutManagerStub()
    settings_path = tmp_path / "settings.json"
    window, refreshes = _settings_window_stub(
        settings_path,
        previous,
        manager,
        show_window_manager=show_window_manager,
    )

    assert app.TranslationWindow.apply_settings(window, candidate) is True

    assert manager.calls == [(candidate.shortcut, candidate.enabled)]
    assert show_window_manager.calls == [
        (candidate.show_window_shortcut, True)
    ]
    assert load_settings(settings_path) == candidate
    assert window.app_settings == candidate
    assert refreshes == [settings_path]


def test_changing_model_reuses_client_and_updates_worker_snapshot(
    app, monkeypatch, tmp_path, qapp,
):
    old_client = object()
    app.activate_api_runtime(GPTSAPI_API_PROVIDER, old_client)
    old_worker = app.TranslationThread("Existing request")
    config = ApiProviderConfig(
        get_api_provider(GPTSAPI_API_PROVIDER).base_url,
        "my-selected-model", False, True,
    )
    candidate = replace(GPTSAPI_SETTINGS, api_configs={GPTSAPI_API_PROVIDER: config})
    window, _ = _settings_window_stub(
        tmp_path / "settings.json", GPTSAPI_SETTINGS, _ShortcutManagerStub(),
    )
    monkeypatch.setattr(app, "create_credential_store", lambda _provider: None)
    monkeypatch.setattr(app, "create_api_client", lambda *_a, **_kw: pytest.fail("model changes do not need a new client"))

    assert app.TranslationWindow.apply_settings(window, candidate)

    new_worker = app.TranslationThread("Next request")
    assert app.client is old_client
    assert old_worker.runtime.provider.model == get_api_provider(GPTSAPI_API_PROVIDER).model
    assert new_worker.runtime.provider == candidate.resolved_provider()
    assert app.api_provider_for_window(window).supports_vision is False
    assert load_settings(window.settings_path) == candidate


def test_changing_endpoint_rebuilds_client_with_saved_config(
    app, monkeypatch, tmp_path,
):
    old_client, new_client = object(), object()
    app.activate_api_runtime(GPTSAPI_API_PROVIDER, old_client)
    config = ApiProviderConfig("https://other.example/v1", "other-model", True)
    candidate = replace(GPTSAPI_SETTINGS, api_configs={GPTSAPI_API_PROVIDER: config})
    store = SimpleNamespace(target_name="SnipDoTranslate/GPTSAPI", read=lambda: "stored-key")
    window, _ = _settings_window_stub(
        tmp_path / "settings.json", GPTSAPI_SETTINGS, _ShortcutManagerStub(),
        credential_store=store,
    )
    calls = []
    monkeypatch.setattr(app, "create_api_client", lambda *args, **kwargs: calls.append((args, kwargs)) or new_client)

    assert app.TranslationWindow.apply_settings(window, candidate)

    assert calls == [(("stored-key", GPTSAPI_API_PROVIDER), {"config": config})]
    assert app.api_runtime == app.ApiRuntime(candidate.resolved_provider(), new_client)
    assert load_settings(window.settings_path).resolved_provider().base_url == config.base_url


def test_startup_credentials_restore_configured_endpoint_and_model(
    app, monkeypatch, tmp_path,
):
    config = ApiProviderConfig("https://private.example/v1", "private-model", False)
    calls = []
    monkeypatch.setattr(app, "create_credential_store", lambda _provider: object())
    monkeypatch.setattr(app, "resolve_api_key", lambda *_args: SimpleNamespace(key="private-key", migrated=False))
    monkeypatch.setattr(app, "create_api_client", lambda *args, **kwargs: calls.append((args, kwargs)) or object())

    app.initialize_credentials(_app_paths(tmp_path), OPENAI_COMPATIBLE_API_PROVIDER, config)

    assert calls == [(("private-key", OPENAI_COMPATIBLE_API_PROVIDER), {"config": config})]
    assert app.api_runtime.provider == get_api_provider(OPENAI_COMPATIBLE_API_PROVIDER, config)


def test_apply_settings_rolls_shortcut_back_when_save_fails(
    app, monkeypatch, tmp_path: Path
):
    previous = DEFAULT_SETTINGS
    candidate = AppSettings(
        enabled=False,
        shortcut=mouse_shortcut("xbutton2"),
    )
    manager = _ShortcutManagerStub()
    show_window_manager = _ShortcutManagerStub()
    settings_path = tmp_path / "settings.json"
    window, refreshes = _settings_window_stub(
        settings_path,
        previous,
        manager,
        show_window_manager=show_window_manager,
    )
    warnings = []

    def fail_save(_path, _settings):
        raise OSError("synthetic settings write failure")

    monkeypatch.setattr(app, "save_settings_atomic", fail_save)
    monkeypatch.setattr(app, "show_warning", lambda *args: warnings.append(args))

    assert app.TranslationWindow.apply_settings(window, candidate) is False

    assert manager.calls == [
        (candidate.shortcut, candidate.enabled),
        (previous.shortcut, previous.enabled),
    ]
    assert show_window_manager.calls == [
        (candidate.show_window_shortcut, True),
        (previous.show_window_shortcut, True),
    ]
    assert window.app_settings == previous
    assert not settings_path.exists()
    assert refreshes == [settings_path]
    assert warnings and warnings[-1][1] == "Couldn't save settings"


def test_apply_settings_rolls_translation_back_when_show_hotkey_is_unavailable(
    app, monkeypatch, tmp_path: Path
):
    previous = DEFAULT_SETTINGS
    candidate = replace(
        previous,
        shortcut=mouse_shortcut("middle"),
        show_window_shortcut=keyboard_shortcut(
            0x52,
            ("ctrl", "shift"),
            "Ctrl+Shift+R",
        ),
    )
    manager = _ShortcutManagerStub()
    show_window_manager = _ShortcutManagerStub(False)
    window, refreshes = _settings_window_stub(
        tmp_path / "settings.json",
        previous,
        manager,
        show_window_manager=show_window_manager,
    )
    warnings = []
    monkeypatch.setattr(app, "show_warning", lambda *args: warnings.append(args))

    assert app.TranslationWindow.apply_settings(window, candidate) is False

    assert manager.calls == [
        (candidate.shortcut, candidate.enabled),
        (previous.shortcut, previous.enabled),
    ]
    assert show_window_manager.calls == [
        (candidate.show_window_shortcut, True)
    ]
    assert refreshes == [window.settings_path]
    assert warnings and warnings[-1][1] == "Show-window shortcut unavailable"


def test_apply_settings_rejects_duplicate_shortcuts_before_registration(
    app, monkeypatch, tmp_path: Path
):
    duplicate = DEFAULT_SETTINGS.show_window_shortcut
    candidate = replace(DEFAULT_SETTINGS, shortcut=duplicate)
    manager = _ShortcutManagerStub()
    show_window_manager = _ShortcutManagerStub()
    window, refreshes = _settings_window_stub(
        tmp_path / "settings.json",
        DEFAULT_SETTINGS,
        manager,
        show_window_manager=show_window_manager,
    )
    warnings = []
    monkeypatch.setattr(app, "show_warning", lambda *args: warnings.append(args))

    assert app.TranslationWindow.apply_settings(window, candidate) is False

    assert manager.calls == []
    assert show_window_manager.calls == []
    assert refreshes == []
    assert warnings and warnings[-1][1] == "Shortcut conflict"


@pytest.mark.parametrize(
    ("stored_key", "expects_client"),
    [("selected-provider-key", True), ("", False)],
)
@pytest.mark.parametrize("provider_id", [DEEPSEEK_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_switching_provider_uses_only_the_target_provider_credential(
    app,
    monkeypatch,
    tmp_path: Path,
    stored_key: str,
    expects_client: bool,
    provider_id: str,
):
    old_client = object()
    selected_client = object()
    requested_clients = []
    events = []

    class SelectedStoreStub:
        def read(self):
            return stored_key

    target_store = SelectedStoreStub()
    candidate = replace(GPTSAPI_SETTINGS, api_provider=provider_id)
    manager = _ShortcutManagerStub()
    window, _refreshes = _settings_window_stub(
        tmp_path / "settings.json",
        GPTSAPI_SETTINGS,
        manager,
        credential_store=object(),
    )
    app.activate_api_runtime(GPTSAPI_API_PROVIDER, old_client)
    monkeypatch.setenv("GPTSAPI_API_KEY", "wrong-default-provider-key")
    monkeypatch.setattr(
        app,
        "create_credential_store",
        lambda provider: (
            target_store
            if provider == provider_id
            else pytest.fail("unexpected provider")
        ),
    )

    def fake_create_client(key, provider):
        requested_clients.append((key, provider))
        return selected_client

    monkeypatch.setattr(app, "create_api_client", fake_create_client)
    monkeypatch.setattr(app, "record_event", events.append)

    result = app.TranslationWindow.apply_settings(window, candidate)

    assert result is True
    assert window.app_settings == candidate
    assert load_settings(window.settings_path) == candidate
    assert window.credential_store is target_store
    assert app.api_runtime.provider.provider_id == provider_id
    assert app.client is (selected_client if expects_client else None)
    assert requested_clients == (
        [("selected-provider-key", provider_id)]
        if expects_client
        else []
    )
    assert events == [
        app.AppEvent.CREDENTIAL_AVAILABLE
        if expects_client
        else app.AppEvent.CREDENTIAL_MISSING
    ]


def test_provider_switch_is_deferred_while_cancelled_thread_is_still_running(
    app,
    monkeypatch,
    tmp_path: Path,
):
    class RunningThreadStub:
        @staticmethod
        def isRunning():
            return True

    class StoreStub:
        @staticmethod
        def read():
            return ""

    manager = _ShortcutManagerStub()
    window, refreshes = _settings_window_stub(
        tmp_path / "settings.json",
        DEFAULT_SETTINGS,
        manager,
        credential_store=object(),
    )
    window.ocr_thread = RunningThreadStub()
    window.align_thread = None
    window.trans_thread = None
    window.cancel_current_ocr = lambda: None
    warnings = []
    monkeypatch.setattr(app, "create_credential_store", lambda _provider: StoreStub())
    monkeypatch.setattr(app, "show_warning", lambda *args: warnings.append(args))
    candidate = AppSettings(api_provider=DEEPSEEK_API_PROVIDER)

    result = app.TranslationWindow.apply_settings(window, candidate)

    assert result is False
    assert window.app_settings == DEFAULT_SETTINGS
    assert manager.calls == []
    assert refreshes == []
    assert not (tmp_path / "settings.json").exists()
    assert warnings and warnings[-1][1] == "Provider not switched"


@pytest.mark.parametrize("provider_id", [DEEPSEEK_API_PROVIDER, OPENROUTER_API_PROVIDER])
def test_mismatched_credential_target_is_not_reused(app, monkeypatch, provider_id):
    wrong_store = SimpleNamespace(target_name="SnipDoTranslate/GPTSAPI")
    correct_store = SimpleNamespace(
        target_name=get_api_provider(provider_id).credential_target
    )
    window = SimpleNamespace(
        app_settings=AppSettings(api_provider=provider_id),
        credential_store=wrong_store,
    )
    monkeypatch.setattr(
        app,
        "create_credential_store",
        lambda provider: (
            correct_store
            if provider == provider_id
            else pytest.fail("unexpected provider")
        ),
    )

    selected = app.credential_store_for_window(
        window,
        provider_id,
    )

    assert selected is correct_store


@pytest.mark.parametrize("stored", [True, False])
def test_apply_settings_replaces_client_only_after_credential_write_succeeds(
    app, monkeypatch, tmp_path: Path, stored: bool
):
    old_client = object()
    candidate_client = object()
    candidate = replace(GPTSAPI_SETTINGS, shortcut=mouse_shortcut("xbutton2"))
    observed_clients = []
    stored_keys = []
    warnings = []
    events = []

    class CredentialStoreStub:
        target_name = "SnipDoTranslate/GPTSAPI"

        def write(self, key):
            stored_keys.append(key)
            observed_clients.append(app.client)
            return stored

    manager = _ShortcutManagerStub()
    window, _refreshes = _settings_window_stub(
        tmp_path / "settings.json",
        GPTSAPI_SETTINGS,
        manager,
        credential_store=CredentialStoreStub(),
    )
    monkeypatch.setattr(app, "client", old_client)
    monkeypatch.setattr(
        app,
        "create_api_client",
        lambda key, provider=GPTSAPI_API_PROVIDER: (
            candidate_client
            if key == "new-test-key" and provider == GPTSAPI_API_PROVIDER
            else None
        ),
    )
    monkeypatch.setattr(app, "save_settings_atomic", lambda _path, _value: None)
    monkeypatch.setattr(app, "record_event", events.append)
    monkeypatch.setattr(app, "show_warning", lambda *args: warnings.append(args))

    result = app.TranslationWindow.apply_settings(
        window,
        candidate,
        "  new-test-key  ",
    )

    assert stored_keys == ["new-test-key"]
    assert observed_clients == [old_client]
    assert window.app_settings == candidate
    if stored:
        assert result is True
        assert app.client is candidate_client
        assert events == [app.AppEvent.CREDENTIAL_AVAILABLE]
        assert warnings == []
    else:
        assert result is False
        assert app.client is old_client
        assert events == [app.AppEvent.CREDENTIAL_UNAVAILABLE]
        assert warnings and warnings[-1][1] == "Couldn't save API key"


def test_disable_while_suspended_prevents_delayed_resume_from_reinstalling(
    app, mocked_mouse_hook, qapp, tmp_path: Path
):
    previous = DEFAULT_SETTINGS
    candidate = AppSettings(
        enabled=False,
        shortcut=previous.shortcut,
    )
    manager = app.TranslationShortcutManager(binding=previous.shortcut)
    assert manager.configure(previous.shortcut, True) is True
    assert manager.suspend() is True
    assert manager.is_installed() is False

    window, refreshes = _settings_window_stub(
        tmp_path / "settings.json",
        previous,
        manager,
    )
    assert app.TranslationWindow.apply_settings(window, candidate) is True

    # This is the same callback that an already queued 150 ms QTimer invokes.
    app.TranslationWindow.restore_xbutton1_hook(window)

    assert window.app_settings == candidate
    assert manager.enabled is False
    assert manager.is_installed() is False
    assert len(mocked_mouse_hook.instances) == 1
    assert len(refreshes) == 2


def test_stop_shows_beside_the_heading_while_running(edit_window):
    window, workers = edit_window
    assert window.btn_stop.isHidden()
    assert not window.btn_translate.isHidden()

    window.txt_origin.setPlainText("这是一个测试句子。")
    window.start_manual_translation()

    # Translate stays where it is and says what's happening.
    assert not window.btn_stop.isHidden()
    assert not window.btn_translate.isHidden()
    assert not window.btn_translate.isEnabled()
    assert window.btn_translate.text() == "Translating..."

    workers[-1].chunk_received.emit("This is a test sentence.")
    workers[-1].complete()

    assert window.btn_stop.isHidden()
    assert window.btn_translate.isEnabled()
    assert window.btn_translate.text() == "Translate (Ctrl+Enter)"

    assert window.handle_new_request("A selected sentence to translate.")
    assert window.source_mode == "snipdo"
    assert not window.btn_stop.isHidden()
    assert window.btn_translate.isHidden()

    workers[-1].complete()

    assert window.btn_stop.isHidden()
    assert window.btn_translate.isHidden()


def test_a_line_runs_over_the_result_until_the_translation_ends(
    app, edit_window, qapp, motion_on, monkeypatch, wait_until
):
    window, workers = edit_window
    window.show()
    qapp.processEvents()
    line = window.result_line
    places = line.geometry(), window.txt_result.geometry()
    assert not line.is_busy()

    def start():
        window.txt_origin.setPlainText("这是一个测试句子。")
        window.start_manual_translation()
        assert line.is_sweeping()

    start()
    # Text arriving, which ends "Translating..." in the box, doesn't end the line.
    workers[-1].chunk_received.emit("This is a test sentence.\n\n" * 40)
    bar = window.txt_result.verticalScrollBar()
    bar.setValue(bar.maximum())
    assert line.is_busy()
    # The scroll bar's light keeps step with it.
    assert bar.is_sweeping()
    assert bar._place == pytest.approx(line._place, abs=0.02)
    assert (line.geometry(), window.txt_result.geometry()) == places
    workers[-1].complete()
    assert not line.is_busy()
    assert not bar.is_busy()
    wait_until(lambda: not line.is_sweeping())
    assert (line.geometry(), window.txt_result.geometry()) == places

    start()
    window.btn_stop.click()
    assert not line.is_busy()

    start()
    workers[-1].finished.emit(False, "Connection timed out")
    assert not line.is_busy()

    # A new request takes over from one still running.
    start()
    assert window.handle_new_request("A selected sentence to translate.")
    assert line.is_busy()

    def cannot_start(*_args):
        raise RuntimeError("no more threads")

    monkeypatch.setattr(app, "TranslationThread", cannot_start)
    window.handle_new_request("Another selected sentence to translate.")
    assert window.trans_thread is None
    assert not line.is_busy()
    window.hide()


def test_stop_keeps_the_partial_translation_and_drops_later_output(edit_window):
    window, workers = edit_window
    window.txt_origin.setPlainText("这是第一句。这是第二句。")
    window.start_manual_translation()
    worker = workers[-1]
    worker.chunk_received.emit("This is the first sentence.")

    window.btn_stop.click()

    assert worker.stop_requested
    assert window.trans_thread is None
    assert window.btn_stop.isHidden()
    assert not window.btn_translate.isHidden()
    assert window.btn_translate.isEnabled()
    assert window.btn_translate.text() == "Translate (Ctrl+Enter)"
    assert window.btn_copy.isEnabled()
    assert window.full_translation == "This is the first sentence."
    # The stop is noted beside the text rather than added to it.
    assert window.txt_result.toPlainText() == "This is the first sentence."
    assert not window.result_notice.isHidden()
    assert window.lbl_notice.text() == "Stopped"
    assert window.btn_retry.isHidden()
    assert window.translation_history == []

    # The worker only notices at its next chunk; nothing it sends is shown.
    worker.chunk_received.emit(" This is the second sentence.")
    worker.complete()

    assert window.full_translation == "This is the first sentence."
    assert window.txt_result.toPlainText() == "This is the first sentence."
    assert worker not in window.translation_threads
    assert window.translation_history == []


def test_stop_before_any_text_arrives_resets_the_selection_view(edit_window):
    window, workers = edit_window
    assert window.handle_new_request("A selected sentence to translate.")
    assert window.btn_copy.text() == "Translating..."

    window.stop_translation()

    assert workers[-1].stop_requested
    assert window.txt_result.toPlainText() == ""
    assert window.lbl_notice.text() == "Stopped"
    assert window.btn_copy.text() == "Copy"
    assert not window.btn_copy.isEnabled()
    assert window.btn_stop.isHidden()

    # Stopping again, or with nothing running, does nothing.
    window.stop_translation()
    assert window.txt_result.toPlainText() == ""
    assert window.lbl_notice.text() == "Stopped"


def test_a_failed_translation_is_reported_apart_from_the_text(edit_window):
    window, workers = edit_window
    window.txt_origin.setPlainText("这是第一句。这是第二句。")
    window.start_manual_translation()
    workers[-1].chunk_received.emit("This is the first sentence.")

    workers[-1].finished.emit(False, "Connection timed out")

    # The part that arrived stays as it was, with the error in a notice
    # under it that offers to try again.
    assert window.txt_result.toPlainText() == "This is the first sentence."
    assert not window.result_notice.isHidden()
    assert window.lbl_notice.text() == "Translation failed: Connection timed out"
    assert not window.btn_retry.isHidden()
    assert window.translation_history == []

    window.btn_retry.click()

    assert [worker.text for worker in workers] == ["这是第一句。这是第二句。"] * 2
    assert window.result_notice.isHidden()
    assert window.txt_result.toPlainText() == ""


def test_a_failed_selection_translation_can_be_tried_again(edit_window):
    window, workers = edit_window
    assert window.handle_new_request("A selected sentence to translate.")

    workers[-1].finished.emit(False, "Rate limit reached")

    assert window.lbl_notice.text() == "Translation failed: Rate limit reached"
    window.btn_retry.click()

    assert [worker.text for worker in workers] == ["A selected sentence to translate."] * 2
    assert window.source_mode == "snipdo"
    assert window.result_notice.isHidden()


def test_a_missing_key_is_reported_in_the_notice(app, edit_window, monkeypatch):
    window, workers = edit_window
    monkeypatch.setattr(
        app.TranslationWindow, "ensure_api_key", lambda self, **_kwargs: False
    )
    window.txt_origin.setPlainText("这是第一句。")

    window.start_manual_translation()

    assert workers == []
    assert window.txt_result.toPlainText() == ""
    assert window.lbl_notice.text() == (
        "No API key is set, so the translation was cancelled."
    )
    assert not window.btn_retry.isHidden()


def test_section_labels_sit_on_the_card_without_outlines(edit_window, qapp):
    window, _workers = edit_window
    labels = (window.lbl_origin, window.lbl_result, window.lbl_dictionary_arrow)
    window.show()
    qapp.processEvents()
    # Blank labels, so every pixel they cover should be the card's own white;
    # the card's style once drew its rounded outline around each of them.
    for label in labels:
        label.setText("")
        label.setMinimumWidth(24)
    qapp.processEvents()

    image = window.card_frame.grab().toImage()
    for label in labels:
        assert label.isVisible()
        rect = label.geometry()
        colours = {
            image.pixelColor(x, y).name()
            for x in range(rect.left(), rect.right() + 1)
            for y in range(rect.top(), rect.bottom() + 1)
        }
        assert colours == {"#ffffff"}, label.objectName() or label.text()
    window.hide()


def test_stopping_the_back_translation_keeps_what_arrived(edit_window, back_workers):
    window, workers = edit_window
    window.app_settings = replace(window.app_settings, back_translation=True)
    _translate_manually(window, workers, "这是一个测试句子。", "This is a test.")
    worker = back_workers[-1]

    assert not window.btn_stop_back_translation.isHidden()
    # The main Stop belongs to the translation, which has finished.
    assert window.btn_stop.isHidden()
    assert not window.btn_translate.isHidden()

    worker.chunk_received.emit("这是一")
    window.btn_stop_back_translation.click()

    assert worker.stop_requested
    assert window.back_thread is None
    assert window.btn_stop_back_translation.isHidden()
    assert window.txt_back_translation.toPlainText() == "这是一\n\n[Back-translation stopped]"

    worker.complete("个测试。")

    assert window.txt_back_translation.toPlainText() == "这是一\n\n[Back-translation stopped]"
    assert worker not in window.translation_threads

    window.sync_back_translation()
    assert window.txt_back_translation.toPlainText() == "这是一\n\n[Back-translation stopped]"

    window.start_back_translation()
    back_workers[-1].complete("这是一个测试。")
    assert window.btn_stop_back_translation.isHidden()

    window.start_back_translation()
    window.stop_back_translation()
    assert window.txt_back_translation.toPlainText() == "[Back-translation stopped]"


class _ClosableStream:
    def __init__(self, contents, on_next=None):
        self.contents = list(contents)
        self.on_next = on_next
        self.closed = 0

    def __iter__(self):
        for content in self.contents:
            if self.on_next is not None:
                self.on_next()
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=content))]
            )

    def close(self):
        self.closed += 1


def _run_translation_thread(app, stream):
    api_client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **_kwargs: stream)
        )
    )
    app.activate_api_runtime(GPTSAPI_API_PROVIDER, api_client)
    thread = app.TranslationThread("A sentence to translate.", "auto")
    chunks = []
    outcomes = []
    thread.chunk_received.connect(chunks.append)
    thread.finished.connect(lambda success, error: outcomes.append((success, error)))
    return thread, chunks, outcomes


def test_translation_thread_closes_a_stopped_stream_at_once(app, qapp):
    stream = _ClosableStream(["First part.", " Second part.", " Third part."])
    thread, chunks, outcomes = _run_translation_thread(app, stream)
    stream.on_next = lambda: chunks and thread.request_stop()

    thread.run()

    assert chunks == ["First part."]
    assert outcomes == [(False, app.CANCELLED_ERROR)]
    assert stream.closed == 1


def test_translation_thread_closes_a_finished_stream(app, qapp):
    stream = _ClosableStream(["Whole translation."])
    thread, chunks, outcomes = _run_translation_thread(app, stream)

    thread.run()

    assert chunks == ["Whole translation."]
    assert outcomes == [(True, "")]
    assert stream.closed == 1


def test_long_render_formats_the_document_in_one_edit(edit_window):
    window, _workers = edit_window
    widget = window.txt_result
    changes = []
    widget.document().contentsChange.connect(lambda *args: changes.append(args))
    paragraphs = [f"Paragraph {index} of a long translation." for index in range(200)]
    paragraphs[50] = "## A heading"
    paragraphs[51] = "- a list item"

    assert window.render_markdown_text(widget, "\n\n".join(paragraphs), "result")

    # Loading the Markdown plus one batched formatting pass; formatting each
    # of the 200 blocks separately reported 400 changes.
    assert len(changes) <= 5
    document = widget.document()
    assert document.blockCount() == 200
    heading = document.findBlockByNumber(50)
    assert heading.blockFormat().headingLevel() == 2
    assert heading.blockFormat().lineHeight() == 140
    body = document.findBlockByNumber(199)
    assert body.blockFormat().lineHeight() == 140
    fragment = body.begin().fragment()
    assert fragment.charFormat().foreground().color().name() == "#2c3e50"


def test_long_source_is_inserted_in_one_edit(edit_window):
    window, _workers = edit_window
    window.original_paragraphs = [f"Paragraph {index}." for index in range(200)]
    window.current_request_is_structured = False
    changes = []
    window.txt_origin.document().contentsChange.connect(
        lambda *args: changes.append(args)
    )

    window.populate_original_text()

    # Clearing plus one batched insertion instead of three per paragraph.
    assert len(changes) <= 4
    assert window.txt_origin.document().blockCount() == 200
    assert window.txt_origin.toPlainText().split("\n") == window.original_paragraphs


def test_effective_mode_is_reused_until_text_or_languages_change(
    app, edit_window, monkeypatch
):
    window, _workers = edit_window
    scans = []
    original = app.resolve_auto_translation_mode

    def counting(text, source_lang="auto", target_lang="default"):
        scans.append((text, source_lang, target_lang))
        return original(text, source_lang, target_lang)

    monkeypatch.setattr(app, "resolve_auto_translation_mode", counting)
    text = "这是一个用于测试的中文句子。"

    assert window.resolve_effective_mode(text) == "zh2en"
    assert window.resolve_effective_mode(text) == "zh2en"
    assert len(scans) == 1

    window.cbo_dictionary_target.setCurrentIndex(
        window.cbo_dictionary_target.findData("zh")
    )
    assert window.resolve_effective_mode(text) == "en2zh"
    assert len(scans) == 2

    window.content_mode_override = "dictionary"
    assert window.resolve_effective_mode(text) == "dictionary"
    window.content_mode_override = "auto"
    assert window.resolve_effective_mode(text) == "en2zh"
    assert len(scans) == 2

    assert window.resolve_effective_mode("Another English sentence.") == "en2zh"
    assert len(scans) == 3


def test_selection_changes_do_not_rescan_the_source(app, edit_window, monkeypatch):
    window, workers = edit_window
    source = " ".join(["A long selected passage to translate."] * 50)
    assert window.handle_new_request(source)
    workers[-1].chunk_received.emit("一段很长的译文。")
    workers[-1].complete()
    scans = []
    monkeypatch.setattr(
        app, "is_dictionary_mode", lambda text: scans.append(text) or False
    )

    for end in range(10, 60, 5):
        cursor = window.txt_origin.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(end, cursor.MoveMode.KeepAnchor)
        window.txt_origin.setTextCursor(cursor)

    assert scans == []
    assert not window.btn_align_selection.isHidden()


def test_settings_dialog_offers_completion_notifications_on_the_general_page(
    app, qapp
):
    dialog = app.SettingsDialog(
        DEFAULT_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        general = dialog.pages.widget(0)
        assert dialog.page_list.item(0).text() == "General"
        assert general.isAncestorOf(dialog.chk_completion_notifications)
        assert dialog.chk_completion_notifications.isChecked()

        dialog.chk_completion_notifications.setChecked(False)

        assert dialog.candidate_settings() == replace(
            DEFAULT_SETTINGS, completion_notifications=False
        )
    finally:
        dialog.deleteLater()
        qapp.processEvents()

    settings = replace(DEFAULT_SETTINGS, completion_notifications=False)
    dialog = app.SettingsDialog(
        settings,
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        assert not dialog.chk_completion_notifications.isChecked()
        assert dialog.candidate_settings() == settings
    finally:
        dialog.deleteLater()
        qapp.processEvents()


def _text_start(view, card):
    cursor = view.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.Start)
    return view.viewport().mapTo(card, view.cursorRect(cursor).topLeft()).x()


def test_text_boxes_are_single_shapes_with_their_text_lined_up(
    app, edit_window, back_workers, qapp
):
    window, workers = edit_window
    window.app_settings = replace(window.app_settings, back_translation=True)
    _translate_manually(window, workers, "这是一个测试句子。", "This is a test.")
    back_workers[-1].chunk_received.emit("这是一个测试句子。")
    back_workers[-1].complete()
    window.show()
    qapp.processEvents()

    card = window.card_frame
    views = (window.txt_origin, window.txt_result, window.txt_back_translation)
    # The translation once started 4 px from its edge and the boxes 12 px in.
    assert len({_text_start(view, card) for view in views}) == 1
    # A tinted box, without the bar that ran down its left side.
    image = card.grab().toImage()
    for view, tint in ((window.txt_origin, "#fbfcff"), (window.txt_back_translation, "#fbfcff")):
        left_middle = view.mapTo(card, QPoint(0, view.height() // 2))
        assert image.pixelColor(left_middle).name() == tint
    window.hide()


def test_a_running_translation_moves_no_button(edit_window, qapp):
    window, workers = edit_window
    window.show()
    qapp.processEvents()
    buttons = (
        window.btn_clear_origin, window.btn_ocr_clipboard, window.btn_history,
        window.btn_translate, window.btn_copy, window.btn_hide,
    )
    before = [button.geometry() for button in buttons]

    window.txt_origin.setPlainText("这是第一句。")
    window.start_manual_translation()
    qapp.processEvents()

    assert [button.geometry() for button in buttons] == before
    # Stop is a small chip by the translation's heading, not a big button.
    stop = window.btn_stop
    assert stop.isVisible()
    assert abs(stop.mapTo(window, QPoint(0, 0)).y() - window.lbl_result.mapTo(window, QPoint(0, 0)).y()) < 12
    assert stop.height() < window.btn_translate.height()
    # As tall as Back-translate, beside it in the same row.
    assert stop.height() == window.btn_back_translation.height()
    window.hide()


def test_source_boxes_take_the_faint_tint_and_fade_into_it(edit_window):
    window, _workers = edit_window

    for view in (window.txt_origin, window.txt_back_translation):
        view.ensurePolished()
        assert view.palette().color(QPalette.ColorRole.Base).name() == "#fbfcff"
    # Back-translated text fades in behind veils of the box's own colour.
    assert window.txt_back_translation.text_reveal._background.name() == "#fbfcff"


@pytest.mark.parametrize(
    ("source", "waiting"),
    [("这是第一句。这是第二句。", "Translating..."), ("serendipity", "Looking up...")],
)
def test_the_result_says_what_it_is_waiting_for(edit_window, source, waiting):
    window, workers = edit_window
    window.txt_origin.setPlainText(source)

    window.start_manual_translation()

    assert window.txt_result.toPlainText() == ""
    assert window.txt_result.placeholderText() == waiting

    workers[-1].chunk_received.emit("Result")
    assert window.txt_result.placeholderText() == "The translation appears here."
    workers[-1].complete()
    assert window.txt_result.placeholderText() == "The translation appears here."


def _shown_tooltip(widget):
    point = QPoint(4, widget.height() // 2)
    QApplication.sendEvent(
        widget, QHelpEvent(QEvent.Type.ToolTip, point, widget.mapToGlobal(point))
    )
    return next(
        tip for tip in QApplication.topLevelWidgets()
        if tip.metaObject().className() == "QTipLabel" and tip.isVisible()
    )


@pytest.mark.parametrize("name", ["btn_back_translation", "lbl_model_name", "btn_settings"])
def test_main_window_tooltips_are_dark_and_wrapped(edit_window, qapp, name):
    window, _workers = edit_window
    window.show()
    qapp.processEvents()
    widget = getattr(window, name)

    tip = _shown_tooltip(widget)
    qapp.processEvents()

    assert tip.grab().toImage().pixelColor(2, 2).name() == "#303133"
    # The longest one once ran across the screen on a single line.
    assert tip.width() <= 360
    QToolTip.hideText()
    window.hide()


def test_moving_straight_between_tooltips_keeps_their_padding(edit_window, qapp):
    window, _workers = edit_window
    window.show()
    qapp.processEvents()

    first = _shown_tooltip(window.btn_settings)
    padding = (first.contentsMargins().left(), first.contentsMargins().top())
    second = _shown_tooltip(window.lbl_model_name)

    # Qt handed the showing tooltip over to the next widget, and on Windows
    # the handed-over one lost its padding; each now starts afresh.
    assert second is not first
    assert (second.contentsMargins().left(), second.contentsMargins().top()) == padding
    assert padding[0] >= 8
    QToolTip.hideText()
    window.hide()


def test_settings_buttons_match_the_main_window(app, qapp):
    dialog = app.SettingsDialog(
        DEFAULT_SETTINGS,
        api_key_configured=False,
        environment_key_active=False,
    )
    dialog.page_list.setCurrentRow(dialog._api_page)
    dialog.show()
    qapp.processEvents()

    box = dialog.findChild(QDialogButtonBox)
    for kind, colour in (
        (QDialogButtonBox.StandardButton.Save, "#eaf1fe"),
        (QDialogButtonBox.StandardButton.Cancel, "#f2f4f7"),
    ):
        button = box.button(kind)
        image = button.grab().toImage()
        assert image.pixelColor(4, button.height() // 2).name() == colour
    # Fetch models stands as tall as the model box beside it.
    assert dialog.fetch_models_button.height() == dialog.model_combo.height()
    dialog.reject()
    dialog.deleteLater()
    qapp.processEvents()


def test_selected_text_is_tinted_with_its_sides_colour_not_windows_blue(edit_window):
    window, _workers = edit_window

    # Blue for the source and its back-translation, teal for the translation.
    for view, tint in (
        (window.txt_origin, "#d3dffb"),
        (window.txt_result, "#cbefeb"),
        (window.txt_back_translation, "#d3dffb"),
    ):
        view.ensurePolished()
        assert view.palette().color(QPalette.ColorRole.Highlight).name() == tint
        assert view.palette().color(QPalette.ColorRole.HighlightedText).name() == "#303133"


def test_the_empty_result_says_where_the_translation_appears(app, edit_window):
    window, _workers = edit_window

    assert window.source_mode == "manual"
    assert window.txt_result.placeholderText() == "The translation appears here."

    window.shortcut_manager = SimpleNamespace(is_installed=lambda: True)
    window.refresh_result_hint()
    assert window.txt_result.placeholderText() == (
        "The translation appears here. You can also select text in any app "
        "and press Mouse back button."
    )

    # A selection translation fills the result itself.
    assert window.handle_new_request("A selected sentence to translate.")
    assert window.txt_result.placeholderText() == "Translating..."


def test_dictionary_results_drop_what_does_not_apply(edit_window, qapp):
    window, workers = edit_window
    window.show()
    qapp.processEvents()

    assert window.handle_new_request("serendipity")
    qapp.processEvents()

    assert window.btn_back_translation.isHidden()
    # One word gets a box its own size, leaving the room to the entry.
    assert window.txt_origin.maximumHeight() < 80
    workers[-1].complete()

    assert window.handle_new_request("A selected sentence to translate.")
    qapp.processEvents()

    assert not window.btn_back_translation.isHidden()
    assert window.txt_origin.maximumHeight() == 180
    window.hide()


@pytest.mark.parametrize(
    ("stamp", "english", "chinese"),
    [
        ("2026-11-05 04:00:07", "Today 04:00", "今天 04:00"),
        ("2026-11-04 21:13:55", "Yesterday 21:13", "昨天 21:13"),
        ("2026-03-02 09:12:00", "Mar 2 09:12", "3月2日 09:12"),
        ("2025-12-31 23:59:00", "2025-12-31", "2025-12-31"),
        ("not a time", "not a time", "not a time"),
    ],
)
def test_history_times_read_like_a_clock(app, stamp, english, chinese):
    from datetime import datetime

    now = datetime(2026, 11, 5, 18, 30)

    assert app.history_time_label(stamp, now) == english
    set_ui_language("zh-CN")
    assert app.history_time_label(stamp, now) == chinese


def test_streamed_translation_and_back_translation_fade_in(
    edit_window, back_workers, qapp, motion_on, wait_until
):
    window, workers = edit_window
    window.app_settings = replace(window.app_settings, back_translation=True)
    window.show()
    qapp.processEvents()
    window.txt_origin.setPlainText("这是第一句。")
    window.start_manual_translation()

    workers[-1].chunk_received.emit("This is the first sentence.")
    window.flush_live_translation()
    assert window.txt_result.text_reveal.is_revealing()

    workers[-1].complete()
    back_workers[-1].chunk_received.emit("这是第一句。")
    window.render_back_translation()
    assert window.txt_back_translation.text_reveal.is_revealing()

    # A new translation starts with nothing left fading.
    window.start_manual_translation()
    assert not window.txt_result.text_reveal.is_revealing()
    assert not window.txt_back_translation.text_reveal.is_revealing()
    window.hide()


# ---------- reading text from images ----------


class _Signal:
    def __init__(self):
        self.callbacks = []

    def connect(self, callback):
        self.callbacks.append(callback)

    def emit(self, *args):
        for callback in self.callbacks:
            callback(*args)


def _ocr_image(width=120, height=40):
    from PyQt6.QtGui import QColor, QImage

    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#FFFFFF"))
    return image


@pytest.fixture
def ocr_window(app, edit_window, monkeypatch):
    window, workers = edit_window
    readers = []

    class OcrWorker:
        def __init__(self, image_data_url):
            self.image_data_url = image_data_url
            self.finished = _Signal()
            self.running = False
            self.stop_requested = False
            readers.append(self)

        def start(self):
            self.running = True

        def isRunning(self):
            return self.running

        def request_stop(self):
            self.stop_requested = True

        def wait(self, _timeout):
            self.running = False
            return True

        def complete(self, success, text, error=""):
            self.running = False
            self.finished.emit(success, text, error)

    monkeypatch.setattr(app, "OcrThread", OcrWorker)
    return window, workers, readers


def test_a_pasted_screenshot_shows_in_the_box_while_it_is_read(ocr_window, qapp):
    window, workers, readers = ocr_window
    window.show()
    window.txt_origin.set_source_text("Typed before")
    mime = QMimeData()
    mime.setImageData(_ocr_image())

    window.txt_origin.insertFromMimeData(mime)
    qapp.processEvents()

    assert len(readers) == 1
    assert readers[0].image_data_url.startswith("data:image/png;base64,")
    assert window.ocr_preview.isVisible()
    assert window.txt_origin.toPlainText() == ""
    assert window.lbl_origin.text() == "FROM IMAGE"
    assert window.lbl_result.text() == "READING TEXT"
    assert window.btn_stop.isVisible()
    assert window.btn_stop.toolTip() == "Stop reading the image"
    # The image has a line of its own; the translation's waits its turn.
    assert not window.result_line.is_busy()
    # The buttons keep their names while the image is read.
    assert window.btn_translate.text() == "Translate (Ctrl+Enter)"
    assert not window.btn_translate.isEnabled()
    assert window.btn_copy.text() == "Copy"

    readers[0].complete(True, "Recognized line")
    qapp.processEvents()

    assert window.txt_origin.source_text() == "Recognized line"
    assert not window.txt_origin.isReadOnly()
    assert not window.ocr_preview.isVisible()
    assert window.origin_image_bar.isVisible()
    assert not window.origin_image_bar.image().isNull()
    QTest.qWait(120)
    assert workers[-1].text == "Recognized line"
    assert window.result_line.is_busy()
    window.hide()


def test_text_copied_with_a_picture_of_it_pastes_as_text(ocr_window):
    window, _workers, readers = ocr_window
    mime = QMimeData()
    mime.setText("Word paragraph")
    mime.setImageData(_ocr_image())

    window.txt_origin.insertFromMimeData(mime)

    assert readers == []
    assert "Word paragraph" in window.txt_origin.toPlainText()


def test_stopping_a_read_gives_back_what_was_typed(ocr_window):
    window, _workers, readers = ocr_window
    window.txt_origin.set_source_text("Typed before")

    window.start_image_ocr(_ocr_image())
    window.btn_stop.click()

    assert readers[0].stop_requested
    assert window.txt_origin.source_text() == "Typed before"
    assert not window.txt_origin.isReadOnly()
    assert window.lbl_notice.text() == "Stopped"
    assert window.btn_stop.isHidden()
    # A late answer from the stopped reader changes nothing.
    readers[0].complete(True, "Late text")
    assert window.txt_origin.source_text() == "Typed before"


def test_a_failed_read_can_be_retried_with_the_same_image(ocr_window):
    window, _workers, readers = ocr_window
    window.txt_origin.set_source_text("Typed before")

    window.start_image_ocr(_ocr_image())
    readers[0].complete(False, "", "network down")

    assert "network down" in window.lbl_notice.text()
    assert not window.btn_retry.isHidden()
    assert window.txt_origin.source_text() == "Typed before"
    window.btn_retry.click()
    assert len(readers) == 2
    assert readers[1].image_data_url == readers[0].image_data_url


def test_an_image_without_text_offers_no_retry(ocr_window):
    window, _workers, readers = ocr_window

    window.start_image_ocr(_ocr_image())
    readers[0].complete(True, "   ")

    assert "OCR failed" in window.lbl_notice.text()
    assert window.btn_retry.isHidden()


def test_a_new_image_replaces_one_still_being_read(ocr_window):
    window, _workers, readers = ocr_window

    window.start_image_ocr(_ocr_image())
    window.start_image_ocr(_ocr_image(60, 20))
    readers[0].complete(True, "Old text")

    assert len(readers) == 2
    assert window.ocr_thread is readers[1]
    assert window.txt_origin.toPlainText() == ""
    readers[1].complete(True, "New text")
    assert window.txt_origin.source_text() == "New text"


def test_clear_drops_the_image_bar(ocr_window):
    window, _workers, readers = ocr_window
    window.start_image_ocr(_ocr_image())
    readers[0].complete(True, "Recognized line")
    window.cancel_current_translation()

    window.clear_manual_origin()

    assert window.origin_image_bar.isHidden()
    assert window.origin_image_bar.image().isNull()


def test_copy_text_copies_the_text_read(ocr_window):
    window, _workers, readers = ocr_window
    window.start_image_ocr(_ocr_image())
    readers[0].complete(True, "Recognized line")

    window.origin_image_bar.btn_copy.click()

    assert QApplication.clipboard().text() == "Recognized line"
    assert window.origin_image_bar.btn_copy.text() == "Copied"


def test_snip_steps_the_window_aside_and_brings_it_back_if_cancelled(
    app, ocr_window, monkeypatch, qapp
):
    window, _workers, _readers = ocr_window
    window.show()
    qapp.processEvents()
    starts = []
    shown = []
    monkeypatch.setattr(
        window.screen_snip,
        "start",
        lambda key=None, *, delay=0.0: starts.append((key, delay)) or True,
    )
    monkeypatch.setattr(app.TranslationWindow, "force_show_window", lambda self: shown.append(True))

    window.start_snip(trigger_key=0x4F)

    assert starts == [(0x4F, app.SNIP_HIDE_SETTLE_SECONDS)]
    assert not window.isVisible()
    window.on_snip_cancelled()
    assert shown == [True]


def test_snip_from_a_hidden_window_leaves_it_hidden_when_cancelled(
    app, ocr_window, monkeypatch
):
    window, _workers, _readers = ocr_window
    starts = []
    shown = []
    monkeypatch.setattr(
        window.screen_snip,
        "start",
        lambda key=None, *, delay=0.0: starts.append((key, delay)) or True,
    )
    monkeypatch.setattr(app.TranslationWindow, "force_show_window", lambda self: shown.append(True))

    window.start_snip()
    window.on_snip_cancelled()

    assert starts == [(None, 0.0)]
    assert shown == []


def test_snip_needs_a_provider_that_reads_images(app, ocr_window, monkeypatch):
    window, _workers, _readers = ocr_window
    window.app_settings = replace(window.app_settings, api_provider=DEEPSEEK_API_PROVIDER)
    monkeypatch.setattr(
        window.screen_snip, "start", lambda *_args, **_kwargs: pytest.fail("no snip")
    )

    window.start_snip()

    assert "doesn't support image OCR" in window.lbl_notice.text()


def test_a_snip_that_cannot_open_suggests_win_shift_s(ocr_window):
    window, _workers, _readers = ocr_window

    window.on_snip_unavailable()

    assert "Win+Shift+S" in window.lbl_notice.text()


def test_a_captured_snip_is_read(ocr_window):
    window, _workers, readers = ocr_window

    window.on_snip_captured(_ocr_image())

    assert len(readers) == 1
    assert not window.ocr_preview.image().isNull()


def test_screen_snip_hands_back_the_snip_and_restores_the_clipboard(
    app, qapp, monkeypatch
):
    clipboard = QApplication.clipboard()
    clipboard.setText("kept text")
    sequence = [100]
    opened = []

    def open_overlay():
        opened.append(True)
        clipboard.setImage(_ocr_image())
        sequence[0] += 1
        return True

    monkeypatch.setattr(app, "get_clipboard_sequence_number", lambda: sequence[0])
    monkeypatch.setattr(app, "copy_keys_released", lambda _key=None: True)
    monkeypatch.setattr(app, "open_snip_overlay", open_overlay)
    monkeypatch.setattr(app, "SnipOverlayTracker", lambda: SimpleNamespace(is_open=lambda: True))
    snip = app.ScreenSnip()
    captured = []
    snip.captured.connect(captured.append)

    assert snip.start()
    assert snip.start() is False
    QTest.qWait(300)

    assert opened == [True]
    assert len(captured) == 1
    assert captured[0].size() == _ocr_image().size()
    assert clipboard.text() == "kept text"
    assert not snip.is_active()


def test_screen_snip_reports_a_closed_overlay_as_cancelled(app, qapp, monkeypatch):
    import windows_snip

    overlay = {"open": True}
    monkeypatch.setattr(windows_snip, "CLIPBOARD_SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(app, "get_clipboard_sequence_number", lambda: 5)
    monkeypatch.setattr(app, "copy_keys_released", lambda _key=None: True)
    monkeypatch.setattr(app, "open_snip_overlay", lambda: True)
    monkeypatch.setattr(
        app, "SnipOverlayTracker", lambda: SimpleNamespace(is_open=lambda: overlay["open"])
    )
    snip = app.ScreenSnip()
    outcomes = []
    snip.cancelled.connect(lambda: outcomes.append("cancelled"))
    snip.captured.connect(lambda _image: outcomes.append("captured"))

    snip.start()
    QTest.qWait(200)
    overlay["open"] = False
    QTest.qWait(250)

    assert outcomes == ["cancelled"]
    assert not snip.is_active()


def test_screen_snip_reports_when_windows_cannot_open_it(app, qapp, monkeypatch):
    monkeypatch.setattr(app, "copy_keys_released", lambda _key=None: True)
    monkeypatch.setattr(app, "open_snip_overlay", lambda: False)
    snip = app.ScreenSnip()
    outcomes = []
    snip.unavailable.connect(lambda: outcomes.append("unavailable"))

    snip.start()
    QTest.qWait(200)

    assert outcomes == ["unavailable"]


def test_screen_snip_waits_for_the_shortcut_keys_to_be_released(app, qapp, monkeypatch):
    released = {"keys": False}
    opened = []
    monkeypatch.setattr(app, "copy_keys_released", lambda _key=None: released["keys"])
    monkeypatch.setattr(app, "open_snip_overlay", lambda: opened.append(True) or True)
    monkeypatch.setattr(app, "SnipOverlayTracker", lambda: SimpleNamespace(is_open=lambda: True))
    snip = app.ScreenSnip()

    snip.start(0x4F)
    QTest.qWait(200)
    assert opened == []
    released["keys"] = True
    QTest.qWait(200)
    assert opened == [True]
    snip.stop()


def test_snip_shortcut_must_differ_from_the_others(app, edit_window, monkeypatch):
    window, _workers = edit_window
    warnings = []
    monkeypatch.setattr(app, "show_warning", lambda _parent, title, text: warnings.append(text))

    for clash in (window.app_settings.shortcut, window.app_settings.show_window_shortcut):
        assert window.apply_settings(replace(window.app_settings, snip_shortcut=clash)) is False

    assert len(warnings) == 2
    assert "snip-and-read" in warnings[0]


def test_settings_dialog_records_the_snip_shortcut(app, qapp):
    binding = keyboard_shortcut(0x53, ("ctrl", "shift"), "Ctrl+Shift+S")
    dialog = app.SettingsDialog(
        replace(DEFAULT_SETTINGS, snip_shortcut=binding),
        api_key_configured=False,
        environment_key_active=False,
    )
    try:
        assert dialog.snip_shortcut_button.binding == binding
        assert dialog.candidate_settings().snip_shortcut == binding
    finally:
        dialog.reject()


def test_plain_source_text_keeps_following_the_screen_hinting(edit_window):
    # Text that fixed its hinting when it arrived would keep 100% hinting
    # after the window moves to a 150% screen.
    window, _workers = edit_window

    assert window.handle_new_request("A plain sentence to translate.")

    char_format = window.txt_origin.document().firstBlock().begin().fragment().charFormat()
    assert window.txt_origin.toPlainText() == "A plain sentence to translate."
    assert char_format.hasProperty(QTextFormat.Property.FontPixelSize)
    assert not char_format.hasProperty(QTextFormat.Property.FontHintingPreference)


def test_empty_translation_box_hint_keeps_its_size_after_history_and_clear(
    edit_window, monkeypatch, qapp
):
    # A history entry renders at 15 px; once the window had moved screens,
    # Clear left the hint in the empty box at that size.
    window, _workers = edit_window
    monkeypatch.setattr(window, "start_back_translation", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        ui_controls.QApplication,
        "allWidgets",
        lambda: [window, *window.findChildren(QWidget)],
    )
    hint_font = window.txt_result.viewport().font()
    started = (hint_font.pixelSize(), hint_font.pointSizeF())
    original = qapp.font()
    try:
        window.load_history_entry(
            {"time": "2026-11-11 01:20:00", "mode": "auto", "source": "Hello", "result": "你好"}
        )
        suit_text_to_screen(SimpleNamespace(devicePixelRatio=lambda: 1.5))

        window.clear_manual_origin()

        hint_font = window.txt_result.viewport().font()
        assert window.txt_result.toPlainText() == ""
        assert (hint_font.pixelSize(), hint_font.pointSizeF()) == started
        assert window.txt_result.font().pixelSize() == -1
    finally:
        qapp.setFont(original)


@pytest.fixture
def make_window(app, monkeypatch, qapp, tmp_path):
    monkeypatch.setattr(app.TranslationWindow, "setup_tray_icon", lambda self: None)
    monkeypatch.setattr(
        app.TranslationWindow, "setup_translation_shortcut", lambda self: None
    )
    monkeypatch.setattr(app, "win32_force_foreground", lambda _hwnd: True)
    windows = []

    def make():
        window = app.TranslationWindow(_app_paths(tmp_path), object())
        windows.append(window)
        return window

    yield make
    for window in windows:
        window.hide()
        window.update_notifications.stop()
        window.deleteLater()
    qapp.processEvents()


def test_window_reopens_where_it_was_left_even_after_a_restart(app, make_window, qapp):
    area = QApplication.primaryScreen().availableGeometry()
    left = QRect(area.x() + 50, area.y() + 60, 640, 760)
    window = make_window()
    window.show()
    qapp.processEvents()
    window.setGeometry(left)

    window.hide()
    window.force_show_window()
    assert window.geometry() == left

    window.hide()
    restarted = make_window()
    assert restarted.geometry() == left
    assert not restarted.isMaximized()


def test_maximized_window_reopens_maximized_after_a_restart(app, make_window, qapp):
    area = QApplication.primaryScreen().availableGeometry()
    left = QRect(area.x() + 50, area.y() + 60, 640, 760)
    window = make_window()
    window.show()
    qapp.processEvents()
    window.setGeometry(left)
    window.showMaximized()
    qapp.processEvents()

    window.hide()
    restarted = make_window()

    assert restarted.isMaximized()
    assert restarted.geometry() == left


def test_window_left_on_a_screen_now_gone_opens_on_the_mouse_screen(
    app, make_window, monkeypatch, tmp_path
):
    # It was on a monitor that has been unplugged since.
    save_window_placement_atomic(
        _app_paths(tmp_path).data_dir / app.WINDOW_PLACEMENT_FILE_NAME,
        WindowPlacement(5000, 80, 640, 760),
    )
    pointer = QPoint(3000, 400)
    pointer_area = QRect(2560, 0, 1707, 960)
    monkeypatch.setattr(app, "QCursor", SimpleNamespace(pos=lambda: pointer))
    monkeypatch.setattr(
        app.QApplication,
        "screenAt",
        lambda point: SimpleNamespace(availableGeometry=lambda: pointer_area)
        if point == pointer
        else None,
    )

    window = make_window()

    expected = fresh_place((2560, 0, 1707, 960), (640, 760))
    assert (window.x(), window.y()) == expected[:2]
    assert window.size() == QSize(640, 760)


def test_new_translation_keeps_the_size_the_user_gave_the_window(edit_window):
    window, _workers = edit_window
    window.resize(900, 820)

    assert window.handle_new_request("A plain sentence to translate.")

    assert window.size() == QSize(900, 820)
