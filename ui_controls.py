"""Slim scroll bars, dropdowns and check boxes, drawn to match the app.

Qt's Windows 11 style draws scroll bars with arrow buttons and combo boxes
with a boxed arrow button, which look dated beside the app's flat, rounded
controls, and under a style sheet draws a ticked check box as a bare tick.
These widgets paint those parts themselves, and ease between states with
ui_motion's Tween, so they follow the screen's refresh like the glides do.
"""
from __future__ import annotations

import ctypes
import html
import math
import time
from contextlib import contextmanager
from ctypes import wintypes
from functools import lru_cache

from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QScreen,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QCheckBox,
    QComboBox,
    QGraphicsDropShadowEffect,
    QGraphicsPathItem,
    QGraphicsScene,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollBar,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QStyleOptionSlider,
    QStylePainter,
    QTextEdit,
    QToolTip,
    QWidget,
)

import ui_motion
from ui_motion import Tween

# The blue of the app's icon, deepened for text: focus, chosen rows, actions.
ACCENT = QColor("#2F62D6")

_DWMWA_WINDOW_CORNER_PREFERENCE = 33
_DWMWCP_ROUND = 2

# Only sizes the parts Qt uses to hit-test clicks and drags; paintEvent draws.
SCROLL_BAR_STYLE = """
    QScrollBar:vertical {
        background: transparent;
        border: none;
        padding: 0;
        margin: 6px 0;
        width: 12px;
    }
    QScrollBar::handle:vertical {
        background: transparent;
        border: none;
        min-height: 32px;
    }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
        height: 0;
        border: none;
        background: none;
    }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
        background: none;
    }
"""

# The widget Qt keeps a scroll area's bar in. Bare rules such as a text box's
# "border-left: 2px solid ..." reach it too and paint it as a strip of its
# own; clear them so the bar floats over the text box's background instead.
SCROLL_BAR_GUTTER_STYLE = """
    #qt_scrollarea_vcontainer {
        background: transparent;
        border: none;
        padding: 0;
        margin: 0;
    }
"""

# Add to a window's style sheet. A tooltip takes its style from the widget it
# belongs to and is a label itself, so rules in the style sheet of a widget
# with a tooltip should name the widget rather than match every QLabel.
TOOLTIP_STYLE = """
    QToolTip {
        background-color: #303133;
        color: #FFFFFF;
        border: none;
        padding: 6px 8px;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 12px;
        font-weight: 400;
        letter-spacing: 0;
    }
"""

TOOLTIP_WIDTH = 320

# The tray menu and the right-click menus on text.
MENU_STYLE = """
    QMenu {
        background-color: #FFFFFF;
        color: #303133;
        border: 1px solid #DCDFE6;
        border-radius: 8px;
        padding: 4px;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 12px;
    }
    QMenu::item {
        background-color: transparent;
        color: #303133;
        padding: 6px 22px 6px 10px;
        border-radius: 6px;
    }
    QMenu::item:selected {
        background-color: #EAF1FE;
        color: #303133;
    }
    QMenu::item:disabled {
        background-color: transparent;
        color: #A8ABB2;
    }
    QMenu::separator {
        height: 1px;
        background-color: #E4E7ED;
        margin: 4px 6px;
    }
"""

# Hands the arrow area to DropdownComboBox, which draws its own chevron.
DROPDOWN_STYLE = """
    QComboBox::drop-down {
        subcontrol-origin: padding;
        subcontrol-position: center right;
        width: 22px;
        border: none;
        background: transparent;
    }
    QComboBox::down-arrow {
        image: none;
        width: 0;
        height: 0;
    }
"""

# Lists that drop down: rounded rows, the chosen one tinted blue.
POPUP_LIST_STYLE = """
    QAbstractItemView {
        background-color: #FFFFFF;
        color: #303133;
        border: none;
        outline: 0;
        padding: 4px;
    }
    QAbstractItemView::item {
        min-height: 28px;
        padding: 0 10px;
        border: none;
        border-radius: 6px;
    }
    QAbstractItemView::item:hover {
        background-color: #F5F7FA;
        color: #303133;
    }
    QAbstractItemView::item:selected {
        background-color: #EAF1FE;
        color: #2F62D6;
    }
"""


def _mix(start: QColor, end: QColor, amount: float) -> QColor:
    amount = min(1.0, max(0.0, amount))
    return QColor.fromRgbF(
        start.redF() + (end.redF() - start.redF()) * amount,
        start.greenF() + (end.greenF() - start.greenF()) * amount,
        start.blueF() + (end.blueF() - start.blueF()) * amount,
        start.alphaF() + (end.alphaF() - start.alphaF()) * amount,
    )


class _Sweeping:
    """Gives a widget a light that runs to and fro while work is under way.

    It fades in when the work starts, and moves on while it fades out. With
    Windows' animation effects off it holds still over the whole length
    instead. Lights started together move in step.
    """

    BUSY_COLOR = QColor("#3DB8AB")
    # From one end to the other.
    SWEEP_MS = 1800
    FADE_IN_MS = 200
    # Slower, so the eye catches that the work is complete.
    FADE_OUT_MS = 400

    def _set_up_sweep(self) -> None:
        self._busy = False
        self._sweeping = False
        self._started_at = 0.0
        # How far along the light is, from 0 at the start to 1 at the end.
        self._place = 0.0
        self._strength = Tween(self, self._on_strength)

    def is_busy(self) -> bool:
        return self._busy

    def is_sweeping(self) -> bool:
        return self._sweeping

    def set_busy(self, busy: bool) -> None:
        if busy == self._busy:
            return
        self._busy = busy
        self._strength.to(
            1.0 if busy else 0.0, self.FADE_IN_MS if busy else self.FADE_OUT_MS
        )
        self._sweep_if_shown()

    def _light_span(self, whole: float, share: float) -> tuple[float, float]:
        """Where the light starts along a length, and how much of it it takes."""
        if not self._sweeping:
            return 0.0, whole
        length = whole * share
        return (whole - length) * self._place, length

    def showEvent(self, event):
        super().showEvent(event)
        self._sweep_if_shown()

    def hideEvent(self, event):
        super().hideEvent(event)
        # A minimised window's widgets still count as visible.
        self._stop_sweeping()

    def _on_strength(self, value: float) -> None:
        if not value and not self._busy:
            # It kept moving while it faded out.
            self._stop_sweeping()
        self.update()

    def _sweep_if_shown(self) -> None:
        if (
            (self._busy or self._strength.value)
            and not self._sweeping
            and self.isVisible()
            and ui_motion.animations_enabled()
        ):
            self._sweeping = True
            self._place = 0.0
            self._started_at = time.perf_counter()
            ui_motion.frame_clock().subscribe(self._on_frame, self)

    def _stop_sweeping(self) -> None:
        if self._sweeping:
            self._sweeping = False
            ui_motion.frame_clock().unsubscribe(self._on_frame)

    def _on_frame(self, now: float) -> None:
        sweeps = max(0.0, now - self._started_at) * 1000 / self.SWEEP_MS
        # Slows into each end and turns back.
        self._place = (1 - math.cos(math.pi * sweeps)) / 2
        self.update()


class ModernScrollBar(_Sweeping, QScrollBar):
    """A slim vertical scroll bar that widens smoothly under the pointer.

    At rest the handle is a thin rounded line. While the pointer is over the
    bar, or the handle is dragged, it eases wider and darker over a faint
    track, then settles back a moment after the pointer leaves, as Windows 11
    scroll bars do. The bar itself keeps one width, so text never re-wraps.
    While its view is still being filled, set_busy() runs a light down the
    handle and back up.
    """

    REST_THICKNESS = 4.0
    HOVER_THICKNESS = 8.0
    EXPAND_MS = 150
    COLLAPSE_MS = 240
    COLLAPSE_DELAY_MS = 500
    # Gap between the handle and the bar's outer edge.
    EDGE = 2.0

    REST_COLOR = QColor("#C9CDD4")
    HOVER_COLOR = QColor("#A8ABB2")
    PRESSED_COLOR = QColor("#909399")
    TRACK_COLOR = QColor("#F0F2F5")
    # The light's length, as a share of the handle's.
    LIGHT_LENGTH = 0.4

    def __init__(self, parent: QWidget | None = None):
        super().__init__(Qt.Orientation.Vertical, parent)
        self.setStyleSheet(SCROLL_BAR_STYLE)
        self._set_up_sweep()
        self._expansion = Tween(self, lambda _value: self.update())
        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.setInterval(self.COLLAPSE_DELAY_MS)
        self._collapse_timer.timeout.connect(self._collapse)
        self.sliderReleased.connect(self._collapse_later)

    def expansion(self) -> float:
        """0 at rest, 1 when fully widened."""
        return self._expansion.value

    def thickness(self) -> float:
        return self.REST_THICKNESS + (
            self.HOVER_THICKNESS - self.REST_THICKNESS
        ) * self._expansion.value

    def enterEvent(self, event):
        self._collapse_timer.stop()
        self._expansion.to(1.0, self.EXPAND_MS)
        super().enterEvent(event)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._collapse_later()

    def _collapse_later(self) -> None:
        if not self.underMouse() and not self.isSliderDown():
            self._collapse_timer.start()

    def _collapse(self) -> None:
        if not self.underMouse() and not self.isSliderDown():
            self._expansion.to(0.0, self.COLLAPSE_MS)

    def paintEvent(self, event):
        if self.minimum() == self.maximum():
            return  # Kept in place for its width, with nothing to scroll.
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        style = self.style()
        control = QStyle.ComplexControl.CC_ScrollBar
        groove = style.subControlRect(control, option, QStyle.SubControl.SC_ScrollBarGroove, self)
        handle = style.subControlRect(control, option, QStyle.SubControl.SC_ScrollBarSlider, self)

        expansion = self._expansion.value
        thickness = self.thickness()
        left = self.width() - self.EDGE - thickness
        radius = thickness / 2
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        if expansion > 0:
            track = QColor(self.TRACK_COLOR)
            track.setAlphaF(expansion)
            painter.setBrush(track)
            painter.drawRoundedRect(
                QRectF(left, groove.top(), thickness, groove.height()), radius, radius
            )
        if self.isSliderDown():
            color = self.PRESSED_COLOR
        else:
            color = _mix(self.REST_COLOR, self.HOVER_COLOR, expansion)
        painter.setBrush(color)
        painter.drawRoundedRect(
            QRectF(left, handle.top(), thickness, handle.height()), radius, radius
        )
        if self._strength.value:
            start, length = self._light_span(handle.height(), self.LIGHT_LENGTH)
            painter.setOpacity(self._strength.value)
            painter.setBrush(self.BUSY_COLOR)
            painter.drawRoundedRect(
                QRectF(left, handle.top() + start, thickness, length), radius, radius
            )
        painter.end()


# Scroll bars whose Python half must outlive the wrappers that installed them.
_installed_bars: dict[int, ModernScrollBar] = {}


def use_modern_scroll_bar(area: QAbstractScrollArea) -> ModernScrollBar:
    """Give a scroll area a ModernScrollBar that lives as long as the area."""
    bar = ModernScrollBar()
    area.setVerticalScrollBar(bar)
    bar.parentWidget().setStyleSheet(SCROLL_BAR_GUTTER_STYLE)
    # setVerticalScrollBar() only ties the bar's Python half to the area's
    # Python wrapper. A temporary one, such as the list combo.view() returns,
    # takes it along when collected, and Qt's widget then paints like a plain
    # scroll bar again. Hold it here until Qt destroys the bar.
    key = id(bar)
    _installed_bars[key] = bar
    bar.destroyed.connect(lambda _object=None, key=key: _installed_bars.pop(key, None))
    return bar


@contextmanager
def keep_scroll_position(area: QAbstractScrollArea):
    """Let the block refill an area without moving the reader or the scroll bar.

    Emptied and filled again, the area would hide its bar and show it anew,
    which ends a drag of the handle and resizes the area twice.
    """
    bar = area.verticalScrollBar()
    position = bar.value()
    policy = area.verticalScrollBarPolicy()
    if bar.isVisibleTo(area):
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    try:
        yield
    finally:
        area.setVerticalScrollBarPolicy(policy)
        bar.setValue(position)


@lru_cache(maxsize=1)
def _dwm_set_window_attribute():
    """DwmSetWindowAttribute, or None off Windows."""
    try:
        call = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
    except (AttributeError, OSError):
        return None
    call.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    call.restype = ctypes.c_long  # HRESULT
    return call


def use_native_popup_frame(window: QWidget) -> None:
    """Let Windows draw a list window's rounded border and shadow.

    Qt 6.11 does this by itself. Qt 6.10's Windows 11 style instead makes a
    combo box's list window see-through and frameless to paint its own
    border, which the list's white rows cover, and leaves completer lists
    square. Call it before the window shows.
    """
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
    # Before the native window exists, a flag change re-polishes a window
    # under a style sheet, and the style puts the flags straight back.
    window.winId()
    for hint in (Qt.WindowType.FramelessWindowHint, Qt.WindowType.NoDropShadowWindowHint):
        if window.windowFlags() & hint:
            window.setWindowFlag(hint, False)
    set_attribute = _dwm_set_window_attribute()
    if set_attribute is None or QGuiApplication.platformName() != "windows":
        return
    preference = ctypes.c_int(_DWMWCP_ROUND)
    # Windows 10 refuses the attribute and keeps square corners, as it should.
    set_attribute(
        int(window.winId()),
        _DWMWA_WINDOW_CORNER_PREFERENCE,
        ctypes.byref(preference),
        ctypes.sizeof(preference),
    )


def render_soft_shadow(
    size: QSize,
    dpr: float,
    *,
    radius: float,
    blur: float,
    offset: tuple[float, float],
    color: QColor,
) -> tuple[QPixmap, QPoint]:
    """Render a rounded card's soft shadow once, for a widget to paint.

    A graphics effect on the card itself would redraw and blur everything
    in it on every repaint. Returns the image and its offset from the
    card's corner; the image holds the card's white face too.
    """
    card = QRectF(0, 0, size.width(), size.height())
    outline = QPainterPath()
    outline.addRoundedRect(card, radius, radius)
    face = QGraphicsPathItem(outline)
    face.setBrush(QColor("#FFFFFF"))
    face.setPen(QPen(Qt.PenStyle.NoPen))
    shadow = QGraphicsDropShadowEffect()
    shadow.setBlurRadius(blur)
    shadow.setOffset(*offset)
    shadow.setColor(color)
    face.setGraphicsEffect(shadow)
    scene = QGraphicsScene()
    scene.addItem(face)

    bounds = shadow.boundingRectFor(card).toAlignedRect()
    image = QImage(
        math.ceil(bounds.width() * dpr),
        math.ceil(bounds.height() * dpr),
        QImage.Format.Format_ARGB32_Premultiplied,
    )
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    scene.render(
        painter, QRectF(0, 0, bounds.width(), bounds.height()), QRectF(bounds)
    )
    painter.end()
    return QPixmap.fromImage(image), bounds.topLeft()


def style_popup_list(view: QAbstractItemView) -> None:
    """Give a list that drops down rounded rows and a slim scroll bar."""
    # Style-sheet rows need the styled delegate; combo boxes and completers
    # otherwise draw rows themselves.
    view.setItemDelegate(QStyledItemDelegate(view))
    view.setStyleSheet(POPUP_LIST_STYLE)
    use_modern_scroll_bar(view)
    if view.isWindow():
        # A completer's list is a window of its own. A combo box's list sits
        # in a window the style may change later, so DropdownComboBox sets
        # it up each time it opens.
        use_native_popup_frame(view)


class DropdownComboBox(QComboBox):
    """A combo box with a drawn chevron that turns over while its list is open.

    Add DROPDOWN_STYLE to any style sheet set on it, so the style's boxed
    arrow button stays out of the way.
    """

    CHEVRON_INSET = 12.0
    TURN_MS = 180
    REST_COLOR = QColor("#909399")
    HOVER_COLOR = QColor("#606266")
    DISABLED_COLOR = QColor("#C0C4CC")

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setStyleSheet(DROPDOWN_STYLE)
        self._turn = Tween(self, lambda _value: self.update())
        style_popup_list(self.view())
        self.view().window().installEventFilter(self)

    def is_open(self) -> bool:
        return self._turn.target == 1.0


    def showPopup(self):
        # Qt 6.10's style marks the list window see-through whenever it
        # polishes the combo box, so undo that right before each opening.
        use_native_popup_frame(self.view().window())
        super().showPopup()

    def eventFilter(self, watched, event):
        if watched is self.view().window():
            if event.type() == QEvent.Type.Show:
                self._turn.to(1.0, self.TURN_MS)
            elif event.type() == QEvent.Type.Hide:
                self._turn.to(0.0, self.TURN_MS)
        return super().eventFilter(watched, event)

    def paintEvent(self, event):
        super().paintEvent(event)
        turn = self._turn.value
        if not self.isEnabled():
            color = self.DISABLED_COLOR
        else:
            resting = self.HOVER_COLOR if self.underMouse() else self.REST_COLOR
            color = _mix(resting, ACCENT, turn)
        pen = QPen(color, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        chevron = QPainterPath(QPointF(-4.0, -2.0))
        chevron.lineTo(0.0, 2.0)
        chevron.lineTo(4.0, -2.0)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(pen)
        painter.translate(self.width() - self.CHEVRON_INSET, self.height() / 2)
        painter.rotate(180.0 * turn)
        painter.drawPath(chevron)
        painter.end()


class WrappedLabel(QLabel):
    """A label that wraps and is exactly as tall as its lines.

    Layouts guess the height of an ordinary wrapping label: in a form one
    line stands in a gap two or three lines tall, and inside a box in a form
    the guess can fall short, so what follows overlaps. This one fixes its
    own height whenever its width, text or font changes.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        self._laid_out = False
        self.setWordWrap(True)
        self._fit()

    def hasHeightForWidth(self):
        return False

    def _fit(self) -> None:
        margins = self.contentsMargins()
        height = self.fontMetrics().height() + margins.top() + margins.bottom()
        if self._laid_out:
            # Qt never answers with less than the minimum set last time.
            self.setMinimumHeight(0)
            height = max(height, self.heightForWidth(self.width()))
        self.setFixedHeight(height)

    def setText(self, text):
        super().setText(text)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width() or not self._laid_out:
            self._laid_out = True
            self._fit()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()


class NoWheelComboBox(DropdownComboBox):
    """A drop-down that leaves the wheel to the page it is on."""

    def wheelEvent(self, event):
        event.ignore()


class ModernCheckBox(QCheckBox):
    """A check box with a rounded box that fills with teal when ticked.

    Teal marks what's on, as on the main window's Back-translate button.

    Under a style sheet, Qt's Windows 11 style draws a ticked box as a bare
    tick and an unticked one as an empty square, so on and off looked like
    two different controls. This draws the box itself and leaves the label
    to the style.
    """

    SIZE = 16.0
    RADIUS = 4.0
    TICKED_COLOR = QColor("#0E9A8B")
    BORDER_COLOR = QColor("#C0C4CC")
    HOVER_COLOR = QColor("#0B8679")
    DISABLED_COLOR = QColor("#E4E7ED")
    DISABLED_FILL = QColor("#F5F7FA")
    DISABLED_TICKED = QColor("#A6DED7")

    def __init__(self, text: str = "", parent: QWidget | None = None):
        super().__init__(text, parent)
        # Sizes the box Qt lays out and hit-tests; paintEvent draws it.
        self.setStyleSheet(
            f"QCheckBox::indicator {{ width: {self.SIZE:g}px; height: {self.SIZE:g}px; }}"
        )

    def indicator_rect(self) -> QRectF:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        area = self.style().subElementRect(
            QStyle.SubElement.SE_CheckBoxIndicator, option, self
        )
        return QRectF(
            area.left() + (area.width() - self.SIZE) / 2,
            area.top() + (area.height() - self.SIZE) / 2,
            self.SIZE,
            self.SIZE,
        )

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        option = QStyleOptionButton()
        self.initStyleOption(option)
        label = QStyleOptionButton(option)
        label.rect = self.style().subElementRect(
            QStyle.SubElement.SE_CheckBoxContents, option, self
        )
        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_CheckBoxLabel, label)

        paint_check_box(
            painter,
            self.indicator_rect(),
            self.checkState(),
            enabled=self.isEnabled(),
            hovered=self.isEnabled() and self.underMouse(),
            focused=bool(
                option.state & QStyle.StateFlag.State_HasFocus
                and option.state & QStyle.StateFlag.State_KeyboardFocusChange
            ),
        )
        painter.end()


class ProgressRingButton(QPushButton):
    """An icon button that can show how far something has got as a ring.

    While the ring shows, the button carries the property ringed="true", so a
    style sheet can drop the frame that would sit around it.
    """

    RING_WIDTH = 2.0
    TRACK_COLOR = QColor("#DCE5F8")

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._progress: float | None = None

    def progress(self) -> float | None:
        return self._progress

    def set_progress(self, progress: float | None) -> None:
        """Show the ring filled from 0 to 1, or remove it with None."""
        if progress is not None:
            progress = min(max(progress, 0.0), 1.0)
        if progress == self._progress:
            return
        toggled = (progress is None) != (self._progress is None)
        self._progress = progress
        if toggled:
            self.setProperty("ringed", progress is not None)
            self.style().unpolish(self)
            self.style().polish(self)
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._progress is None:
            return
        side = min(self.width(), self.height()) - self.RING_WIDTH - 2
        ring = QRectF(0, 0, side, side)
        ring.moveCenter(QRectF(self.rect()).center())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(self.TRACK_COLOR, self.RING_WIDTH))
        painter.drawEllipse(ring)
        if self._progress > 0:
            pen = QPen(ACCENT, self.RING_WIDTH)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            # From the top, clockwise, in sixteenths of a degree.
            painter.drawArc(ring, 90 * 16, -round(self._progress * 360 * 16))
        painter.end()


def paint_check_box(
    painter: QPainter,
    box: QRectF,
    state: Qt.CheckState,
    *,
    enabled: bool = True,
    hovered: bool = False,
    focused: bool = False,
) -> None:
    """Draw ModernCheckBox's box, for rows that draw themselves too."""
    look = ModernCheckBox
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if focused:
        ring = QColor(ACCENT)
        ring.setAlphaF(0.35)
        painter.setPen(QPen(ring, 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(
            box.adjusted(-2.0, -2.0, 2.0, 2.0), look.RADIUS + 2, look.RADIUS + 2
        )
    if state == Qt.CheckState.Unchecked:
        border = (
            look.DISABLED_COLOR if not enabled
            else look.TICKED_COLOR if hovered
            else look.BORDER_COLOR
        )
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(QColor("#FFFFFF") if enabled else look.DISABLED_FILL)
        painter.drawRoundedRect(
            box.adjusted(0.5, 0.5, -0.5, -0.5), look.RADIUS, look.RADIUS
        )
        painter.restore()
        return

    fill = (
        look.DISABLED_TICKED if not enabled
        else look.HOVER_COLOR if hovered
        else look.TICKED_COLOR
    )
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(fill)
    painter.drawRoundedRect(box, look.RADIUS, look.RADIUS)
    pen = QPen(QColor("#FFFFFF"), 1.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    left, top = box.left(), box.top()
    if state == Qt.CheckState.PartiallyChecked:
        painter.drawLine(QPointF(left + 4.5, top + 8.0), QPointF(left + 11.5, top + 8.0))
    else:
        tick = QPainterPath(QPointF(left + 4.2, top + 8.4))
        tick.lineTo(left + 7.0, top + 11.1)
        tick.lineTo(left + 11.9, top + 5.4)
        painter.drawPath(tick)
    painter.restore()


_OWN_SCREEN = "ownScreenText"


def _keeps_own_screen(widget: QWidget) -> bool:
    window = widget.window()
    return window is not None and bool(window.property(_OWN_SCREEN))


def suit_text_to_screen(screen: QScreen | None, root: QWidget | None = None) -> None:
    """Hint the app's text to suit the scale of screen.

    At 100%, text is hinted to whole pixels, as Windows draws its own;
    Qt left to itself stops hinting on every screen once any one is
    scaled, and drew the same letter crisp in one place and smeared in
    the next. On a scaled screen, such as a 150% portable monitor,
    hinting snaps some strokes of a Chinese character to one pixel and
    others to two, so there letters keep their true shapes.

    Widgets made later take this from the app's font. Under a style sheet
    Qt doesn't pass a new app font on to widgets that already exist, so
    each gets its own font with the hinting set; its other font
    properties stay as they are now, style sheets' included. Text
    documents follow their widget's font.

    With root, only root's window and the widgets in it change: a window
    that keeps to its own screen, such as History beside the main window
    while one of them is on another monitor. Otherwise the app font and
    every widget outside such windows do.
    """
    scaled = screen is not None and screen.devicePixelRatio() > 1
    hinting = (
        QFont.HintingPreference.PreferNoHinting
        if scaled
        else QFont.HintingPreference.PreferFullHinting
    )

    def give(owner) -> None:
        font = owner.font()
        if font.hintingPreference() != hinting:
            font.setHintingPreference(hinting)
            owner.setFont(font)

    if root is not None:
        widgets = [root, *root.findChildren(QWidget)]
    else:
        give(QApplication.instance())
        widgets = [widget for widget in QApplication.allWidgets() if not _keeps_own_screen(widget)]
    for widget in widgets:
        give(widget)


class _ScreenText(QObject):
    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Show, QEvent.Type.DevicePixelRatioChange):
            if watched.property(_OWN_SCREEN):
                suit_text_to_screen(watched.screen(), watched)
            else:
                suit_text_to_screen(watched.screen())
        return False


_screen_text: _ScreenText | None = None


def use_even_text_strokes(window: QWidget, *, own_screen: bool = False) -> None:
    """Draw the app's text to suit the screen window is on, wherever it moves.

    own_screen keeps window's text to the screen window itself is on,
    apart from the rest of the app's.
    """
    global _screen_text
    if _screen_text is None:
        _screen_text = _ScreenText()
    if own_screen:
        window.setProperty(_OWN_SCREEN, True)
        suit_text_to_screen(window.screen(), window)
    else:
        suit_text_to_screen(window.screen())
    window.installEventFilter(_screen_text)


def wrapped_tooltip(text: str) -> str:
    """text as rich text that wraps at TOOLTIP_WIDTH, or as it is if it fits."""
    if not text or text.lstrip().startswith("<"):
        return text
    font = QFont()
    font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
    font.setPixelSize(12)
    metrics = QFontMetrics(font)
    lines = text.split("\n")
    if max(metrics.horizontalAdvance(line) for line in lines) <= TOOLTIP_WIDTH:
        return text
    # A table is the one rich-text box Qt lets a tooltip take its width from.
    body = "<br>".join(html.escape(line) for line in lines)
    return f"<table width='{TOOLTIP_WIDTH}'><tr><td>{body}</td></tr></table>"


def show_modern_tooltip(position: QPoint, text: str, widget: QWidget, duration: int = -1) -> None:
    """Show text as widget's tooltip at a global position, wrapped and padded."""
    # Qt hands a tooltip that is still showing to the next widget, and
    # the handed-over one loses its style sheet's padding; start afresh.
    for shown in QApplication.topLevelWidgets():
        if shown.metaObject().className() == "QTipLabel" and shown.isVisible():
            shown.hide()
    QToolTip.showText(position, wrapped_tooltip(text), widget, QRect(), duration)


class _ModernToolTips(QObject):
    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.ToolTip or not isinstance(watched, QWidget):
            return False
        text = watched.toolTip()
        if not text:
            return False
        show_modern_tooltip(event.globalPos(), text, watched, watched.toolTipDuration())
        return True


_modern_tooltips: _ModernToolTips | None = None


def use_modern_tooltips(root: QWidget) -> None:
    """Show the tooltips of root and the widgets in it wrapped and padded.

    Qt shows a plain-text tooltip on one line, so the longer ones ran across
    the screen. Widgets that have a tooltip when this is called get it
    wrapped at TOOLTIP_WIDTH whenever it shows, whatever it has changed to.
    """
    global _modern_tooltips
    if _modern_tooltips is None:
        _modern_tooltips = _ModernToolTips()
    for widget in (root, *root.findChildren(QWidget)):
        if widget.toolTip():
            widget.installEventFilter(_modern_tooltips)


class BusyPlaceholder(QObject):
    """Says what an empty text box is waiting for, such as "Translating...".

    The dots count up while Windows' animation effects are on, so a slow
    first answer still shows that something is under way.
    """

    INTERVAL_MS = 450

    def __init__(self, view: QTextEdit):
        super().__init__(view)
        self._view = view
        self._text = ""
        self._step = 0
        self._idle_text = ""
        self._timer = QTimer(self)
        self._timer.setInterval(self.INTERVAL_MS)
        self._timer.timeout.connect(self._advance)

    def is_active(self) -> bool:
        return bool(self._text)

    def set_idle_text(self, text: str) -> None:
        """What the box says when nothing is under way."""
        self._idle_text = text
        if not self._text:
            self._view.setPlaceholderText(text)

    def start(self, text: str) -> None:
        self._text = text
        self._step = 0
        if ui_motion.animations_enabled():
            self._text = text.rstrip(".…")
            self._advance()
            self._timer.start()
        else:
            self._view.setPlaceholderText(text)

    def stop(self) -> None:
        self._timer.stop()
        self._text = ""
        self._view.setPlaceholderText(self._idle_text)

    def _advance(self) -> None:
        self._step = self._step % 3 + 1
        self._view.setPlaceholderText(self._text + "." * self._step)


class BusyLine(_Sweeping, QWidget):
    """A thin line that sweeps to and fro over a text box still being filled.

    Once a long text fills its box, more arriving below shows nowhere in
    view; the line stays put above the box however far it is scrolled. It
    runs along a faint rule, and both keep their strip of space when they
    aren't showing, so nothing moves as they fade in and out. With Windows'
    animation effects off, a still line spans the whole width instead.
    """

    RULE_COLOR = QColor("#DCF3F0")
    THICKNESS = 2
    # The line's length, as a share of the width.
    LENGTH = 0.28

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setFixedHeight(3)
        self._set_up_sweep()

    def line_rect(self) -> QRectF:
        """Where the line is now: a part of the width, or all of it if still."""
        left, length = self._light_span(self.width(), self.LENGTH)
        return QRectF(left, 0, length, self.THICKNESS)

    def paintEvent(self, event):
        if not self._strength.value:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._strength.value)
        painter.setPen(Qt.PenStyle.NoPen)
        # On a scaled screen the strip can start between two pixels, which
        # would blur the line's edges; start it on the next whole one.
        device = painter.deviceTransform()
        painter.translate(0, (math.ceil(device.dy()) - device.dy()) / device.m22())
        radius = self.THICKNESS / 2
        line = self.line_rect()
        rule = QRectF(0, line.y(), self.width(), line.height())
        for color, rect in ((self.RULE_COLOR, rule), (self.BUSY_COLOR, line)):
            painter.setBrush(color)
            painter.drawRoundedRect(rect, radius, radius)
        painter.end()


def style_menu(menu: QMenu) -> None:
    """The tray menu's look, without the line icons Qt's text menus carry."""
    menu.setStyleSheet(MENU_STYLE)
    for action in menu.actions():
        action.setIcon(QIcon())


class _ModernContextMenus(QObject):
    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.ContextMenu:
            return False
        if isinstance(watched, QLineEdit):
            menu = watched.createStandardContextMenu()
        else:
            view = watched.parent()
            if not isinstance(view, QTextEdit):
                return False
            # The view's menu wants the click in document coordinates.
            offset = QPoint(view.horizontalScrollBar().value(), view.verticalScrollBar().value())
            menu = view.createStandardContextMenu(event.pos() + offset)
        style_menu(menu)
        menu.exec(event.globalPos())
        menu.deleteLater()
        return True


_modern_context_menus: _ModernContextMenus | None = None


def use_modern_context_menu(widget: QTextEdit | QLineEdit) -> None:
    """Give a text view or field's right-click menu the tray menu's look."""
    global _modern_context_menus
    if _modern_context_menus is None:
        _modern_context_menus = _ModernContextMenus()
    # A view's right-clicks arrive at its viewport.
    target = widget.viewport() if isinstance(widget, QAbstractScrollArea) else widget
    target.installEventFilter(_modern_context_menus)
