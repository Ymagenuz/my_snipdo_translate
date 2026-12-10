"""Links in the app's text boxes: shown as links, opened with Ctrl+click.

As in Word and VS Code, a plain click on a link still places the caret or
starts a selection, so text with links reads and selects like any other.
Hovering a link shows where it goes; holding Ctrl over it turns the pointer
into a hand, and Ctrl+click opens it in the browser or mail app.

Only web and mail addresses open. A translation or a pasted page could carry
a link to a file or a program, and a click must never start one.
"""
from __future__ import annotations

import html

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, QUrl, pyqtSlot
from PyQt6.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import QTextEdit, QToolTip

from app_i18n import tr
from ui_controls import TOOLTIP_WIDTH, show_modern_tooltip
from ui_rich_text import LINK_COLOR


OPENABLE_SCHEMES = frozenset({"http", "https", "mailto"})
HINT_COLOR = "#C0C4CC"
# How often a hovered link checks for Ctrl pressed or let go while the box
# hasn't the keyboard focus, so its key events go elsewhere.
CTRL_CHECK_MS = 80


def link_url(href: str) -> QUrl | None:
    """The web or mail address a link opens, or None if it opens nothing."""
    href = (href or "").strip()
    if not href:
        return None
    # Markdown makes links of bare www. addresses without saying the scheme.
    if href[:4].lower() == "www.":
        href = "http://" + href
    url = QUrl(href, QUrl.ParsingMode.StrictMode)
    scheme = url.scheme().lower()
    if not url.isValid() or scheme not in OPENABLE_SCHEMES:
        return None
    if scheme != "mailto" and not url.host():
        return None
    return url


def open_link(href: str) -> bool:
    """Open a web or mail link in its app; anything else stays shut."""
    url = link_url(href)
    return url is not None and bool(QDesktopServices.openUrl(url))


def link_at(view: QTextEdit, position: QPoint) -> str:
    """The address of the link under a point in view's viewport, or ""."""
    return view.anchorAt(position) or ""


def opens_link(view: QTextEdit, event) -> bool:
    """Whether a mouse event on view's viewport is a Ctrl+click on a link."""
    return (
        event.button() == Qt.MouseButton.LeftButton
        and bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        and link_url(link_at(view, event.position().toPoint())) is not None
    )


def link_tooltip(href: str) -> str:
    """Where a link goes and, if it opens, how to open it."""
    font = QFont()
    font.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
    font.setPixelSize(12)
    # An address has no spaces to wrap at, so a long one loses its middle.
    shown = QFontMetrics(font).elidedText(
        href.strip(), Qt.TextElideMode.ElideMiddle, TOOLTIP_WIDTH
    )
    # Rich text from the first character, so the tooltip shows it as such
    # instead of wrapping it as plain text with its tags showing.
    tip = f"<div style='white-space: pre;'>{html.escape(shown)}</div>"
    if link_url(href) is not None:
        hint = html.escape(tr("main.link.open_hint"))
        tip += f"<div style='color: {HINT_COLOR};'>{hint}</div>"
    return tip


def style_links(document) -> None:
    """Show every link in a document in the link colour, underlined.

    Views colour their text after reading Markdown, which painted links in
    the text's own colour and left nothing to tell them apart.
    """
    link_format = QTextCharFormat()
    link_format.setForeground(QColor(LINK_COLOR))
    link_format.setFontUnderline(True)
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        spans = []
        while not iterator.atEnd():
            fragment = iterator.fragment()
            fmt = fragment.charFormat()
            if fragment.isValid() and fmt.isAnchor() and fmt.anchorHref():
                spans.append((fragment.position(), fragment.length()))
            iterator += 1
        for position, length in spans:
            cursor = QTextCursor(document)
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(link_format)
        block = block.next()


class LinkOpener(QObject):
    """Opens the links in a text box with Ctrl+click and says how on hover."""

    def __init__(self, view: QTextEdit):
        super().__init__(view)
        self._view = view
        self._pressed = ""
        self._tip_href = ""
        self._pointing = False
        self._restore_shape = Qt.CursorShape.IBeamCursor
        # Runs only while the pointer is over a link that opens.
        self._ctrl_check = QTimer(self)
        self._ctrl_check.setInterval(CTRL_CHECK_MS)
        self._ctrl_check.timeout.connect(self._check_ctrl)
        viewport = view.viewport()
        viewport.setMouseTracking(True)
        viewport.installEventFilter(self)

    def eventFilter(self, watched, event):
        # A box being destroyed still sends its viewport events, and an
        # error raised here would end the app.
        if sip.isdeleted(self._view) or watched is not self._view.viewport():
            return False
        kind = event.type()
        if kind == QEvent.Type.MouseMove:
            self._hover(event.position().toPoint(), event.modifiers())
        elif kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            if opens_link(self._view, event):
                # The caret stays put, so the input box shows no marks and
                # the text doesn't shift under the pointer before release.
                self._pressed = link_at(self._view, event.position().toPoint())
                return True
            self._pressed = ""
        elif kind == QEvent.Type.MouseButtonRelease and self._pressed:
            pressed, self._pressed = self._pressed, ""
            if link_at(self._view, event.position().toPoint()) == pressed:
                open_link(pressed)
            return True
        elif kind == QEvent.Type.ToolTip:
            href = link_at(self._view, event.pos())
            if href:
                self._tip_href = href
                show_modern_tooltip(event.globalPos(), link_tooltip(href), watched)
                return True
        elif kind == QEvent.Type.Leave:
            self._leave()
        return False

    def _hover(self, position: QPoint, modifiers) -> None:
        href = link_at(self._view, position)
        if self._tip_href and href != self._tip_href:
            self._tip_href = ""
            QToolTip.hideText()
        opens = link_url(href) is not None
        if opens:
            self._ctrl_check.start()
        else:
            self._ctrl_check.stop()
        self._point(opens and bool(modifiers & Qt.KeyboardModifier.ControlModifier))

    def _point(self, pointing: bool) -> None:
        if pointing == self._pointing:
            return
        viewport = self._view.viewport()
        if pointing:
            self._restore_shape = viewport.cursor().shape()
            viewport.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            viewport.setCursor(self._restore_shape)
        self._pointing = pointing

    def _leave(self) -> None:
        self._ctrl_check.stop()
        self._point(False)
        self._pressed = ""

    @pyqtSlot()
    def _check_ctrl(self) -> None:
        if sip.isdeleted(self._view):
            self._ctrl_check.stop()
            return
        viewport = self._view.viewport()
        position = viewport.mapFromGlobal(QCursor.pos())
        if not viewport.rect().contains(position):
            self._leave()
            return
        self._hover(position, QGuiApplication.queryKeyboardModifiers())


__all__ = [
    "LinkOpener",
    "link_at",
    "link_tooltip",
    "link_url",
    "open_link",
    "opens_link",
    "style_links",
]
