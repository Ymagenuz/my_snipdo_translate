import gc
from types import SimpleNamespace

from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QEnterEvent, QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QLabel,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionSlider,
    QTextBrowser,
    QTextEdit,
    QWidget,
)
import pytest

import ui_controls
from ui_controls import (
    DROPDOWN_STYLE,
    TOOLTIP_WIDTH,
    MENU_STYLE,
    BusyLine,
    BusyPlaceholder,
    DropdownComboBox,
    ModernCheckBox,
    ModernScrollBar,
    POPUP_LIST_STYLE,
    keep_scroll_position,
    style_menu,
    style_popup_list,
    suit_text_to_screen,
    use_even_text_strokes,
    use_modern_scroll_bar,
    wrapped_tooltip,
)


@pytest.fixture
def scroll_bar(qapp):
    view = QTextEdit()
    view.setStyleSheet("background-color: #FFFFFF;")
    bar = use_modern_scroll_bar(view)
    view.setPlainText("\n".join(f"Line {number}" for number in range(300)))
    view.resize(300, 200)
    view.show()
    qapp.processEvents()
    yield bar
    view.deleteLater()
    qapp.processEvents()


def _enter(bar):
    QApplication.sendEvent(bar, QEnterEvent(
        QPointF(5, 5), QPointF(5, 5), QPointF(bar.mapToGlobal(QPoint(5, 5)))
    ))


def _leave(bar):
    QApplication.sendEvent(bar, QEvent(QEvent.Type.Leave))


def _painted_width(bar):
    """Columns of the handle that grab() shows across its middle row."""
    option = QStyleOptionSlider()
    bar.initStyleOption(option)
    handle = bar.style().subControlRect(
        QStyle.ComplexControl.CC_ScrollBar, option, QStyle.SubControl.SC_ScrollBarSlider, bar
    )
    image = bar.grab().toImage()
    row = handle.center().y()
    handle_color = QColor(ModernScrollBar.REST_COLOR).lightness()
    return sum(
        1 for x in range(image.width())
        if image.pixelColor(x, row).alpha() > 128
        and image.pixelColor(x, row).lightness() <= handle_color + 8
    )


def test_scroll_bar_rests_thin_and_widens_smoothly_under_the_pointer(
    scroll_bar, motion_on, wait_until
):
    assert scroll_bar.thickness() == ModernScrollBar.REST_THICKNESS
    assert _painted_width(scroll_bar) == ModernScrollBar.REST_THICKNESS

    _enter(scroll_bar)
    assert scroll_bar.expansion() < 1  # Eases in rather than jumping.
    wait_until(lambda: scroll_bar.expansion() == 1)

    assert scroll_bar.thickness() == ModernScrollBar.HOVER_THICKNESS
    assert _painted_width(scroll_bar) == ModernScrollBar.HOVER_THICKNESS


def test_scroll_bar_settles_back_a_moment_after_the_pointer_leaves(
    scroll_bar, motion_on, wait_until
):
    _enter(scroll_bar)
    wait_until(lambda: scroll_bar.expansion() == 1)

    _leave(scroll_bar)
    QTest.qWait(ModernScrollBar.COLLAPSE_DELAY_MS // 2)
    assert scroll_bar.expansion() == 1
    wait_until(lambda: scroll_bar.expansion() == 0)


def test_scroll_bar_stays_wide_while_its_handle_is_dragged(
    scroll_bar, motion_on, wait_until
):
    _enter(scroll_bar)
    wait_until(lambda: scroll_bar.expansion() == 1)
    scroll_bar.setSliderDown(True)

    _leave(scroll_bar)
    QTest.qWait(ModernScrollBar.COLLAPSE_DELAY_MS + 100)
    assert scroll_bar.expansion() == 1

    scroll_bar.setSliderDown(False)
    scroll_bar.sliderReleased.emit()
    wait_until(lambda: scroll_bar.expansion() == 0)


def test_scroll_bar_widens_at_once_without_animations(scroll_bar):
    _enter(scroll_bar)
    assert scroll_bar.expansion() == 1


@pytest.mark.parametrize(
    ("view_type", "style_sheet", "background"),
    [
        # The source and back-translation boxes: a bare rule with a side bar,
        # which once drew a stray line beside the scroll bar.
        (QTextEdit, "background-color: #FAFAFA; border-left: 2px solid #D7BDE2;", "#fafafa"),
        # The changelog: a scoped rule, which once left the scroll bar on a
        # strip of the window's grey.
        (
            QTextBrowser,
            "QTextBrowser { background-color: #FFFFFF; border: 1px solid #E4E7ED;"
            " border-radius: 8px; }",
            "#ffffff",
        ),
    ],
)
def test_scroll_bar_floats_on_the_text_box_background(
    qapp, view_type, style_sheet, background
):
    window = QWidget()
    # The main window's bare rule reaches every widget inside it.
    window.setStyleSheet("background-color: #F5F7FA;")
    view = view_type(window)
    view.setStyleSheet(style_sheet)
    bar = use_modern_scroll_bar(view)
    view.setPlainText("\n".join(f"Line {number}" for number in range(300)))
    view.setGeometry(10, 10, 300, 200)
    window.resize(320, 220)
    window.show()
    qapp.processEvents()

    # A row below the handle, across the column the scroll bar sits in.
    image = view.grab().toImage()
    left = bar.mapTo(view, QPoint(0, 0)).x()
    row = bar.mapTo(view, QPoint(0, bar.height() - 12)).y()
    colours = {image.pixelColor(x, row).name() for x in range(left, left + bar.width())}
    assert colours == {background}
    window.deleteLater()
    qapp.processEvents()


def test_scroll_bar_has_no_arrow_buttons_and_its_handle_can_be_grabbed(scroll_bar):
    option = QStyleOptionSlider()
    scroll_bar.initStyleOption(option)

    def rect(control):
        return scroll_bar.style().subControlRect(
            QStyle.ComplexControl.CC_ScrollBar, option, control, scroll_bar
        )

    assert rect(QStyle.SubControl.SC_ScrollBarAddLine).height() == 0
    assert rect(QStyle.SubControl.SC_ScrollBarSubLine).height() == 0
    assert scroll_bar.width() == 12

    QTest.mousePress(
        scroll_bar, Qt.MouseButton.LeftButton,
        pos=rect(QStyle.SubControl.SC_ScrollBarSlider).center(),
    )
    assert scroll_bar.isSliderDown()
    QTest.mouseRelease(scroll_bar, Qt.MouseButton.LeftButton)


class _HideSpy(QObject):
    def __init__(self):
        super().__init__()
        self.hides = 0

    def eventFilter(self, _watched, event):
        self.hides += event.type() == QEvent.Type.Hide
        return False


def test_refilled_text_keeps_the_scroll_bar_and_the_readers_place(scroll_bar):
    view = scroll_bar.parentWidget().parentWidget()
    spy = _HideSpy()
    scroll_bar.installEventFilter(spy)
    scroll_bar.setValue(700)

    with keep_scroll_position(view):
        view.setPlainText("\n".join(f"Line {number}" for number in range(320)))

    assert scroll_bar.value() == 700
    assert spy.hides == 0

    # A scroll bar no longer needed still goes.
    with keep_scroll_position(view):
        view.setPlainText("Short.")
    assert not scroll_bar.isVisible()
    scroll_bar.removeEventFilter(spy)


@pytest.fixture
def combo(qapp):
    combo = DropdownComboBox()
    combo.addItems(["Auto", "English", "Français"])
    combo.resize(120, 28)
    combo.show()
    qapp.processEvents()
    yield combo
    combo.hidePopup()
    combo.deleteLater()
    qapp.processEvents()


def test_dropdown_chevron_turns_over_while_the_list_is_open(
    combo, qapp, motion_on, wait_until
):
    assert not combo.is_open()

    combo.showPopup()
    qapp.processEvents()
    assert combo.is_open()
    wait_until(lambda: combo._turn.value == 1)

    combo.hidePopup()
    qapp.processEvents()
    assert not combo.is_open()
    wait_until(lambda: combo._turn.value == 0)


def test_dropdown_lists_keep_their_slim_scroll_bar_through_garbage_collection(combo):
    # Handed over through combo.view()'s temporary wrapper, the bar's Python
    # half once got collected and the list painted Qt's default bar again.
    gc.collect()

    assert isinstance(combo.view().verticalScrollBar(), ModernScrollBar)


def _see_through_list_window(window):
    """Mark a list window the way Qt 6.10's Windows 11 style does."""
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)


def _has_windows_border_and_shadow(window):
    flags = window.windowFlags()
    return not (
        window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        or flags & Qt.WindowType.FramelessWindowHint
        or flags & Qt.WindowType.NoDropShadowWindowHint
    )


def test_dropdown_lists_keep_the_windows_border_and_shadow(combo, qapp):
    # Qt 6.10 made the list window see-through so the style could paint a
    # border, which the list's white rows covered: no border, no shadow.
    window = combo.view().window()
    _see_through_list_window(window)

    combo.showPopup()
    qapp.processEvents()
    assert _has_windows_border_and_shadow(window)
    combo.hidePopup()

    # The style marks it again whenever it re-polishes the combo box.
    _see_through_list_window(window)
    combo.showPopup()
    qapp.processEvents()
    assert _has_windows_border_and_shadow(window)


@pytest.fixture
def corner_requests(monkeypatch):
    requests = []

    def set_window_attribute(hwnd, attribute, value, size):
        requests.append((hwnd, attribute, value._obj.value, size))
        return 0

    monkeypatch.setattr(ui_controls, "_dwm_set_window_attribute", lambda: set_window_attribute)
    monkeypatch.setattr(
        ui_controls, "QGuiApplication", SimpleNamespace(platformName=lambda: "windows")
    )
    return requests


def test_dropdown_lists_ask_windows_for_rounded_corners(combo, corner_requests):
    combo.showPopup()

    window = combo.view().window()
    assert corner_requests == [(int(window.winId()), 33, 2, 4)]


def test_completer_lists_ask_windows_for_rounded_corners(qapp, corner_requests):
    view = QListView()
    view.setWindowFlags(Qt.WindowType.Popup)

    style_popup_list(view)

    assert corner_requests == [(int(view.winId()), 33, 2, 4)]
    assert _has_windows_border_and_shadow(view)
    view.deleteLater()


def test_dropdown_lists_get_rounded_rows_and_a_slim_scroll_bar(combo):
    view = combo.view()

    assert DROPDOWN_STYLE in combo.styleSheet()
    assert view.styleSheet() == POPUP_LIST_STYLE
    # Style-sheet rows only apply through the styled delegate.
    assert type(view.itemDelegate()) is QStyledItemDelegate
    assert isinstance(view.verticalScrollBar(), ModernScrollBar)


@pytest.fixture
def check_box(qapp):
    # The Settings dialog's rule, under which Qt drew a ticked box as a bare tick.
    window = QWidget()
    window.setStyleSheet("QCheckBox { color: #303133; font-size: 13px; spacing: 8px; }")
    box = ModernCheckBox("Enable global selection translation", window)
    box.resize(box.sizeHint())
    window.resize(box.sizeHint())
    window.show()
    qapp.processEvents()
    # Wherever the pointer happens to be, test the resting look.
    box.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, False)
    yield box
    window.deleteLater()
    qapp.processEvents()


def _box_colours(check_box):
    image = check_box.grab().toImage()
    box = check_box.indicator_rect().toAlignedRect()
    middle = box.center().y()
    return (
        # The left edge, halfway down: border or fill, never the tick.
        image.pixelColor(box.left(), middle),
        # Inside the box, near its top-left corner, clear of the tick.
        image.pixelColor(box.left() + 3, box.top() + 3),
    )


def test_ticked_check_box_fills_its_box_with_teal(check_box):
    check_box.setChecked(True)

    edge, inside = _box_colours(check_box)

    assert edge.name() == ModernCheckBox.TICKED_COLOR.name() == "#0e9a8b"
    assert inside.name() == ModernCheckBox.TICKED_COLOR.name()


def test_unticked_check_box_shows_an_empty_box_with_the_same_shape(check_box):
    check_box.setChecked(False)

    edge, inside = _box_colours(check_box)

    assert edge.name() == ModernCheckBox.BORDER_COLOR.name()
    assert inside.name() == "#ffffff"


def test_short_tooltips_stay_as_they_are():
    assert wrapped_tooltip("Source language") == "Source language"
    assert wrapped_tooltip("Provider: A\nModel: b") == "Provider: A\nModel: b"


def test_long_tooltips_wrap_at_a_readable_width():
    text = (
        "When on, each finished translation is translated back into the source "
        "language so you can check the meaning. <Each> request & more."
    )

    wrapped = wrapped_tooltip(text)

    assert wrapped.startswith(f"<table width='{TOOLTIP_WIDTH}'>")
    assert "&lt;Each&gt; request &amp; more." in wrapped


@pytest.fixture
def busy_view(qapp):
    view = QTextEdit()
    busy = BusyPlaceholder(view)
    busy.set_idle_text("Press Ctrl+Enter to translate")
    yield view, busy
    view.deleteLater()
    qapp.processEvents()


def test_busy_placeholder_counts_its_dots_while_motion_is_on(busy_view, motion_on):
    view, busy = busy_view

    busy.start("Translating...")
    seen = {view.placeholderText()}
    for _ in range(3):
        QTest.qWait(BusyPlaceholder.INTERVAL_MS + 30)
        seen.add(view.placeholderText())

    assert seen == {"Translating.", "Translating..", "Translating..."}
    busy.stop()
    assert view.placeholderText() == "Press Ctrl+Enter to translate"


def test_busy_placeholder_holds_still_without_motion(busy_view):
    view, busy = busy_view

    busy.start("Translating...")
    QTest.qWait(BusyPlaceholder.INTERVAL_MS + 30)

    assert view.placeholderText() == "Translating..."
    assert busy.is_active()
    busy.stop()
    assert not busy.is_active()


@pytest.fixture
def busy_line(qapp):
    box = QWidget()
    box.setStyleSheet("background-color: #FFFFFF;")
    line = BusyLine(box)
    line.setGeometry(0, 10, 400, line.height())
    box.resize(400, 40)
    box.show()
    qapp.processEvents()
    yield line
    box.deleteLater()
    qapp.processEvents()


def _line_colours(line):
    """What the strip shows at its left end, in the middle and at its right end."""
    image = line.window().grab().toImage()
    y = line.y() + 1
    return [image.pixelColor(x, y).name().upper() for x in (4, 200, 395)]


BLANK, RULE, LINE = "#FFFFFF", BusyLine.RULE_COLOR.name().upper(), BusyLine.BUSY_COLOR.name().upper()


def test_busy_line_sweeps_until_the_text_is_complete_and_then_fades(
    busy_line, motion_on, wait_until
):
    assert _line_colours(busy_line) == [BLANK] * 3

    busy_line.set_busy(True)
    assert busy_line.is_sweeping()
    start = busy_line.line_rect().left()
    wait_until(lambda: busy_line.line_rect().left() > start + 5)

    busy_line.set_busy(False)
    # It moves on while it fades, rather than stopping dead.
    assert busy_line.is_sweeping()
    assert _line_colours(busy_line) != [BLANK] * 3
    wait_until(lambda: not busy_line.is_sweeping())
    assert _line_colours(busy_line) == [BLANK] * 3


def test_busy_line_travels_from_end_to_end_and_back(busy_line, motion_on, wait_until):
    busy_line.set_busy(True)
    wait_until(lambda: busy_line._strength.value == 1.0)
    ui_controls.ui_motion.frame_clock().unsubscribe(busy_line._on_frame)
    length = busy_line.width() * BusyLine.LENGTH
    seen = []
    for sweeps in (0, 0.5, 1, 1.5, 2):
        busy_line._on_frame(busy_line._started_at + sweeps * BusyLine.SWEEP_MS / 1000)
        assert busy_line.line_rect().width() == pytest.approx(length)
        seen.append((busy_line.line_rect().center().x(), _line_colours(busy_line)))

    left, middle, right = length / 2, 200, 400 - length / 2
    assert [x for x, _colours in seen] == pytest.approx([left, middle, right, middle, left])
    assert [colours for _x, colours in seen] == [
        [LINE, RULE, RULE], [RULE, LINE, RULE], [RULE, RULE, LINE],
        [RULE, LINE, RULE], [LINE, RULE, RULE],
    ]


def test_busy_line_holds_still_across_the_width_without_motion(busy_line):
    busy_line.set_busy(True)

    assert not busy_line.is_sweeping()
    assert _line_colours(busy_line) == [LINE] * 3

    busy_line.set_busy(False)
    assert _line_colours(busy_line) == [BLANK] * 3


def test_busy_line_rests_while_its_window_is_hidden(busy_line, motion_on):
    box = busy_line.window()
    box.hide()
    busy_line.set_busy(True)
    assert not busy_line.is_sweeping()

    box.show()
    assert busy_line.is_sweeping()
    box.hide()
    assert not busy_line.is_sweeping()
    box.show()
    assert busy_line.is_sweeping()

    # Finished while hidden: nothing is left over when the window returns.
    box.hide()
    busy_line.set_busy(False)
    box.show()
    assert not busy_line.is_sweeping()
    assert _line_colours(busy_line) == [BLANK] * 3


def test_busy_line_carries_on_when_more_work_starts_mid_fade(
    busy_line, motion_on, wait_until
):
    busy_line.set_busy(True)
    wait_until(lambda: busy_line._strength.value == 1.0)
    busy_line.set_busy(False)
    wait_until(lambda: busy_line._strength.value < 0.9)
    place = busy_line.line_rect().left()

    busy_line.set_busy(True)

    assert busy_line.line_rect().left() == place
    wait_until(lambda: busy_line._strength.value == 1.0)
    assert busy_line.is_sweeping()


def test_text_menus_look_like_the_history_menu(qapp):
    view = QTextEdit()
    view.setPlainText("Some text")
    view.selectAll()
    menu = view.createStandardContextMenu()

    style_menu(menu)

    assert menu.styleSheet() == MENU_STYLE
    assert menu.actions()
    assert all(action.icon().isNull() for action in menu.actions())
    menu.deleteLater()
    view.deleteLater()


class _Screen:
    def __init__(self, ratio):
        self._ratio = ratio

    def devicePixelRatio(self):
        return self._ratio


@pytest.fixture
def styled_window(qapp, monkeypatch):
    """A window under a style sheet, as the app's are, with its kinds of text."""
    original = qapp.font()
    window = QWidget()
    window.setObjectName("styledWindow")
    window.setStyleSheet("#styledWindow { background-color: #F3F6FA; }")
    sized_font = QFont()
    sized_font.setFamilies(["Segoe UI", "Microsoft YaHei UI", "sans-serif"])
    sized_font.setPixelSize(15)
    sized = QLabel("Translation", window)
    sized.setFont(sized_font)
    styled = QLabel("ORIGINAL", window)
    styled.setStyleSheet("font-size: 10px; font-weight: 700;")
    view = QTextEdit(window)
    view.setFont(sized_font)
    view.document().setDefaultFont(sized_font)
    view.setHtml("<h2>Heading</h2><p>Body <b>bold</b></p>")
    for widget in (window, *window.findChildren(QWidget)):
        widget.ensurePolished()
    # Leave other tests' widgets alone.
    monkeypatch.setattr(
        ui_controls.QApplication,
        "allWidgets",
        lambda: [window, *window.findChildren(QWidget)],
    )
    yield SimpleNamespace(window=window, sized=sized, styled=styled, view=view)
    window.deleteLater()
    qapp.setFont(original)


def _hinting(text):
    return [
        text.sized.font().hintingPreference(),
        text.styled.font().hintingPreference(),
        text.view.font().hintingPreference(),
        text.view.document().defaultFont().hintingPreference(),
    ]


def test_text_on_a_scaled_screen_keeps_the_true_shapes_of_its_strokes(styled_window, qapp):
    # Hinting at 150% snaps some strokes of a Chinese character to one
    # pixel and others to two.
    unhinted = QFont.HintingPreference.PreferNoHinting

    suit_text_to_screen(_Screen(1.5))

    assert qapp.font().hintingPreference() == unhinted
    assert _hinting(styled_window) == [unhinted] * 4
    assert styled_window.styled.font().pixelSize() == 10
    assert styled_window.styled.font().weight() == 700
    assert styled_window.sized.font().pixelSize() == 15
    later = QLabel("Later", styled_window.window)
    later.ensurePolished()
    assert later.font().hintingPreference() == unhinted


def test_text_at_100_percent_is_hinted_to_whole_pixels_again(styled_window, qapp):
    # Unhinted, the same letter lands crisp in one place and smeared in
    # the next on a 100% screen.
    hinted = QFont.HintingPreference.PreferFullHinting

    suit_text_to_screen(_Screen(1.5))
    suit_text_to_screen(_Screen(1.0))

    assert qapp.font().hintingPreference() == hinted
    assert _hinting(styled_window) == [hinted] * 4
    assert styled_window.styled.font().pixelSize() == 10


def test_a_window_on_its_own_screen_keeps_its_own_hinting(styled_window, qapp, monkeypatch):
    # History may sit on the 100% monitor while the main window is on the
    # 150% one, or the other way round.
    hinted = QFont.HintingPreference.PreferFullHinting
    unhinted = QFont.HintingPreference.PreferNoHinting
    side = QWidget()
    side_text = QLabel("History", side)
    main_widgets = [styled_window.window, *styled_window.window.findChildren(QWidget)]
    monkeypatch.setattr(
        ui_controls.QApplication,
        "allWidgets",
        lambda: [*main_widgets, side, side_text],
    )
    monkeypatch.setattr(side, "screen", lambda: _Screen(1.0))

    use_even_text_strokes(side, own_screen=True)
    suit_text_to_screen(_Screen(1.5))

    assert _hinting(styled_window) == [unhinted] * 4
    assert side_text.font().hintingPreference() == hinted

    # Its own screen's scale changes only its own text.
    monkeypatch.setattr(side, "screen", lambda: _Screen(1.5))
    QApplication.sendEvent(side, QEvent(QEvent.Type.DevicePixelRatioChange))
    assert side_text.font().hintingPreference() == unhinted
    suit_text_to_screen(_Screen(1.0))
    assert _hinting(styled_window) == [hinted] * 4
    assert side_text.font().hintingPreference() == unhinted
    side.deleteLater()


def test_text_follows_the_window_to_another_screen(qapp, monkeypatch):
    screens = []
    monkeypatch.setattr(ui_controls, "suit_text_to_screen", screens.append)
    window = QWidget()

    use_even_text_strokes(window)
    QApplication.sendEvent(window, QEvent(QEvent.Type.DevicePixelRatioChange))

    assert screens == [window.screen(), window.screen()]
    window.deleteLater()


def test_a_scroll_bar_kept_in_place_shows_nothing_until_there_is_more_to_see(qapp):
    view = QTextEdit()
    bar = use_modern_scroll_bar(view)
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    view.resize(200, 100)
    view.show()
    qapp.processEvents()

    def shades():
        image = bar.grab().toImage()
        return {
            image.pixel(x, y) for x in range(image.width()) for y in range(image.height())
        }

    width = view.viewport().width()
    assert len(shades()) == 1

    view.setPlainText("line\n" * 60)
    qapp.processEvents()
    assert len(shades()) > 1
    assert view.viewport().width() == width
    view.deleteLater()


@pytest.fixture
def filled_bar(qapp):
    """The scroll bar of a view with more text than fits."""
    view = QTextEdit()
    view.setStyleSheet("QTextEdit { background-color: #FFFFFF; border: none; }")
    bar = use_modern_scroll_bar(view)
    view.setPlainText("line\n" * 40)
    view.resize(200, 300)
    view.show()
    qapp.processEvents()
    assert bar.maximum() > 0
    yield bar
    view.deleteLater()
    qapp.processEvents()


def _lit_rows(bar):
    """The heights at which the light shows on the scroll bar's handle."""
    image = bar.grab().toImage()
    x = round(bar.width() - bar.EDGE - bar.thickness() / 2)
    light = bar.BUSY_COLOR.name()
    return [y for y in range(image.height()) if image.pixelColor(x, y).name() == light]


def _handle_rows(bar):
    image = bar.grab().toImage()
    x = round(bar.width() - bar.EDGE - bar.thickness() / 2)
    shades = (bar.REST_COLOR.name(), bar.BUSY_COLOR.name())
    return [y for y in range(image.height()) if image.pixelColor(x, y).name() in shades]


def test_a_light_runs_down_the_scroll_handle_and_back_up(filled_bar, motion_on, wait_until):
    bar = filled_bar
    assert _lit_rows(bar) == []
    handle = _handle_rows(bar)

    bar.set_busy(True)
    wait_until(lambda: bar._strength.value == 1.0)
    ui_controls.ui_motion.frame_clock().unsubscribe(bar._on_frame)
    tops = []
    for sweeps in (0, 0.5, 1, 1.5, 2):
        bar._on_frame(bar._started_at + sweeps * bar.SWEEP_MS / 1000)
        lit = _lit_rows(bar)
        assert len(lit) == pytest.approx(len(handle) * bar.LIGHT_LENGTH, abs=4)
        assert set(lit) <= set(handle)
        tops.append(lit[0])

    top, middle, bottom, middle_again, top_again = tops
    assert top == top_again < middle == middle_again < bottom
    assert top - handle[0] <= 2
    # The handle itself stays as long as it was.
    assert _handle_rows(bar)[0] == handle[0]


def test_the_scroll_light_fades_once_the_work_is_complete(filled_bar, motion_on, wait_until):
    bar = filled_bar
    bar.set_busy(True)
    wait_until(lambda: bar._strength.value == 1.0)

    bar.set_busy(False)

    assert bar.is_sweeping()
    wait_until(lambda: not bar.is_sweeping())
    assert _lit_rows(bar) == []


def test_the_scroll_light_holds_still_without_motion(filled_bar):
    bar = filled_bar
    handle = _handle_rows(bar)

    bar.set_busy(True)
    assert not bar.is_sweeping()
    assert len(_lit_rows(bar)) == pytest.approx(len(handle), abs=2)

    bar.set_busy(False)
    assert _lit_rows(bar) == []


def test_no_scroll_light_shows_while_everything_fits(filled_bar, motion_on, wait_until):
    bar = filled_bar
    view = bar.parentWidget().parentWidget()
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
    view.setPlainText("One line.")

    bar.set_busy(True)
    wait_until(lambda: bar._strength.value == 1.0)

    assert _lit_rows(bar) == []


def test_progress_ring_fills_clockwise_from_the_top(qapp):
    button = ui_controls.ProgressRingButton()
    button.setStyleSheet("QPushButton { background: #FFFFFF; border: none; }")
    button.setFixedSize(32, 32)
    # On the ring's right, bottom and left; its radius is 14.
    points = {"right": (29, 16), "bottom": (16, 29), "left": (2, 16)}

    def filled():
        image = button.grab().toImage()
        ratio = image.devicePixelRatio()
        return [
            name for name, (x, y) in points.items()
            if (color := image.pixelColor(round(x * ratio), round(y * ratio))).blue()
            > color.red() + 100
        ]

    assert button.progress() is None
    assert filled() == []
    button.set_progress(0.35)
    assert button.property("ringed") is True
    assert filled() == ["right"]
    button.set_progress(0.6)
    assert filled() == ["right", "bottom"]
    button.set_progress(7)
    assert button.progress() == 1.0
    assert filled() == ["right", "bottom", "left"]
    button.set_progress(None)
    assert button.property("ringed") is False
    assert filled() == []
    button.deleteLater()
