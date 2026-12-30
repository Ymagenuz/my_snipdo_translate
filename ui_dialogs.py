"""Message boxes and prompts that suit the rest of the app.

Qt's stock dialogs bring Windows' yellow triangle, blue focus line and blue
progress bar into an app with its own greys, blue and teal. These helpers
give them the main window's buttons and colours, and keep message boxes
wide enough for their titles.
"""
from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QVBoxLayout,
    QWidget,
)

# Room for a title such as "Check for updates" beside the window's icon and
# Close button, and for a short message to sit on one comfortable line.
MESSAGE_MIN_WIDTH = 360

WARNING_COLOR = QColor("#E6A23C")

PROGRESS_BAR_STYLE = """
    QProgressBar {
        background-color: #EBEEF5;
        border: none;
        border-radius: 3px;
        min-height: 6px;
        max-height: 6px;
    }
    QProgressBar::chunk {
        background-color: #2F62D6;
        border-radius: 3px;
    }
"""

# The main window's buttons: grey, with the default one tinted blue like
# Translate.
BUTTON_STYLE = """
    QPushButton {
        background-color: #F2F4F7;
        color: #5F6B7A;
        border: 1px solid #DDE3EA;
        border-radius: 6px;
        padding: 6px 16px;
        min-width: 56px;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 13px;
        font-weight: 600;
    }
    QPushButton:hover {
        background-color: #E6EAF0;
        color: #303133;
    }
    QPushButton:focus {
        border-color: #B7CCF8;
    }
    QPushButton:default {
        background-color: #EAF1FE;
        color: #2F62D6;
        border-color: #CFDDFB;
    }
    QPushButton:default:hover {
        background-color: #DFE9FD;
        border-color: #B7CCF8;
    }
    QPushButton:default:pressed {
        background-color: #D3E1FC;
        border-color: #B7CCF8;
    }
    QPushButton:disabled {
        background-color: #F2F4F7;
        color: #C0C4CC;
        border-color: #E4E7ED;
    }
"""

DIALOG_STYLE = BUTTON_STYLE + """
    QMessageBox, QInputDialog, ProgressDialog {
        background-color: #FFFFFF;
    }
    QLabel {
        color: #303133;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 13px;
    }
    QLineEdit {
        background-color: #FFFFFF;
        color: #303133;
        border: 1px solid #DCDFE6;
        border-radius: 6px;
        padding: 6px 10px;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 13px;
        selection-background-color: #D3DFFB;
        selection-color: #303133;
    }
    QLineEdit:focus {
        border-color: #2F62D6;
    }
""" + PROGRESS_BAR_STYLE


def fit_message_box(box: QMessageBox, min_width: int = MESSAGE_MIN_WIDTH) -> None:
    """Keep a message box wide enough that its title isn't cut off.

    QMessageBox fixes its size to its layout's when it shows, sized to the
    message, so a short one such as "You're up to date." left the title as
    "Check for upd…". A minimum width set on the box itself is overridden;
    a spacer in its layout counts.
    """
    layout = box.layout()
    layout.addItem(
        QSpacerItem(min_width, 0, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Minimum),
        layout.rowCount(),
        0,
        1,
        layout.columnCount(),
    )


def warning_icon(widget: QWidget, size: int = 32) -> QPixmap:
    """An amber disc with a white exclamation mark, in place of the triangle."""
    screen = widget.screen() or QGuiApplication.primaryScreen()
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(WARNING_COLOR)
    painter.drawEllipse(QRectF(2, 2, size - 4, size - 4))
    painter.setBrush(QColor("#FFFFFF"))
    middle = size / 2
    painter.drawRoundedRect(QRectF(middle - 1.6, size * 0.25, 3.2, size * 0.36), 1.6, 1.6)
    painter.drawEllipse(QPointF(middle, size * 0.73), 1.9, 1.9)
    painter.end()
    return pixmap


def style_message_box(box: QMessageBox) -> None:
    box.setStyleSheet(DIALOG_STYLE)
    box.setIconPixmap(warning_icon(box))
    fit_message_box(box)


def warning_box(parent: QWidget | None, title: str, text: str) -> QMessageBox:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(text)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    style_message_box(box)
    return box


def show_warning(parent: QWidget | None, title: str, text: str) -> None:
    """QMessageBox.warning in the app's colours."""
    box = warning_box(parent, title, text)
    box.exec()
    box.deleteLater()


def text_prompt(
    parent: QWidget | None, title: str, label: str, *, password: bool = False
) -> QInputDialog:
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText(label)
    dialog.setInputMode(QInputDialog.InputMode.TextInput)
    if password:
        dialog.setTextEchoMode(QLineEdit.EchoMode.Password)
    dialog.setStyleSheet(DIALOG_STYLE)
    dialog.setMinimumWidth(MESSAGE_MIN_WIDTH + 80)
    return dialog


def ask_text(
    parent: QWidget | None, title: str, label: str, *, password: bool = False
) -> tuple[str, bool]:
    """QInputDialog.getText in the app's colours."""
    dialog = text_prompt(parent, title, label, password=password)
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    text = dialog.textValue()
    dialog.deleteLater()
    return text, accepted


class ProgressDialog(QDialog):
    """A message over a slim accent progress bar, with room for two buttons.

    QProgressDialog places its one Cancel button by hand, so there is nowhere
    to put a second one that sends the work to the background.
    """

    WIDTH = 440
    TEXT_LINES = 3

    # The Cancel button, Esc or the window's Close button.
    canceled = pyqtSignal()
    background_requested = pyqtSignal()

    def __init__(
        self,
        title: str,
        text: str,
        *,
        cancel_text: str,
        background_text: str,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.setStyleSheet(DIALOG_STYLE)
        self.setFixedWidth(self.WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        self._label = QLabel()
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setWordWrap(True)
        self._label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        layout.addWidget(self._label)
        # The text changes between one and three lines as the work goes on;
        # the window keeps its height rather than jumping with it. Measured
        # inside the dialog, whose style sheet sets the font.
        self._label.ensurePolished()
        self._label.setMinimumHeight(
            self._label.fontMetrics().lineSpacing() * self.TEXT_LINES
        )
        self.setLabelText(text)
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 0)
        layout.addWidget(self._bar)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        self.background_button = QPushButton(background_text)
        self.background_button.setDefault(True)
        self.background_button.clicked.connect(self._request_background)
        buttons.addWidget(self.background_button)
        self.cancel_button = QPushButton(cancel_text)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

    def _request_background(self, _checked: bool = False) -> None:
        self.background_requested.emit()

    def labelText(self) -> str:
        return self._label.text()

    def setLabelText(self, text: str) -> None:
        self._label.setText(text)
        margins = self.layout().contentsMargins()
        needed = self._label.heightForWidth(
            self.WIDTH - margins.left() - margins.right()
        )
        # A longer text makes the window taller instead of being cut off.
        if needed > self._label.minimumHeight():
            self._label.setMinimumHeight(needed)

    def value(self) -> int:
        return self._bar.value()

    def set_progress(self, value: int, maximum: int) -> None:
        self._bar.setRange(0, maximum)
        self._bar.setValue(value)

    def set_busy(self) -> None:
        """Show that work goes on without saying how far it is."""
        self._bar.setRange(0, 0)

    def reject(self) -> None:
        # QDialog also ends up here when its window is closed or Esc is pressed.
        super().reject()
        self.canceled.emit()
