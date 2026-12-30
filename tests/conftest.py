import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

import ui_motion
from app_i18n import DEFAULT_UI_LANGUAGE, set_ui_language

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.pop("GPTSAPI_API_KEY", None)
os.environ.pop("DEEPSEEK_API_KEY", None)
os.environ.pop("OPENROUTER_API_KEY", None)
os.environ.pop("OPENAI_API_KEY", None)


@pytest.fixture(autouse=True)
def english_ui():
    """Each test starts and ends with the default English UI text."""
    set_ui_language(DEFAULT_UI_LANGUAGE)
    yield
    set_ui_language(DEFAULT_UI_LANGUAGE)


@pytest.fixture(autouse=True)
def no_real_app_credentials(monkeypatch):
    """Tests never read, write or delete the app's own stored API keys.

    A test whose stubs miss a provider would otherwise reach Windows
    Credential Manager, and its failure could print a real key. Tests of
    the store itself use random UUID targets and are unaffected.
    """
    import credential_store

    native = credential_store._WindowsCredentialApi
    real_read, real_write, real_delete = native.read, native.write, native.delete

    def refuse(target_name):
        if str(target_name or "").startswith("SnipDoTranslate/"):
            raise AssertionError("tests must not touch the app's real stored API keys")

    def read(self, target_name):
        refuse(target_name)
        return real_read(self, target_name)

    def write(self, credential):
        refuse(credential.TargetName)
        return real_write(self, credential)

    def delete(self, target_name):
        refuse(target_name)
        return real_delete(self, target_name)

    monkeypatch.setattr(native, "read", read)
    monkeypatch.setattr(native, "write", write)
    monkeypatch.setattr(native, "delete", delete)


@pytest.fixture(autouse=True)
def openrouter_catalog_offline(monkeypatch):
    """Opening the API page asks OpenRouter about the model; tests never do.

    Each lookup starts with nothing remembered, and only a transport handed
    in by the test can answer it.
    """
    import httpx
    import openrouter_catalog

    class Offline(httpx.BaseTransport):
        def handle_request(self, request):
            raise httpx.ConnectError("tests are offline", request=request)

    real_client = httpx.Client

    def client(*, transport=None, **options):
        return real_client(transport=transport or Offline(), **options)

    monkeypatch.setattr(
        openrouter_catalog, "httpx", SimpleNamespace(
            Client=client, HTTPError=httpx.HTTPError, BaseTransport=httpx.BaseTransport,
        ),
    )
    monkeypatch.setattr(openrouter_catalog, "_shared_lists", {})


@pytest.fixture(autouse=True)
def motion_off(monkeypatch):
    """Views jump and fades finish at once, whatever Windows is set to.

    Tests of the motion itself turn it on with the motion_on fixture.
    """
    monkeypatch.setattr(ui_motion, "animations_enabled", lambda: False)


@pytest.fixture
def motion_on(monkeypatch):
    monkeypatch.setattr(ui_motion, "animations_enabled", lambda: True)


@pytest.fixture
def wait_until(qapp):
    """Run the event loop, which drives animations, until condition() holds."""
    def wait(condition, timeout_ms=2000):
        deadline = time.monotonic() + timeout_ms / 1000
        while not condition():
            assert time.monotonic() < deadline, "timed out waiting"
            QTest.qWait(10)

    return wait


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication(["pytest"])


@pytest.fixture
def project_root() -> Path:
    return Path(__file__).resolve().parents[1]
