from __future__ import annotations

from datetime import date

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QFormLayout, QLabel, QPushButton, QScrollArea, QWidget

from api_providers import (
    DEFAULT_API_MODEL,
    ProviderRouting,
    RECOMMENDED_ROUTING,
)
from openrouter_catalog import ModelDetails, ModelHost
from ui_model_providers import AUTOMATIC, OWN_LIST, RECOMMENDED, ModelProviders, money

RECOMMENDED_ORDER = ("morph/fp8", "particle-ai/us", "deepinfra/fp8")
HOSTS = (
    ModelHost("morph/fp8", "Morph", 0.12, 0.27, keeps_no_text=True,
              first_text_seconds=0.42, tokens_per_second=205),
    ModelHost("particle-ai/us", "Particle AI", 0.09, 0.30, keeps_no_text=True,
              first_text_seconds=0.17, tokens_per_second=184),
    ModelHost("deepinfra/fp8", "DeepInfra", 0.098, 0.294, keeps_no_text=True),
    ModelHost("cheap/fp4", "Cheap", 0.03, 0.15, keeps_no_text=True),
    ModelHost("keeper", "Keeper", 0.015, 0.06, discount=0.9,
              first_text_seconds=1.02, tokens_per_second=112),
)


def details(model=DEFAULT_API_MODEL, hosts=HOSTS, **values):
    return ModelDetails(**{
        "model": model, "name": "Flash 1214", "released": date(2026, 12, 14),
        "reads_images": True, "thinks": True, "can_skip_thinking": True, "hosts": hosts,
        **values,
    })


@pytest.fixture
def page(qapp):
    page = QWidget()
    page.resize(700, 900)
    yield page
    page.close()
    page.deleteLater()
    qapp.processEvents()


@pytest.fixture
def providers(page, qapp):
    providers = ModelProviders(QFormLayout(page), page)
    providers.show_model(DEFAULT_API_MODEL, RECOMMENDED_ROUTING[DEFAULT_API_MODEL])
    providers.show_details(details())
    page.show()
    providers.open_table()
    qapp.processEvents()
    return providers


def button(providers, name):
    found = [
        candidate for candidate in providers.order_box.findChildren(QPushButton)
        # Rows replaced a moment ago are hidden until Qt deletes them.
        if candidate.accessibleName() == name and candidate.isVisibleTo(providers.order_box)
    ]
    assert len(found) == 1, name
    return found[0]


def click_row(providers, slug):
    table = providers.table
    row = table.hosts().index(slug)
    # Anywhere in the row counts, not only its box.
    area = table.visualRect(table.model().index(row, 2))
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=area.center())


def choose(providers, mode):
    combo = providers.mode_combo
    index = combo.findData(mode)
    assert index >= 0
    combo.setCurrentIndex(index)
    combo.activated.emit(index)


def test_several_providers_can_be_ticked_and_join_the_end_of_the_list(providers):
    click_row(providers, "cheap/fp4")

    assert providers.routing() == ProviderRouting(
        (*RECOMMENDED_ORDER, "cheap/fp4"), True, True
    )
    assert providers.mode_combo.currentData() == OWN_LIST

    click_row(providers, "particle-ai/us")
    assert providers.routing().order == ("morph/fp8", "deepinfra/fp8", "cheap/fp4")


def test_a_click_on_the_box_itself_counts_once(providers):
    table = providers.table
    area = table.visualRect(table.model().index(table.hosts().index("cheap/fp4"), 0))
    QTest.mouseClick(
        table.viewport(), Qt.MouseButton.LeftButton,
        pos=area.topLeft() + type(area.topLeft())(14, area.height() // 2),
    )

    assert providers.routing().order[-1] == "cheap/fp4"


def test_space_ticks_the_current_row(providers):
    table = providers.table
    table.setFocus()
    table.setCurrentCell(table.hosts().index("cheap/fp4"), 0)

    QTest.keyClick(table, Qt.Key.Key_Space)
    assert providers.routing().order[-1] == "cheap/fp4"
    QTest.keyClick(table, Qt.Key.Key_Space)
    assert providers.routing().order == RECOMMENDED_ORDER


def test_arrows_change_the_order_and_keep_the_focus(providers, qapp):
    assert not button(providers, "Move Morph up").isEnabled()
    assert not button(providers, "Move DeepInfra down").isEnabled()

    button(providers, "Move Morph down").setFocus()
    QTest.keyClick(button(providers, "Move Morph down"), Qt.Key.Key_Space)

    assert providers.routing().order == ("particle-ai/us", "morph/fp8", "deepinfra/fp8")
    assert providers.mode_combo.currentData() == OWN_LIST
    # The same provider can move on without finding its button again.
    assert button(providers, "Move Morph down").hasFocus()
    button(providers, "Move Morph up").click()
    assert providers.mode_combo.currentData() == RECOMMENDED


def test_removing_the_last_provider_leaves_the_choice_to_openrouter(providers):
    for name in ("Morph", "Particle AI", "DeepInfra"):
        button(providers, f"Remove {name}").click()

    assert providers.routing() == ProviderRouting(zdr=True)
    assert providers.mode_combo.currentData() == AUTOMATIC
    assert providers.fallback_checkbox.isHidden()
    assert "Only providers that don't keep your text" in providers.note.text()


def test_the_presets(providers):
    choose(providers, AUTOMATIC)
    assert providers.routing().order == ()

    providers.open_table(False)
    choose(providers, OWN_LIST)
    # Ready for ticking, with the list still empty.
    assert providers.mode_combo.currentData() == OWN_LIST
    assert not providers.table_box.isHidden()
    assert "Tick providers" in providers.note.text()

    providers.private_checkbox.setChecked(False)
    choose(providers, RECOMMENDED)
    assert providers.routing() == RECOMMENDED_ROUTING[DEFAULT_API_MODEL]
    assert providers.private_checkbox.isChecked()


def test_without_others_the_list_is_all_there_is(providers):
    assert "won't keep your text either" in providers.note.text()

    providers.fallback_checkbox.click()

    assert providers.routing() == ProviderRouting(RECOMMENDED_ORDER, False, True)
    assert "stops with an error" in providers.note.text()


def test_providers_that_may_keep_text_show_only_when_asked_for(providers):
    assert "keeper" not in providers.table.hosts()

    providers.private_checkbox.click()
    assert "keeper" in providers.table.hosts()
    click_row(providers, "keeper")
    assert providers.routing() == ProviderRouting((*RECOMMENDED_ORDER, "keeper"), True, False)
    assert providers.note.text() == "May keep the text you translate: Keeper."

    # Asking for private ones again drops it, and says so.
    providers.private_checkbox.click()
    assert providers.routing() == ProviderRouting(RECOMMENDED_ORDER, True, True)
    assert "Removed" in providers.note.text() and "Keeper" in providers.note.text()


def test_a_model_no_private_provider_serves_is_warned_about(providers):
    providers.show_model("some/model", ProviderRouting(zdr=True))
    providers.show_details(details("some/model", hosts=HOSTS[-1:]))

    assert "every request would fail" in providers.note.text()
    providers.private_checkbox.click()
    assert "every request would fail" not in providers.note.text()


def test_headings_sort_and_unknown_speeds_come_last(providers):
    table = providers.table
    header = table.horizontalHeader()

    assert table.hosts()[0] == "cheap/fp4"  # Cheapest lookups first.
    header.sectionClicked.emit(0)
    assert table.hosts() == ["cheap/fp4", "deepinfra/fp8", "morph/fp8", "particle-ai/us"]
    header.sectionClicked.emit(0)
    assert table.hosts()[0] == "particle-ai/us"
    header.sectionClicked.emit(4)
    assert table.hosts() == ["particle-ai/us", "morph/fp8", "cheap/fp4", "deepinfra/fp8"]
    header.sectionClicked.emit(5)
    assert table.hosts()[:2] == ["morph/fp8", "particle-ai/us"]
    # Ticks stay with their providers.
    ticked = [
        table.item(row, 0).checkState() == Qt.CheckState.Checked
        for row in range(table.rowCount())
    ]
    assert ticked == [slug in RECOMMENDED_ORDER for slug in table.hosts()]


def test_speed_columns_need_a_key(providers):
    table = providers.table
    assert not any(table.isColumnHidden(column) for column in table.SPEED_COLUMNS)

    providers.show_details(details(hosts=(HOSTS[2], HOSTS[3])))

    assert all(table.isColumnHidden(column) for column in table.SPEED_COLUMNS)


def test_the_card_describes_the_model(providers):
    assert providers.name_label.text() == "Flash 1214"
    assert providers.released_label.text() == "Released 14 Dec 2026"
    assert providers.abilities_label.text() == "Reads images · Thinking can be turned off"
    assert providers.cost_label.text() == (
        "About $0.14 per 1,000 word lookups and $0.04 per 1,000 short passages with Morph."
    )

    providers.set_thinking_off(False)
    assert providers.cost_label.text().endswith("Thinking costs extra.")


def test_the_estimate_names_the_dearest_of_the_list(providers):
    dear = ModelHost("dear", "Dear", 1.0, 2.0, keeps_no_text=True)
    providers.show_details(details(hosts=(*HOSTS, dear)))
    click_row(providers, "dear")

    assert "up to $1.08 if another provider" in providers.cost_label.text()


def test_automatic_shows_the_range_of_the_providers_allowed(providers):
    choose(providers, AUTOMATIC)
    assert "$0.06 to $0.14" in providers.cost_label.text()

    providers.private_checkbox.click()
    assert "$0.03 to $0.14" in providers.cost_label.text()


def test_a_provider_that_left_is_marked(providers):
    providers.show_details(details(hosts=HOSTS[1:]))

    row = button(providers, "Remove Morph").parentWidget()
    assert "Not offered now" in [label.text() for label in row.findChildren(QLabel)]


def test_names_are_readable_before_the_details_arrive(providers):
    providers.show_model(DEFAULT_API_MODEL, RECOMMENDED_ROUTING[DEFAULT_API_MODEL])

    button(providers, "Remove Particle AI")
    assert "Loading" in providers.name_label.text()
    assert providers.routing() == RECOMMENDED_ROUTING[DEFAULT_API_MODEL]


def test_failures_keep_the_choice_and_offer_another_try(providers):
    retries = []
    providers.retry_requested.connect(lambda: retries.append(True))

    providers.show_failure(unknown_model=False)
    assert not providers.retry_button.isHidden()
    providers.retry_button.click()
    assert retries == [True]
    assert providers.routing() == RECOMMENDED_ROUTING[DEFAULT_API_MODEL]

    providers.show_failure(unknown_model=True)
    assert providers.retry_button.isHidden()
    assert "no model" in providers.name_label.text()


def test_text_from_the_network_is_never_markup(providers):
    providers.show_details(details(name="<b>Bold</b>"))

    assert providers.name_label.textFormat() == Qt.TextFormat.PlainText
    assert providers.name_label.text() == "<b>Bold</b>"


def test_hidden_for_other_services_and_then_chooses_nothing(providers):
    providers.set_visible(False)

    assert providers.routing() == ProviderRouting()
    assert providers.card.isHidden() and providers.table_box.isHidden()


def test_wrapped_lines_never_overlap_what_follows(qapp, wait_until):
    # In a page that scrolls, as in Settings.
    area = QScrollArea()
    area.setWidgetResizable(True)
    page = QWidget()
    area.setWidget(page)
    providers = ModelProviders(QFormLayout(page), page)
    providers.show_model(DEFAULT_API_MODEL, RECOMMENDED_ROUTING[DEFAULT_API_MODEL])
    providers.show_details(details())
    area.resize(700, 900)
    area.show()
    providers.open_table()
    qapp.processEvents()

    def in_place():
        for box in (providers.card, providers.order_box, providers.table_box):
            shown = sorted(
                (child.geometry() for child in box.children()
                 if isinstance(child, QWidget) and child.isVisible()),
                key=lambda area: area.top(),
            )
            if shown[-1].bottom() > box.height() or any(
                above.intersects(below) and above.top() != below.top()
                for above, below in zip(shown, shown[1:])
            ):
                return False
        return True

    try:
        area.resize(460, 900)
        providers.show_details(details(name="A model name long enough to wrap " * 3))
        wait_until(lambda: providers.name_label.height() > 40 and in_place())
        # Short again, it gives the space back.
        providers.show_details(details())
        wait_until(lambda: providers.name_label.height() < 40 and in_place())
    finally:
        area.close()
        area.deleteLater()
        qapp.processEvents()


@pytest.mark.parametrize(
    ("amount", "text"),
    [(0, "$0"), (0.004, "$0.01"), (0.137, "$0.14"), (8.24, "$8.24"), (1234.5, "$1,234.50")],
)
def test_money(amount, text):
    assert money(amount) == text
