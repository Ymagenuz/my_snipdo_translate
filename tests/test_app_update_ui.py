import json
from types import SimpleNamespace

import pytest
from PyQt6 import sip
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QMessageBox, QWidget

import app_update_ui as ui
import ui_dialogs
from app_updates import ReleaseInfo, is_newer_version
from app_version import APP_VERSION


class FakeChecker(QObject):
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.is_checking = False
        self.calls = 0
        self.stopped = False

    def check(self):
        self.calls += 1
        self.is_checking = True
        return True

    def complete(self, result):
        self.is_checking = False
        self.completed.emit(result)

    def fail(self):
        self.is_checking = False
        self.failed.emit("Can't check for updates right now.")

    def stop(self):
        self.stopped = True
        self.is_checking = False


class FakeUpdater(QObject):
    failed = pyqtSignal(str)
    changed = pyqtSignal()
    progressed = pyqtSignal()
    ready = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.is_active = False
        self.in_background = False
        self.releases = []
        self.shown = 0
        self.stopped = False

    def start(self, value):
        self.releases.append(value)
        self.is_active = True
        self.changed.emit()

    def show_progress(self):
        self.shown += 1

    def stop(self):
        self.stopped = True
        self.is_active = False


@pytest.fixture
def notifications(qapp, tmp_path):
    window = QWidget()
    window.app_paths = SimpleNamespace(data_dir=tmp_path)
    clock = [1_000_000.0]
    checker = FakeChecker()
    controller = ui.UpdateNotifications(
        window, checker=checker, updater=FakeUpdater(), clock=lambda: clock[0]
    )
    changes = []
    controller.changed.connect(lambda: changes.append(controller.available_release))
    controller.changes = changes
    yield controller, checker, clock
    controller.stop()
    window.close()
    window.deleteLater()


_MAJOR, _MINOR, _PATCH = (int(part) for part in APP_VERSION.split("."))
# Releases newer than this build, whatever version it is.
NEWER = f"{_MAJOR}.{_MINOR + 1}.0"
NEWEST = f"{_MAJOR + 1}.0.0"


def release(version=NEWER):
    return ReleaseInfo(
        version=version,
        url=f"https://github.com/Ymagenuz/my_snipdo_translate/releases/tag/v{version}",
    )


def visible_message_boxes():
    return [
        widget for widget in QApplication.topLevelWidgets()
        if isinstance(widget, QMessageBox) and widget.isVisible()
    ]


def test_automatic_checks_are_delayed_and_throttled_across_restarts(notifications):
    controller, checker, clock = notifications
    assert checker.calls == 0
    controller.start()
    assert checker.calls == 0
    assert controller._schedule.interval() == 5000
    controller._check_automatically()
    assert checker.calls == 1
    assert controller._schedule.interval() == 6 * 60 * 60 * 1000
    checker.complete(None)
    assert controller._status_dialog is None
    assert ui.load_update_state(controller._path) == (clock[0], "")
    second_checker = FakeChecker()
    restarted = ui.UpdateNotifications(
        controller.window, checker=second_checker, clock=lambda: clock[0] + 60
    )
    restarted._check_automatically()
    assert second_checker.calls == 0
    assert restarted._schedule.isActive()
    restarted.stop()
    clock[0] += ui.CHECK_INTERVAL_SECONDS
    controller._check_automatically()
    assert checker.calls == 2


def test_found_release_is_kept_without_any_pop_up(notifications):
    controller, checker, _clock = notifications
    controller._check_automatically()
    assert controller.is_checking
    checker.complete(release())

    assert controller.available_release == release()
    assert controller.changes[-1] == release()
    assert controller.last_result == ""
    assert controller.updater.releases == []
    assert controller._status_dialog is None
    assert visible_message_boxes() == []


def test_manual_check_reports_on_the_about_page_instead_of_a_dialog(notifications):
    controller, checker, _clock = notifications
    controller._check_automatically()
    controller.check_manually()
    controller.check_manually()
    assert checker.calls == 1
    checker.complete(None)

    assert controller.available_release is None
    assert controller.last_result == "current"
    assert controller._status_dialog is None
    assert visible_message_boxes() == []


def test_automatic_failure_is_quiet_but_manual_failure_is_reported(notifications):
    controller, checker, _clock = notifications
    controller._check_automatically()
    checker.fail()
    assert controller.last_result == ""
    controller.check_manually()
    checker.fail()
    assert controller.last_result == "failed"
    assert controller._status_dialog is None


def test_failed_check_keeps_a_release_found_earlier(notifications):
    controller, checker, clock = notifications
    controller._check_automatically()
    checker.complete(release())
    clock[0] += ui.CHECK_INTERVAL_SECONDS
    controller.check_manually()
    checker.fail()

    assert controller.available_release == release()


def test_newer_check_result_replaces_the_shown_release(notifications):
    controller, checker, clock = notifications
    controller._check_automatically()
    checker.complete(release())
    clock[0] += ui.CHECK_INTERVAL_SECONDS
    controller._check_automatically()
    checker.complete(release(NEWEST))
    assert controller.available_release == release(NEWEST)
    controller.check_manually()
    checker.complete(None)
    assert controller.available_release is None


def test_release_found_before_a_restart_is_looked_up_again_at_once(notifications):
    controller, checker, clock = notifications
    controller._check_automatically()
    checker.complete(release())
    assert ui.load_update_state(controller._path) == (clock[0], NEWER)

    second_checker = FakeChecker()
    restarted = ui.UpdateNotifications(
        controller.window, checker=second_checker, clock=lambda: clock[0] + 60
    )
    restarted._check_automatically()
    assert second_checker.calls == 1
    second_checker.complete(None)
    restarted.stop()
    assert ui.load_update_state(controller._path)[1] == ""


def test_found_version_no_newer_than_this_one_keeps_the_throttle(tmp_path, qapp):
    window = QWidget()
    window.app_paths = SimpleNamespace(data_dir=tmp_path)
    (tmp_path / ui.STATE_FILE_NAME).write_text(
        json.dumps({"last_check": 1_000_000.0, "available_version": APP_VERSION}),
        encoding="utf-8",
    )
    checker = FakeChecker()
    controller = ui.UpdateNotifications(
        window, checker=checker, updater=FakeUpdater(), clock=lambda: 1_000_060.0
    )
    controller._check_automatically()
    assert checker.calls == 0
    controller.stop()
    window.deleteLater()


def test_install_starts_only_when_asked(notifications):
    controller, checker, _clock = notifications
    controller._check_automatically()
    checker.complete(release())
    assert controller.updater.releases == []

    controller.install(release())

    assert controller.updater.releases == [release()]
    assert controller.is_installing


def test_manual_check_during_download_reuses_progress_without_another_check(notifications):
    controller, checker, _clock = notifications
    controller.updater.is_active = True
    controller.check_manually()
    assert controller.updater.shown == 1
    assert checker.calls == 0
    controller.stop()
    assert controller.updater.stopped


def test_check_leaves_a_background_download_without_its_window(notifications):
    controller, checker, _clock = notifications
    controller.updater.is_active = controller.updater.in_background = True
    controller.check_manually()
    assert controller.updater.shown == 0
    assert checker.calls == 0


def test_automatic_checks_go_on_after_an_update_waited_for_days(notifications):
    controller, checker, _clock = notifications
    controller.updater.is_active = controller.updater.in_background = True
    controller._check_automatically()
    assert checker.calls == 0
    assert controller._schedule.isActive()
    assert controller._schedule.interval() == 6 * 60 * 60 * 1000

    controller.updater.is_active = controller.updater.in_background = False
    controller._check_automatically()
    assert checker.calls == 1


def test_updater_news_is_passed_on(notifications):
    controller, _checker, _clock = notifications
    events = []
    controller.progressed.connect(lambda: events.append("progressed"))
    controller.ready.connect(lambda: events.append("ready"))
    controller.updater.changed.emit()
    controller.updater.progressed.emit()
    controller.updater.ready.emit()
    assert controller.changes == [None]
    assert events == ["progressed", "ready"]


def test_startup_deletes_downloads_left_behind(notifications):
    controller, _checker, _clock = notifications
    leftover = controller.window.app_paths.data_dir / "updates" / "download-old"
    leftover.mkdir(parents=True)
    controller.start()
    assert not leftover.exists()


def test_install_error_belongs_to_the_dialog_that_would_block_it(notifications, monkeypatch):
    controller, _checker, _clock = notifications
    settings = QWidget(controller.window)
    monkeypatch.setattr(
        ui, "QApplication", SimpleNamespace(activeModalWidget=lambda: settings)
    )
    controller.updater.failed.emit("Download failed.")
    assert controller._status_dialog.parent() is settings

    # Its box is deleted with it, which must not break the next message.
    sip.delete(settings)
    monkeypatch.setattr(ui, "QApplication", SimpleNamespace(activeModalWidget=lambda: None))
    controller.updater.failed.emit("Download failed again.")
    assert controller._status_dialog.parent() is controller.window


def test_install_error_is_shown_and_can_be_retried(notifications):
    controller, checker, _clock = notifications
    controller.updater.failed.emit("Install failed; the current version was kept.")
    assert "current version was kept" in controller._status_dialog.text()
    controller.check_manually()
    checker.complete(release())
    assert controller.available_release == release()


def test_update_status_is_wide_enough_for_its_title(notifications, qapp):
    controller, _checker, _clock = notifications
    # A short message once sized the box so narrow its title was cut off.
    controller._show_status("You're up to date.")
    qapp.processEvents()

    assert controller._status_dialog.width() >= ui_dialogs.MESSAGE_MIN_WIDTH


def test_shutdown_ignores_late_results(notifications):
    controller, checker, _clock = notifications
    controller._check_automatically()
    controller.stop()
    assert checker.stopped
    checker.complete(release(NEWEST))
    checker.fail()
    assert controller.available_release is None
    assert controller._status_dialog is None
    assert not controller._schedule.isActive()
    controller.install(release())
    assert controller.updater.releases == []


@pytest.mark.parametrize("raw", [
    b"not json", b"[]", b'{"last_check": true}', b'{"last_check": NaN}',
    b'{"last_check": 1' + b'0' * 400 + b'}', b'{"available_version": 12}', b"x" * 4097,
])
def test_invalid_state_falls_back_without_disabling_checks(tmp_path, raw):
    path = tmp_path / "update_state.json"
    path.write_bytes(raw)
    assert ui.load_update_state(path) == (0.0, "")


def test_state_from_older_versions_keeps_its_last_check(tmp_path):
    path = tmp_path / "update_state.json"
    path.write_text(
        json.dumps({"last_check": 5.0, "skipped_version": "12.1.0"}), encoding="utf-8"
    )
    assert ui.load_update_state(path) == (5.0, "")


def test_release_page_reports_whether_a_browser_opened(notifications, monkeypatch):
    controller, _checker, _clock = notifications
    opened = []
    monkeypatch.setattr(
        ui,
        "QDesktopServices",
        SimpleNamespace(openUrl=lambda url: opened.append(url.toString()) or True),
    )
    assert controller.open_release_page(release())
    assert opened == [release().url]
    assert controller.updater.releases == []

    monkeypatch.setattr(ui, "QDesktopServices", SimpleNamespace(openUrl=lambda _url: False))
    assert not controller.open_release_page(release())


@pytest.mark.parametrize(("version", "newer"), [
    ("99.0.0", True), ("v99.0.0", True), (APP_VERSION, False),
    ("0.0.1", False), ("", False), ("12.x", False), (None, False),
])
def test_is_newer_version(version, newer):
    assert is_newer_version(version) is newer
