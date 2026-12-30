"""Download progress and the handoff to the detached Windows update helper.

A download starts with a progress window. While that window is open, the app
restarts by itself once the update is ready. Sent to the background, the
download carries on without a window and then waits until restart() is called,
so the app never restarts in the middle of someone's work.
"""
from __future__ import annotations

from pathlib import Path
import shutil
import tempfile

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication

from app_i18n import tr
from app_update_download import UpdateDownloader
from app_update_install import (
    UpdateInstallError,
    install_unavailable_reason,
    prepare_install,
)
from app_updates import ReleaseInfo
from ui_dialogs import ProgressDialog

DOWNLOAD_PREFIX = "download-"


def discard_old_downloads(data_dir: Path) -> None:
    """Delete downloads left behind when the app was killed, not quit.

    A finished download can wait for days, so Windows may well shut down
    before it is installed. Call only from the primary instance, before it
    downloads anything.
    """
    try:
        leftovers = [
            path for path in (data_dir / "updates").iterdir()
            if path.name.startswith(DOWNLOAD_PREFIX)
        ]
    except OSError:
        return
    for path in leftovers:
        shutil.rmtree(path, ignore_errors=True)


class _PrepareInstall(QThread):
    """Keep executable copies and hashing off the GUI thread."""

    def __init__(self, path, digest, version, parent=None):
        super().__init__(parent)
        self.path, self.digest, self.version = path, digest, version
        self.job = None
        self.error = ""

    def run(self):
        try:
            self.job = prepare_install(self.path, self.digest, self.version)
            if self.isInterruptionRequested():
                self.job.cancel()
                return
        except Exception:
            self.error = tr("update.error.prepare")
            if self.job is not None:
                self.job.cancel()


class UpdateFlow(QObject):
    failed = pyqtSignal(str)
    # The download started, ended, moved to or from the background, or is ready.
    changed = pyqtSignal()
    # The downloaded share reached another whole percent.
    progressed = pyqtSignal()
    # A background download is verified and waits for restart().
    ready = pyqtSignal()

    def __init__(self, window, *, downloader=None):
        super().__init__(window)
        self.window = window
        self.downloader = downloader if downloader is not None else UpdateDownloader(self)
        self.downloader.progress.connect(self._progress)
        self.downloader.completed.connect(self._downloaded)
        self.downloader.failed.connect(self._fail)
        self._poll = QTimer(self)
        self._poll.setInterval(200)
        self._poll.timeout.connect(self._try_restart)
        self._dialog = None
        self._temporary = None
        self._worker = None
        self._job = None
        self._release = None
        self._received = 0
        self._total = 0
        # The verified file and its digest, once downloaded.
        self._verified = None
        self._active = False
        self._background = False
        # Downloaded in the background and waiting for restart().
        self._waiting = False
        # Whether the update waited before, so cancelling returns to waiting.
        self._waited = False
        self._cancelled = False
        self._stopped = False
        self._handed_off = False
        self._helper_started = False

    @property
    def is_active(self) -> bool:
        return self._active

    @property
    def is_downloading(self) -> bool:
        return self._active and self._verified is None and not self._cancelled

    @property
    def is_ready(self) -> bool:
        """Whether a background download only waits for restart()."""
        return self._active and self._waiting

    @property
    def in_background(self) -> bool:
        """Whether an update downloads or waits without a window of its own."""
        return self._active and (self._background or self._waiting)

    @property
    def release(self) -> ReleaseInfo | None:
        return self._release

    @property
    def received(self) -> int:
        return self._received

    @property
    def total(self) -> int:
        return self._total

    @property
    def percent(self) -> int:
        return self._received * 100 // self._total if self._total > 0 else 0

    def show_progress(self):
        if self._dialog is None:
            return
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
        if self._background:
            self._background = False
            self.changed.emit()

    def continue_in_background(self):
        """Hide the progress window; the update then waits for restart()."""
        if not self.is_downloading or self._background:
            return
        self._background = True
        self._dialog.hide()
        self.changed.emit()

    def restart(self):
        """Install the update that was downloaded in the background."""
        if self._stopped or not self.is_ready:
            return
        self._waiting = False
        self._open_dialog()
        self._prepare()
        self.changed.emit()

    def _open_dialog(self):
        dialog = ProgressDialog(
            tr("update.progress.title", version=self._release.version),
            tr("update.progress.checksums"),
            cancel_text=tr("update.progress.cancel"),
            background_text=tr("update.progress.background"),
            parent=self.window,
        )
        dialog.canceled.connect(self.cancel)
        dialog.background_requested.connect(self.continue_in_background)
        self._dialog = dialog
        dialog.show()

    def _close_dialog(self):
        if self._dialog is not None:
            dialog, self._dialog = self._dialog, None
            dialog.blockSignals(True)
            dialog.close()
            dialog.deleteLater()

    def start(self, release):
        if self._stopped:
            return
        if self._active:
            self.show_progress()
            return
        reason = install_unavailable_reason()
        if reason:
            self.failed.emit(reason)
            return
        self._active = True
        self._cancelled = False
        self._release = release
        self._received = 0
        self._total = release.size
        self._open_dialog()
        self.changed.emit()
        try:
            directory = self.window.app_paths.data_dir / "updates"
            directory.mkdir(parents=True, exist_ok=True)
            self._temporary = tempfile.TemporaryDirectory(
                prefix=DOWNLOAD_PREFIX, dir=directory
            )
            destination = Path(self._temporary.name) / "SnipDoTranslate.exe"
            if not self.downloader.start(release, destination) and self._active:
                self._fail(tr("update.error.start_download"))
        except OSError:
            self._fail(tr("update.error.save_download"))

    def _progress(self, received, total):
        if not self._active or self._cancelled or self._dialog is None:
            return
        previous = self.percent
        self._received, self._total = received, total
        self._dialog.set_progress(received, max(total, 1))
        self._dialog.setLabelText(
            tr(
                "update.progress.download",
                received=received / 1048576,
                total=total / 1048576,
            )
        )
        if self.percent != previous:
            self.progressed.emit()

    def _downloaded(self, path, digest):
        if not self._active or self._cancelled or self._stopped:
            return
        self._verified = (path, digest)
        if self._background:
            self._wait_for_restart()
            self.ready.emit()
        else:
            self._prepare()
            self.changed.emit()

    def _wait_for_restart(self):
        """Keep only the verified file; preparing goes stale within an hour."""
        self._poll.stop()
        if self._job is not None:
            self._job.cancel()
            self._job = None
        self._helper_started = False
        self._cancelled = False
        self._background = False
        self._waiting = self._waited = True
        self._close_dialog()
        self.changed.emit()

    def _prepare(self):
        self._dialog.set_busy()
        self._dialog.background_button.hide()
        self._dialog.setLabelText(tr("update.progress.verified"))
        worker = _PrepareInstall(*self._verified, self._release.version, self)
        self._worker = worker
        worker.finished.connect(self._prepared)
        worker.start()

    def _prepared(self):
        worker, self._worker = self._worker, None
        if worker is None:
            return
        self._job = worker.job
        error = worker.error
        worker.deleteLater()
        if self._cancelled or self._stopped:
            self._discard()
        elif error:
            self._fail(error)
        else:
            self._dialog.setLabelText(tr("update.progress.restarting"))
            self._poll.start()

    def _busy(self):
        if getattr(self.window, "selection_capture_busy", False):
            return True
        if QApplication.activeModalWidget() is not None:
            return True
        workers = [getattr(self.window, name, None) for name in
                   ("trans_thread", "ocr_thread", "align_thread")]
        workers.extend(getattr(self.window, "translation_threads", ()))
        return any(worker is not None and worker.isRunning() for worker in workers)

    def _try_restart(self):
        if not self._active or self._cancelled or self._stopped or self._job is None:
            return
        try:
            if self._busy():
                self._dialog.setLabelText(tr("update.progress.waiting"))
                return
            if not self._helper_started:
                self._job.start()
                self._helper_started = True
                return
            if not self._job.is_ready():
                return
            self._job.commit()
            self._handed_off = True
            self._poll.stop()
            self._dialog.cancel_button.hide()
            self._dialog.setLabelText(tr("update.progress.installing"))
            self.window.quit_app()
        except (UpdateInstallError, OSError, ValueError, RuntimeError):
            self._handed_off = False
            self._fail(tr("update.error.launch"))

    def cancel(self):
        """Stop the download, or only the restart if the update waited for one."""
        if self._handed_off or self.is_ready:
            return
        self._cancelled = True
        self.downloader.stop()
        self._poll.stop()
        if self._worker is not None:
            self._worker.requestInterruption()
            # Preparation owns the files until its thread finishes. The UI may
            # hide immediately, but cancellation must not delete files in use.
            if self._dialog is not None:
                self._dialog.hide()
        else:
            self._discard()

    def _discard(self):
        if self._waited and not self._stopped:
            self._wait_for_restart()
        else:
            self._reset()

    def stop(self):
        self._stopped = True
        if not self._handed_off:
            self.cancel()
        if self._worker is not None:
            self._worker.requestInterruption()
            self._worker.wait()
            self._prepared()
        self._reset()

    def _fail(self, message):
        if not self._active or self._stopped or self._cancelled:
            return
        self.downloader.stop()
        self._reset()
        self.failed.emit(message)

    def _reset(self):
        self._poll.stop()
        if self._job is not None and not self._handed_off:
            self._job.cancel()
        self._job = None
        if self._temporary is not None:
            try:
                self._temporary.cleanup()
            except OSError:
                pass
            self._temporary = None
        self._close_dialog()
        was_active = self._active
        self._release = None
        self._received = self._total = 0
        self._verified = None
        self._active = False
        self._background = self._waiting = self._waited = False
        self._helper_started = False
        if was_active and not self._stopped:
            self.changed.emit()
