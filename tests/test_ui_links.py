from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QHelpEvent, QMouseEvent, QTextCharFormat, QTextCursor
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QTextEdit, QToolTip

import ui_links
from app_i18n import set_ui_language, tr
from ui_links import LinkOpener, link_tooltip, link_url, style_links
from ui_rich_text import LINK_COLOR, MarkdownEditing


CTRL = Qt.KeyboardModifier.ControlModifier
LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def opened(monkeypatch):
    urls = []
    monkeypatch.setattr(
        ui_links,
        "QDesktopServices",
        SimpleNamespace(openUrl=lambda url: urls.append(url.toString()) or True),
    )
    return urls


def _view(qapp, view, markdown):
    view.resize(420, 240)
    view.setMarkdown(markdown)
    view.link_opener = LinkOpener(view)
    view.show()
    qapp.processEvents()
    return view


@pytest.fixture
def reader(qapp):
    view = QTextEdit()
    view.setReadOnly(True)
    yield view
    view.deleteLater()
    qapp.processEvents()


class Editor(MarkdownEditing, QTextEdit):
    pass


@pytest.fixture
def editor(qapp):
    view = Editor()
    yield view
    view.deleteLater()
    qapp.processEvents()


def _point_in(view, text):
    """A point inside the first appearance of text, in viewport coordinates."""
    start = view.toPlainText().index(text)
    cursor = QTextCursor(view.document())
    cursor.setPosition(start + len(text) // 2)
    return view.cursorRect(cursor).center()


def _move(view, point, modifiers=Qt.KeyboardModifier.NoModifier):
    viewport = view.viewport()
    QApplication.sendEvent(viewport, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(point), QPointF(viewport.mapToGlobal(point)),
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, modifiers,
    ))


@pytest.mark.parametrize(
    ("href", "expected"),
    [
        ("https://example.com/a?b=1", "https://example.com/a?b=1"),
        ("http://example.com", "http://example.com"),
        ("mailto:someone@example.com", "mailto:someone@example.com"),
        ("www.example.com", "http://www.example.com"),
        ("HTTPS://Example.com", "https://example.com"),
    ],
)
def test_web_and_mail_links_open(href, expected):
    assert link_url(href).toString() == expected


@pytest.mark.parametrize(
    "href",
    [
        "",
        "   ",
        "file:///C:/Windows/System32/calc.exe",
        "C:/Windows/System32/calc.exe",
        "javascript:alert(1)",
        "ms-settings:privacy",
        "docs/readme.md",
        "#section",
        "https://",
    ],
)
def test_links_to_files_programs_and_pages_nearby_stay_shut(href):
    assert link_url(href) is None


def test_style_links_shows_links_in_the_link_colour(reader, qapp):
    view = _view(qapp, reader, "Plain [a link](https://example.com) and **[bold](https://b.example)**")
    cursor = QTextCursor(view.document())
    cursor.select(QTextCursor.SelectionType.Document)
    text_colour = QTextCharFormat()
    text_colour.setForeground(QColor("#2C3E50"))
    cursor.mergeCharFormat(text_colour)

    style_links(view.document())

    links, plain = {}, []
    block = view.document().begin()
    iterator = block.begin()
    while not iterator.atEnd():
        fmt = iterator.fragment().charFormat()
        if fmt.isAnchor():
            links[fmt.anchorHref()] = fmt
        else:
            plain.append(fmt)
        iterator += 1
    assert sorted(links) == ["https://b.example", "https://example.com"]
    for fmt in links.values():
        assert fmt.foreground().color() == QColor(LINK_COLOR)
        assert fmt.fontUnderline()
    assert links["https://b.example"].fontWeight() >= 600
    assert plain
    for fmt in plain:
        assert fmt.foreground().color() == QColor("#2C3E50")
        assert not fmt.fontUnderline()


def test_ctrl_click_opens_a_link(reader, qapp, opened):
    view = _view(qapp, reader, "Read [the docs](https://example.com/docs) first.")

    QTest.mouseClick(view.viewport(), LEFT, CTRL, _point_in(view, "the docs"))

    assert opened == ["https://example.com/docs"]


def test_a_plain_click_on_a_link_only_places_the_caret(reader, qapp, opened):
    view = _view(qapp, reader, "Read [the docs](https://example.com/docs) first.")

    QTest.mouseClick(view.viewport(), LEFT, pos=_point_in(view, "the docs"))

    assert opened == []


def test_ctrl_click_beside_a_link_opens_nothing(reader, qapp, opened):
    view = _view(qapp, reader, "Read [the docs](https://example.com/docs) first.")

    QTest.mouseClick(view.viewport(), LEFT, CTRL, _point_in(view, "first"))

    assert opened == []


def test_ctrl_click_on_a_link_to_a_program_opens_nothing(reader, qapp, opened):
    view = _view(qapp, reader, "Run [this](file:///C:/Windows/System32/calc.exe) now.")

    QTest.mouseClick(view.viewport(), LEFT, CTRL, _point_in(view, "this"))

    assert opened == []


def test_holding_ctrl_over_a_link_shows_a_hand(reader, qapp):
    view = _view(qapp, reader, "Read [the docs](https://example.com/docs) first.")
    viewport = view.viewport()
    link = _point_in(view, "the docs")

    _move(view, link)
    assert viewport.cursor().shape() == Qt.CursorShape.IBeamCursor
    _move(view, link, CTRL)
    assert viewport.cursor().shape() == Qt.CursorShape.PointingHandCursor
    _move(view, _point_in(view, "first"), CTRL)
    assert viewport.cursor().shape() == Qt.CursorShape.IBeamCursor


def test_hovering_a_link_says_where_it_goes_and_how_to_open_it(reader, qapp, wait_until):
    view = _view(qapp, reader, "Read [the docs](https://example.com/docs) first.")
    viewport = view.viewport()
    link = _point_in(view, "the docs")

    QApplication.sendEvent(
        viewport, QHelpEvent(QEvent.Type.ToolTip, link, viewport.mapToGlobal(link))
    )

    assert QToolTip.isVisible()
    assert "https://example.com/docs" in QToolTip.text()
    assert tr("main.link.open_hint") in QToolTip.text()
    assert Qt.mightBeRichText(QToolTip.text())
    assert "&lt;" not in QToolTip.text()
    _move(view, _point_in(view, "first"))
    # Qt lets a tooltip linger a moment before it goes.
    wait_until(lambda: not QToolTip.isVisible())


def test_the_hint_follows_the_language_and_leaves_out_links_that_dont_open():
    assert "Ctrl" in link_tooltip("https://example.com")
    assert tr("main.link.open_hint") not in link_tooltip("docs/readme.md")
    set_ui_language("zh-CN")
    assert "按住 Ctrl" in link_tooltip("https://example.com")


def test_a_long_address_loses_its_middle_in_the_tooltip():
    address = "https://example.com/" + "a" * 300 + "/end"

    tip = link_tooltip(address)

    # How much fits depends on the font, so only the ends are checked.
    assert "https" in tip
    assert "/end" in tip
    assert "…" in tip
    assert "a" * 300 not in tip


def test_ctrl_click_in_the_input_box_leaves_the_caret_and_marks_alone(editor, qapp, opened):
    editor.resize(420, 240)
    editor.set_source_text("Some text and [a link](https://example.com) here")
    editor.link_opener = LinkOpener(editor)
    editor.show()
    qapp.processEvents()
    editor.moveCursor(QTextCursor.MoveOperation.Start)
    shown = editor.toPlainText()

    QTest.mouseClick(editor.viewport(), LEFT, CTRL, _point_in(editor, "a link"))

    assert opened == ["https://example.com"]
    assert editor.textCursor().position() == 0
    assert editor.toPlainText() == shown
    assert editor.source_text() == "Some text and [a link](https://example.com) here"
