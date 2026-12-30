from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QLineEdit, QProgressBar, QWidget
import pytest

from app_i18n import messages
from ui_dialogs import (
    DIALOG_STYLE,
    MESSAGE_MIN_WIDTH,
    WARNING_COLOR,
    ProgressDialog,
    text_prompt,
    warning_box,
)


@pytest.fixture
def parent(qapp):
    widget = QWidget()
    yield widget
    widget.deleteLater()
    qapp.processEvents()


def test_warnings_use_the_app_icon_buttons_and_width(parent, qapp):
    box = warning_box(parent, "Couldn't save settings", "Try again.")
    box.show()
    qapp.processEvents()

    # An amber disc in place of Windows' yellow triangle.
    icon = box.iconPixmap().toImage()
    ratio = box.iconPixmap().devicePixelRatio()
    assert icon.pixelColor(round(6 * ratio), round(16 * ratio)).name() == WARNING_COLOR.name()
    assert box.styleSheet() == DIALOG_STYLE
    assert box.width() >= MESSAGE_MIN_WIDTH
    box.close()


def test_key_prompt_hides_what_is_typed_and_uses_the_app_style(parent):
    dialog = text_prompt(parent, "Enter API key", "Key:", password=True)

    assert dialog.textEchoMode() == QLineEdit.EchoMode.Password
    assert dialog.styleSheet() == DIALOG_STYLE
    assert dialog.minimumWidth() > MESSAGE_MIN_WIDTH


@pytest.fixture
def progress(parent):
    dialog = ProgressDialog(
        "Updating",
        "Downloading",
        cancel_text="Cancel",
        background_text="Download in background",
        parent=parent,
    )
    dialog.events = []
    dialog.canceled.connect(lambda: dialog.events.append("cancel"))
    dialog.background_requested.connect(lambda: dialog.events.append("background"))
    dialog.show()
    return dialog


def test_progress_window_has_a_slim_bar_and_keeps_its_height(progress, qapp):
    bar = progress.findChild(QProgressBar)
    assert (bar.minimum(), bar.maximum()) == (0, 0)
    assert progress.styleSheet() == DIALOG_STYLE
    assert not bar.isTextVisible()
    qapp.processEvents()
    height = progress.height()

    progress.set_progress(5, 10)
    progress.setLabelText("One line\nand another")
    qapp.processEvents()

    assert (progress.value(), bar.maximum()) == (5, 10)
    assert progress.height() == height
    progress.set_busy()
    assert (bar.minimum(), bar.maximum()) == (0, 0)


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_progress_window_never_cuts_its_text_off(progress, qapp, language):
    text = messages(language)["update.progress.download"].format(received=123.4, total=234.5)
    label = progress.findChild(QLabel)
    for shown in (text, text + " " + text):
        progress.setLabelText(shown)
        qapp.processEvents()
        assert progress.labelText() == shown
        assert label.height() >= label.heightForWidth(label.width())


def test_progress_window_reports_each_way_out_once(progress):
    progress.background_button.click()
    assert progress.events == ["background"]
    # Hiding is up to whoever owns the work.
    assert progress.isVisible()

    progress.cancel_button.click()
    assert progress.events == ["background", "cancel"]
    progress.show()
    progress.close()
    progress.show()
    QTest.keyClick(progress, Qt.Key.Key_Escape)
    assert progress.events == ["background", "cancel", "cancel", "cancel"]
