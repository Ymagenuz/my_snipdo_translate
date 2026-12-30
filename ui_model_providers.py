"""The part of the API page about a model on OpenRouter and who serves it."""

from __future__ import annotations

from collections.abc import Callable

from PyQt6.QtCore import QEvent, QLocale, QObject, QRect, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from api_providers import (
    AUTOMATIC_ROUTING,
    OPENROUTER_API_PROVIDER,
    ProviderRouting,
    RECOMMENDED_ROUTING,
    default_routing,
)
from app_i18n import tr, ui_language
from openrouter_catalog import (
    PASSAGE_TOKENS,
    WORD_LOOKUP_TOKENS,
    ModelDetails,
    ModelHost,
)
from ui_controls import (
    ACCENT,
    ModernCheckBox,
    NoWheelComboBox,
    WrappedLabel,
    keep_scroll_position,
    paint_check_box,
    use_modern_scroll_bar,
)
from ui_motion import SmoothScroller

TEXT = "#303133"
SECONDARY = "#606266"
MUTED = "#747982"
WARNING = "#B26A00"
CHOSEN_ROW = "#EAF1FE"
HOVER_ROW = "#F2F4F7"
TAG_BACKGROUND = "#FAEEDA"
TAG_TEXT = "#633806"

RECOMMENDED, OWN_LIST, AUTOMATIC = "recommended", "own", "automatic"

# Shown until OpenRouter's own names have loaded.
_KNOWN_NAMES = {
    "morph/fp8": "Morph",
    "particle-ai/us": "Particle AI",
    "deepinfra/fp8": "DeepInfra",
}

_BOX_STYLE = """
    QFrame#modelBox {
        background-color: #FFFFFF;
        border: 1px solid #E4E7ED;
        border-radius: 8px;
    }
    /* The main window's background rule reaches every child widget. */
    QFrame#modelBox QLabel, QFrame#modelBox QCheckBox, QWidget#orderRow {
        background-color: transparent;
    }
"""
_SMALL_BUTTON_STYLE = """
    QPushButton {
        background-color: #FFFFFF;
        color: #5F6B7A;
        border: 1px solid #DDE3EA;
        border-radius: 6px;
        min-width: 26px;
        max-width: 26px;
        min-height: 22px;
        max-height: 22px;
        padding: 0;
        font-size: 13px;
        font-weight: 400;
    }
    QPushButton:hover { background-color: #EAF1FE; color: #2F62D6; }
    QPushButton:focus { border-color: #2F62D6; }
    QPushButton:disabled { color: #C0C4CC; background-color: #F7F8FA; }
"""
_TABLE_STYLE = """
    QTableWidget {
        background-color: #FFFFFF;
        border: none;
        outline: 0;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 12px;
    }
    QHeaderView { background-color: #FFFFFF; border: none; }
    QHeaderView::section {
        background-color: #FFFFFF;
        color: #606266;
        border: none;
        border-bottom: 1px solid #E4E7ED;
        padding: 6px;
        font-family: 'Segoe UI', 'Microsoft YaHei UI';
        font-size: 12px;
        font-weight: 400;
    }
    QHeaderView::section:hover { color: #2F62D6; }
"""

_HOST = Qt.ItemDataRole.UserRole
_TAGS = Qt.ItemDataRole.UserRole + 1


def money(amount: float) -> str:
    """A cost in $, with enough digits to compare small ones."""
    if amount <= 0:
        return "$0"
    return "$0.01" if amount < 0.01 else f"${amount:,.2f}"


def _price(amount: float) -> str:
    """A price per million tokens; three digits tell the cheap ones apart."""
    return f"${amount:,.3f}" if amount < 10 else f"${amount:,.2f}"


def _box() -> QFrame:
    box = QFrame()
    box.setObjectName("modelBox")
    box.setStyleSheet(_BOX_STYLE)
    return box


def _label(
    color: str = TEXT, size: int = 13, *, bold: bool = False, wraps: bool = False
) -> QLabel:
    label = WrappedLabel() if wraps else QLabel()
    weight = " font-weight: 600;" if bold else ""
    label.setStyleSheet(f"color: {color}; font-size: {size}px;{weight}")
    # Names come from the network; never read them as HTML.
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


class _HostRows(QStyledItemDelegate):
    """Draws one provider per row: a check box, its name and tags, then numbers."""

    ROW_HEIGHT = 30
    INSET = 6

    def __init__(self, table: "HostTable"):
        super().__init__(table)
        self._table = table

    def sizeHint(self, option, index):
        return QSize(0, self.ROW_HEIGHT)

    def editorEvent(self, event, model, option, index):
        # The table ticks a row for a click anywhere in it; without this, a
        # click on the box itself would count twice.
        return False

    def paint(self, painter, option, index):
        painter.save()
        try:
            self._paint(painter, option.rect, option.font, index)
        finally:
            painter.restore()

    def _paint(self, painter: QPainter, area: QRect, base: QFont, index) -> None:
        table = self._table
        row, column = index.row(), index.column()
        name_item = table.item(row, 0)
        ticked = name_item is not None and name_item.checkState() == Qt.CheckState.Checked
        hovered = row == table.hovered_row
        if ticked or hovered:
            painter.fillRect(area, QColor(CHOSEN_ROW if ticked else HOVER_ROW))
        painter.setPen(QColor("#F0F2F5"))
        painter.drawLine(area.bottomLeft(), area.bottomRight())
        if table.hasFocus() and row == table.currentRow():
            # One frame around the whole row, not around each cell.
            painter.setPen(QPen(ACCENT, 1))
            painter.drawLine(area.topLeft(), area.topRight())
            painter.drawLine(area.bottomLeft(), area.bottomRight())

        font = QFont(base)
        font.setPixelSize(12)
        painter.setFont(font)
        inner = area.adjusted(self.INSET, 0, -self.INSET, 0)
        if column:
            painter.setPen(QColor(TEXT))
            painter.drawText(
                inner,
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                index.data() or "",
            )
            return

        size = ModernCheckBox.SIZE
        box = QRectF(inner.left(), area.top() + (area.height() - size) / 2, size, size)
        paint_check_box(
            painter,
            box,
            Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked,
            hovered=hovered,
        )
        inner.setLeft(int(box.right()) + 8)
        self._paint_name(painter, inner, font, index)

    def _paint_name(self, painter: QPainter, inner: QRect, font: QFont, index) -> None:
        tag_font = QFont(font)
        tag_font.setPixelSize(11)
        tag_metrics = QFontMetrics(tag_font)
        tags = [
            (text, tag_metrics.horizontalAdvance(text) + 10) for text in index.data(_TAGS) or ()
        ]
        metrics = QFontMetrics(font)
        room = inner.width() - sum(width + 5 for _text, width in tags)
        name = metrics.elidedText(index.data() or "", Qt.TextElideMode.ElideRight, room)
        painter.setPen(QColor(TEXT))
        painter.drawText(
            inner, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name
        )
        left = inner.left() + metrics.horizontalAdvance(name) + 5
        height = tag_metrics.height() + 2
        painter.setFont(tag_font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for text, width in tags:
            rect = QRectF(left, inner.top() + (inner.height() - height) / 2, width, height)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(TAG_BACKGROUND))
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor(TAG_TEXT))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            left += width + 5


class HostTable(QTableWidget):
    """The providers of one model; a click or Space ticks and unticks a row."""

    host_toggled = pyqtSignal(str)

    VISIBLE_ROWS = 8
    SPEED_COLUMNS = (4, 5)
    # Column widths; the name takes what is left.
    _WIDTHS = (0, 58, 60, 92, 66, 66)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(0, 6, parent)
        self.hovered_row = -1
        self._hosts: tuple[ModelHost, ...] = ()
        self._ticked: tuple[str, ...] = ()
        self._sort_column = 3
        self._ascending = True
        self.setObjectName("hostTable")
        self.setAccessibleName(tr("settings.api.hosts.name"))
        self.setStyleSheet(_TABLE_STYLE)
        self.setItemDelegate(_HostRows(self))
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setTabKeyNavigation(False)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(_HostRows.ROW_HEIGHT)
        header = self.horizontalHeader()
        header.setSectionsClickable(True)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(20)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in enumerate(self._WIDTHS):
            self.setHorizontalHeaderItem(column, QTableWidgetItem())
            if width:
                self.setColumnWidth(column, width)
        header.sectionClicked.connect(self._sort_by)
        header.setCursor(Qt.CursorShape.PointingHandCursor)
        use_modern_scroll_bar(self)
        SmoothScroller(self)
        self.cellClicked.connect(lambda row, _column: self._toggle(row))
        self.cellEntered.connect(lambda row, _column: self._hover(row))

    def hosts(self) -> list[str]:
        """The slugs of the providers shown, from top to bottom."""
        return [self.item(row, 0).data(_HOST) for row in range(self.rowCount())]

    def set_hosts(self, hosts: tuple[ModelHost, ...]) -> None:
        self._hosts = hosts
        self._fill()

    def set_ticked(self, slugs: tuple[str, ...]) -> None:
        self._ticked = slugs
        for row, slug in enumerate(self.hosts()):
            self.item(row, 0).setCheckState(self._state_of(slug))
        self.viewport().update()

    def _state_of(self, slug: str) -> Qt.CheckState:
        return Qt.CheckState.Checked if slug in self._ticked else Qt.CheckState.Unchecked

    def _sort_by(self, column: int) -> None:
        if column == self._sort_column:
            self._ascending = not self._ascending
        else:
            # Faster is better, so the fastest come first; elsewhere the lowest.
            self._sort_column, self._ascending = column, column != 5
        self._fill()

    @staticmethod
    def _value(host: ModelHost, column: int):
        return (
            host.name.casefold(),
            host.input_price,
            host.output_price,
            host.cost_per_thousand(WORD_LOOKUP_TOKENS),
            host.first_text_seconds,
            host.tokens_per_second,
        )[column]

    def _fill(self) -> None:
        titles = (
            "settings.api.hosts.column.provider",
            "settings.api.hosts.column.input",
            "settings.api.hosts.column.output",
            "settings.api.hosts.column.lookups",
            "settings.api.hosts.column.first_text",
            "settings.api.hosts.column.speed",
        )
        arrow = " ↑" if self._ascending else " ↓"
        for column, key in enumerate(titles):
            title = self.horizontalHeaderItem(column)
            title.setText(tr(key) + (arrow if column == self._sort_column else ""))
            title.setTextAlignment(
                (Qt.AlignmentFlag.AlignRight if column else Qt.AlignmentFlag.AlignLeft)
                | Qt.AlignmentFlag.AlignVCenter
            )
        # Speeds come only with an API key.
        for column in self.SPEED_COLUMNS:
            self.setColumnHidden(
                column, all(self._value(host, column) is None for host in self._hosts)
            )

        by_name = sorted(self._hosts, key=lambda host: self._value(host, 0))
        known = [host for host in by_name if self._value(host, self._sort_column) is not None]
        unknown = [host for host in by_name if self._value(host, self._sort_column) is None]
        known.sort(
            key=lambda host: self._value(host, self._sort_column),
            reverse=not self._ascending,
        )
        current = self.item(self.currentRow(), 0)
        current_slug = current.data(_HOST) if current is not None else None
        with keep_scroll_position(self):
            self.setRowCount(0)
            self.setRowCount(len(self._hosts))
            for row, host in enumerate(known + unknown):
                self._fill_row(row, host)
        slugs = self.hosts()
        if current_slug in slugs:
            self.setCurrentCell(slugs.index(current_slug), 0)
        rows = max(1, min(self.VISIBLE_ROWS, len(self._hosts)))
        self.setFixedHeight(
            self.horizontalHeader().sizeHint().height() + rows * _HostRows.ROW_HEIGHT + 2
        )

    def _fill_row(self, row: int, host: ModelHost) -> None:
        first_text, speed = host.first_text_seconds, host.tokens_per_second
        texts = (
            host.name,
            _price(host.input_price),
            _price(host.output_price),
            money(host.cost_per_thousand(WORD_LOOKUP_TOKENS)),
            "–" if first_text is None else tr("settings.api.hosts.seconds", seconds=f"{first_text:.2f}"),
            "–" if speed is None else f"{speed:.0f}",
        )
        tooltip = host.slug
        if host.uptime_percent is not None:
            tooltip += "\n" + tr(
                "settings.api.hosts.uptime", percent=f"{host.uptime_percent:.1f}"
            )
        for column, text in enumerate(texts):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            item.setToolTip(tooltip)
            if column == 0:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(self._state_of(host.slug))
                item.setData(_HOST, host.slug)
                item.setData(_TAGS, self._tags(host))
            self.setItem(row, column, item)

    @staticmethod
    def _tags(host: ModelHost) -> list[str]:
        tags = []
        if host.discount >= 0.01:
            tags.append(tr("settings.api.hosts.tag.discount", percent=f"{host.discount * 100:.0f}"))
        if host.low_precision:
            tags.append(tr("settings.api.hosts.tag.low_precision"))
        if not host.keeps_no_text:
            tags.append(tr("settings.api.hosts.tag.keeps_text"))
        return tags

    def _toggle(self, row: int) -> None:
        item = self.item(row, 0)
        if item is not None:
            self.host_toggled.emit(item.data(_HOST))

    def _hover(self, row: int) -> None:
        if row != self.hovered_row:
            self.hovered_row = row
            self.viewport().update()

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.Leave:
            self._hover(-1)
        return super().viewportEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._toggle(self.currentRow())
            event.accept()
            return
        super().keyPressEvent(event)
        self.viewport().update()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        if self.currentRow() < 0 and self.rowCount():
            self.setCurrentCell(0, 0)
        self.viewport().update()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.viewport().update()


class ModelProviders(QObject):
    """A model's details and the choice of providers, as rows of a form."""

    retry_requested = pyqtSignal()
    # The table of providers was opened; the page may need to scroll to it.
    table_opened = pyqtSignal()

    def __init__(self, form: QFormLayout, parent: QObject | None = None):
        super().__init__(parent)
        self._form = form
        self._model = ""
        self._details: ModelDetails | None = None
        self._order: list[str] = []
        self._allow_fallbacks = True
        self._mode = AUTOMATIC
        self._message = ""
        self._thinking_off = True

        self.card = self._build_card()
        form.addRow("", self.card)
        self.served_by = self._build_served_by()
        form.addRow(tr("settings.api.served.row"), self.served_by)
        self.order_box = self._build_order()
        form.addRow(tr("settings.api.order.row"), self.order_box)
        self.note = _label(MUTED, 12, wraps=True)
        form.addRow("", self.note)
        self.table_box = self._build_table()
        form.addRow(self.table_box)
        self._rows = (self.card, self.served_by, self.order_box, self.note, self.table_box)
        self._visible = True
        self._table_open = False
        self._refresh()

    # ----- building -----

    def _build_card(self) -> QFrame:
        card = _box()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.name_label = _label(bold=True, wraps=True)
        self.released_label = _label(MUTED, 12)
        title_row.addWidget(self.name_label, 1)
        title_row.addWidget(self.released_label)
        layout.addLayout(title_row)
        self.abilities_label = _label(MUTED, 12, wraps=True)
        layout.addWidget(self.abilities_label)
        self.cost_label = _label(wraps=True)
        layout.addWidget(self.cost_label)
        self.retry_button = QPushButton(tr("settings.api.card.retry"))
        self.retry_button.setAutoDefault(False)
        self.retry_button.clicked.connect(lambda _checked=False: self.retry_requested.emit())
        layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignLeft)
        return card

    def _build_served_by(self) -> QWidget:
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.mode_combo = NoWheelComboBox()
        self.mode_combo.setAccessibleName(tr("settings.api.served.row"))
        self.mode_combo.activated.connect(
            lambda _index: self._choose_mode(self.mode_combo.currentData())
        )
        self.table_button = QPushButton()
        self.table_button.setAutoDefault(False)
        self.table_button.clicked.connect(
            lambda _checked=False: self.open_table(not self._table_open)
        )
        layout.addWidget(self.mode_combo, 1)
        layout.addWidget(self.table_button)
        return row

    def _build_order(self) -> QFrame:
        box = _box()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(14, 6, 14, 10)
        layout.setSpacing(0)
        self._order_rows = QVBoxLayout()
        self._order_rows.setSpacing(0)
        layout.addLayout(self._order_rows)
        self.fallback_checkbox = ModernCheckBox(tr("settings.api.order.fallback"))
        self.fallback_checkbox.setChecked(True)
        self.fallback_checkbox.toggled.connect(self._on_fallback_toggled)
        layout.addSpacing(8)
        layout.addWidget(self.fallback_checkbox)
        return box

    def _build_table(self) -> QFrame:
        box = _box()
        layout = QVBoxLayout(box)
        layout.setContentsMargins(12, 10, 8, 10)
        layout.setSpacing(6)
        self.private_checkbox = ModernCheckBox(tr("settings.api.hosts.private"))
        self.private_checkbox.toggled.connect(self._on_private_toggled)
        layout.addWidget(self.private_checkbox)
        self.table = HostTable()
        self.table.host_toggled.connect(self._on_host_toggled)
        layout.addWidget(self.table)
        self.table_note = _label(MUTED, 12, wraps=True)
        layout.addWidget(self.table_note)
        return box

    # ----- what the page sets and reads -----

    def routing(self) -> ProviderRouting:
        if not self._visible:
            return AUTOMATIC_ROUTING
        return ProviderRouting(
            tuple(self._order), self._allow_fallbacks, self.private_checkbox.isChecked()
        )

    def set_visible(self, visible: bool) -> None:
        self._visible = visible
        self._show_rows()

    def show_loading(self) -> None:
        if self._details is None:
            self._set_card_message(tr("settings.api.card.loading"))

    def show_model(self, model: str, routing: ProviderRouting) -> None:
        """Start on another model, whose details are not known yet."""
        self._model = model
        self._details = None
        self.show_loading()
        self._apply(routing)

    def show_details(self, details: ModelDetails) -> None:
        self._details = details
        self._refresh()

    def show_failure(self, *, unknown_model: bool) -> None:
        self._details = None
        self._set_card_message(
            tr("settings.api.card.unknown" if unknown_model else "settings.api.card.failed"),
            retry=not unknown_model,
        )
        self._refresh()

    def set_thinking_off(self, off: bool) -> None:
        self._thinking_off = off
        self._refresh_card()

    def open_table(self, opened: bool = True) -> None:
        self._table_open = opened
        self._show_rows()
        self._refresh_table()
        if opened:
            self.table_opened.emit()

    # ----- choices -----

    def _recommended(self) -> ProviderRouting | None:
        return RECOMMENDED_ROUTING.get(self._model)

    def _mode_of(self, routing: ProviderRouting) -> str:
        if not routing.order:
            return AUTOMATIC
        recommended = self._recommended()
        if recommended is not None and routing.order == recommended.order:
            return RECOMMENDED
        return OWN_LIST

    def _apply(self, routing: ProviderRouting, *, mode: str = "", message: str = "") -> None:
        self._order = list(routing.order)
        self._allow_fallbacks = routing.allow_fallbacks
        for box, checked in (
            (self.fallback_checkbox, routing.allow_fallbacks),
            (self.private_checkbox, routing.zdr),
        ):
            box.blockSignals(True)
            box.setChecked(checked)
            box.blockSignals(False)
        self._mode = mode or self._mode_of(routing)
        self._message = message
        self._refresh()

    def _set_order(self, order: list[str], *, message: str = "") -> None:
        self._apply(
            ProviderRouting(
                tuple(order), self.fallback_checkbox.isChecked(), self.private_checkbox.isChecked()
            ),
            message=message,
        )

    def _choose_mode(self, mode: str) -> None:
        if mode == RECOMMENDED:
            self._apply(default_routing(OPENROUTER_API_PROVIDER, self._model))
        elif mode == AUTOMATIC:
            self._set_order([])
        else:
            self._apply(
                self.routing(), mode=OWN_LIST, message=tr("settings.api.note.own_list")
            )
            self.open_table()

    def _on_fallback_toggled(self, checked: bool) -> None:
        self._allow_fallbacks = checked
        self._message = ""
        self._refresh_note()

    def _on_private_toggled(self, checked: bool) -> None:
        dropped = []
        if checked:
            keep_text = {
                host.slug for host in self._hosts() if not host.keeps_no_text
            }
            dropped = [slug for slug in self._order if slug in keep_text]
        self._set_order(
            [slug for slug in self._order if slug not in dropped],
            message=tr("settings.api.note.dropped", providers=self._names(dropped))
            if dropped else "",
        )

    def _on_host_toggled(self, slug: str) -> None:
        if slug in self._order:
            self._set_order([other for other in self._order if other != slug])
        else:
            self._set_order([*self._order, slug])

    def _move(self, slug: str, step: int) -> None:
        order = list(self._order)
        start = order.index(slug)
        order[start], order[start + step] = order[start + step], order[start]
        self._set_order(order)

    # ----- showing -----

    def _hosts(self) -> tuple[ModelHost, ...]:
        return self._details.hosts if self._details is not None else ()

    def _host(self, slug: str) -> ModelHost | None:
        return next((host for host in self._hosts() if host.slug == slug), None)

    def _name(self, slug: str) -> str:
        host = self._host(slug)
        return host.name if host is not None else _KNOWN_NAMES.get(slug, slug)

    def _names(self, slugs: list[str]) -> str:
        return tr("settings.api.list_separator").join(self._name(slug) for slug in slugs)

    def _show_rows(self) -> None:
        for row in self._rows:
            self._form.setRowVisible(
                row, self._visible and (row is not self.table_box or self._table_open)
            )
        self.table_button.setText(
            tr("settings.api.served.hide" if self._table_open else "settings.api.served.choose")
        )

    def _refresh(self) -> None:
        self._show_rows()
        self._refresh_modes()
        self._refresh_card()
        self._refresh_order()
        self._refresh_note()
        self._refresh_table()

    def _refresh_modes(self) -> None:
        self.mode_combo.clear()
        if self._recommended() is not None:
            self.mode_combo.addItem(tr("settings.api.served.recommended"), RECOMMENDED)
        self.mode_combo.addItem(tr("settings.api.served.own"), OWN_LIST)
        self.mode_combo.addItem(tr("settings.api.served.automatic"), AUTOMATIC)
        self.mode_combo.setCurrentIndex(max(0, self.mode_combo.findData(self._mode)))

    def _set_card_message(self, message: str, *, retry: bool = False) -> None:
        self.name_label.setText(message)
        self.name_label.setStyleSheet(f"color: {MUTED}; font-size: 12px;")
        self.retry_button.setVisible(retry)
        for label in (self.released_label, self.abilities_label, self.cost_label):
            label.clear()
            label.hide()

    def _refresh_card(self) -> None:
        details = self._details
        if details is None:
            return
        self.retry_button.hide()
        self.name_label.setStyleSheet(f"color: {TEXT}; font-size: 13px; font-weight: 600;")
        released = ""
        if details.released is not None:
            language = (
                QLocale.Language.Chinese if ui_language().startswith("zh")
                else QLocale.Language.English
            )
            released = tr("settings.api.card.released", date=QLocale(language).toString(
                details.released, tr("settings.api.card.date_format")
            ))
        abilities = [tr(
            "settings.api.card.images" if details.reads_images else "settings.api.card.text_only"
        )]
        if details.thinks:
            abilities.append(tr(
                "settings.api.card.thinking_optional" if details.can_skip_thinking
                else "settings.api.card.thinking_always"
            ))
        elif details.thinks is not None:
            abilities.append(tr("settings.api.card.thinking_never"))
        for label, text in (
            (self.name_label, details.name),
            (self.released_label, released),
            (self.abilities_label, " · ".join(abilities)),
            (self.cost_label, self._cost_text()),
        ):
            label.setText(text)
            label.setVisible(bool(text))

    def _cost_text(self) -> str:
        def lookups(host: ModelHost) -> float:
            return host.cost_per_thousand(WORD_LOOKUP_TOKENS)

        chosen = [host for host in map(self._host, self._order) if host is not None]
        if chosen:
            first, dearest = chosen[0], max(chosen, key=lookups)
            text = tr(
                "settings.api.card.cost",
                lookups=money(lookups(first)),
                passages=money(first.cost_per_thousand(PASSAGE_TOKENS)),
                provider=first.name,
            )
            if money(lookups(dearest)) != money(lookups(first)):
                text += tr("settings.api.card.cost_up_to", highest=money(lookups(dearest)))
        else:
            costs = sorted(map(lookups, self._allowed_hosts()))
            if not costs:
                return ""
            lowest, highest = money(costs[0]), money(costs[-1])
            text = (
                tr("settings.api.card.cost_same", lookups=lowest) if lowest == highest
                else tr("settings.api.card.cost_range", lowest=lowest, highest=highest)
            )
        thinks = self._details is not None and self._details.thinks
        if thinks and not (self._thinking_off and self._details.can_skip_thinking):
            text += tr("settings.api.card.cost_thinking")
        return text

    def _allowed_hosts(self) -> tuple[ModelHost, ...]:
        if not self.private_checkbox.isChecked():
            return self._hosts()
        return tuple(host for host in self._hosts() if host.keeps_no_text)

    def _refresh_order(self) -> None:
        focused = self.order_box.focusWidget()
        focus_name = (
            focused.accessibleName() if focused is not None and focused.hasFocus() else ""
        )
        while self._order_rows.count():
            old = self._order_rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if not self._order:
            empty = _label(MUTED, 12, wraps=True)
            empty.setText(tr("settings.api.order.empty"))
            empty.setContentsMargins(0, 6, 0, 0)
            self._order_rows.addWidget(empty)
        for position, slug in enumerate(self._order):
            row = self._order_row(position, slug)
            self._order_rows.addWidget(row)
            # The layout would show it only later, too late to take the focus.
            row.show()
        self.fallback_checkbox.setVisible(bool(self._order))
        if focus_name:
            # The button just used was replaced; the same one of the new row
            # keeps the focus, so a provider can move several places.
            for position in range(self._order_rows.count()):
                row = self._order_rows.itemAt(position).widget()
                for button in row.findChildren(QPushButton):
                    if button.accessibleName() == focus_name and button.isEnabled():
                        button.setFocus()

    def _order_row(self, position: int, slug: str) -> QWidget:
        row = QWidget()
        row.setObjectName("orderRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(4)
        number = _label(MUTED, 12)
        number.setText(str(position + 1))
        number.setFixedWidth(18)
        name = self._name(slug)
        name_label = _label()
        name_label.setText(name)
        detail = _label(MUTED, 12)
        host = self._host(slug)
        if host is not None:
            detail.setText(tr(
                "settings.api.order.cost", cost=money(host.cost_per_thousand(WORD_LOOKUP_TOKENS))
            ))
        elif self._details is not None:
            detail.setStyleSheet(f"color: {WARNING}; font-size: 12px;")
            detail.setText(tr("settings.api.order.gone"))
        layout.addWidget(number)
        layout.addWidget(name_label, 1)
        layout.addWidget(detail)
        layout.addSpacing(6)
        last = len(self._order) - 1
        actions: tuple[tuple[str, str, bool, Callable[[], None]], ...] = (
            ("↑", "settings.api.order.up", position > 0, lambda: self._move(slug, -1)),
            ("↓", "settings.api.order.down", position < last, lambda: self._move(slug, 1)),
            ("×", "settings.api.order.remove", True, lambda: self._on_host_toggled(slug)),
        )
        for sign, key, enabled, action in actions:
            button = QPushButton(sign)
            button.setAutoDefault(False)
            button.setStyleSheet(_SMALL_BUTTON_STYLE)
            button.setEnabled(enabled)
            button.setAccessibleName(tr(key, provider=name))
            button.setToolTip(tr(key, provider=name))
            button.clicked.connect(lambda _checked=False, action=action: action())
            layout.addWidget(button)
        return row

    def _refresh_note(self) -> None:
        text, warning = self._note()
        self.note.setText(text)
        self.note.setStyleSheet(f"color: {WARNING if warning else MUTED}; font-size: 12px;")

    def _note(self) -> tuple[str, bool]:
        private = self.private_checkbox.isChecked()
        if private and self._hosts() and not self._allowed_hosts():
            return tr("settings.api.note.none_private"), True
        if self._message:
            return self._message, False
        if not self._order:
            return tr(
                "settings.api.note.automatic_private" if private
                else "settings.api.note.automatic"
            ), False
        keepers = [
            slug for slug in self._order
            if (host := self._host(slug)) is not None and not host.keeps_no_text
        ]
        if keepers:
            return tr("settings.api.note.keeps_text", providers=self._names(keepers)), True
        if self._allow_fallbacks:
            return tr(
                "settings.api.note.fallback_private" if private
                else "settings.api.note.fallback"
            ), False
        return tr("settings.api.note.no_fallback"), False

    def _refresh_table(self) -> None:
        if not self._table_open:
            return
        hosts = self._allowed_hosts()
        if hosts != self.table._hosts:
            self.table.set_hosts(hosts)
        self.table.set_ticked(tuple(self._order))
        self.table.setVisible(bool(hosts))
        if hosts:
            note = tr("settings.api.hosts.help")
        elif self._details is not None:
            note = tr("settings.api.hosts.none")
        else:
            note = tr("settings.api.hosts.not_loaded")
        self.table_note.setText(note)


__all__ = ["HostTable", "ModelProviders", "money"]
