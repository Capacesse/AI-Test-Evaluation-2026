"""
One test for each later bug (defects 12 to 20). Like test_known_bugs.py, these
only prove that the broken copies are broken. Claude never sees them.
"""

import io
import json
import sys
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from playwright.sync_api import expect
from streamlit.testing.v1 import AppTest

from core.bootstrap import CODES_TXT, ensure_database
from core.categoriser import categorise
from core.transformer import extract, transform
from dashboard.data import load_all_transactions, save_budgets
from dashboard.filters import _ingest_upload
from transaction_codes_loader import parse_codes_file

APP = Path(__file__).resolve().parent.parent / "app.py"
HEADER = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code\n"


@pytest.fixture
def db(tmp_path) -> str:
    path = str(tmp_path / "finance.db")
    ensure_database(path)
    return path


@pytest.fixture
def open_page(db, monkeypatch):
    """Runs the page without a browser, using Streamlit's own test tool."""
    monkeypatch.setattr(sys, "argv", ["app.py", "--db", db])

    def _open() -> AppTest:
        st.cache_data.clear()
        page = AppTest.from_file(str(APP), default_timeout=30).run()
        assert not page.exception
        return page

    return _open


def add(db: str, *rows: str) -> None:
    _ingest_upload(io.StringIO(HEADER + "\n".join(rows) + "\n"), db)


def test_l1_selection_without_spending_shows_a_page(open_page):
    page = open_page()
    next(m for m in page.multiselect if m.label == "Categories").set_value(["Income"]).run()
    assert not page.exception


def test_l2_search_reads_symbols_as_plain_text(open_page):
    page = open_page()
    page.text_input(key="txn_log_search").set_value("(").run()
    assert not page.exception


def test_l3_new_category_gets_a_budget_row(open_page, db):
    save_budgets(db, pd.DataFrame({"category": ["Food & Drink"], "monthly_limit": [400.0]}))
    add(db, "2025-02-01,TEO HENG KTV,30.00,,MST")
    assert "Entertainment" in open_page().dataframe[-1].value["category"].tolist()


def test_l4_last_uncategorised_merchant_keeps_the_log_open(page, app_url):
    page.goto(app_url)
    expect(page.get_by_text("Total Spent")).to_be_visible(timeout=30_000)
    statement = HEADER + "2025-02-06,ZYXW TRADING,12.00,,\n"
    page.locator('input[type="file"]').first.set_input_files(
        files=[{"name": "one.csv", "mimeType": "text/csv", "buffer": statement.encode()}]
    )
    page.get_by_role("button", name="Process New Transactions").click()
    expect(page.get_by_text("1 uncategorised transactions")).to_be_visible(timeout=15_000)

    # The new transaction is in the first row. Reach its category by keyboard.
    log = page.get_by_test_id("stExpander").filter(has_text="Full Transaction Log")
    log.locator("summary").click()
    grid = log.get_by_test_id("stDataFrame")
    expect(grid.get_by_test_id("glide-cell-3-0")).to_have_text("ZYXW TRADING", timeout=15_000)
    grid.scroll_into_view_if_needed()
    grid.locator(".dvn-scroller").click(position={"x": 30, "y": 53})
    for _ in range(4):
        page.keyboard.press("ArrowRight")
    expect(grid.get_by_test_id("glide-cell-4-0")).to_have_attribute("aria-selected", "true")
    page.keyboard.press("Enter")
    page.keyboard.type("Shopping")
    page.get_by_role("option", name="Shopping", exact=True).click()
    page.get_by_role("button", name="Save Category Updates").click()

    saved = page.get_by_text("Categories successfully updated")
    expect(saved).to_be_visible(timeout=15_000)
    page.wait_for_timeout(2_000)
    expect(saved).to_be_visible(timeout=1_000)


def test_l5_year_first_dates_are_read_as_written():
    df = transform(extract(io.StringIO(HEADER + "2025/01/05,FAIRPRICE,1.00,,POS\n")))
    assert df["transaction_date"].tolist() == ["2025-01-05"]


def test_l6_grab_food_is_food():
    row = "2025-01-05,GRAB*FOOD SI SGP 05JAN 5264-7110-0000-0000 000000,9.00,,MST\n"
    df = transform(extract(io.StringIO(HEADER + row)))
    assert df["merchant_name"].tolist() == ["GRAB FOOD"]
    assert categorise("MST", "GRAB*FOOD", -9.0, {}) == "Food & Drink"


def test_l7_codes_listed_together_are_each_recognised():
    codes = parse_codes_file(str(CODES_TXT))
    assert codes["ACO"] == codes["ACOE"] == "Cashier's Order Equivalent"


def test_l8_budget_covers_every_month_shown(open_page, db):
    add(db, "2025-02-01,FAIRPRICE,30.00,,POS")
    charts = [json.loads(chart.proto.spec) for chart in open_page().get("plotly_chart")]
    titles = [chart["layout"]["title"]["text"] for chart in charts if "title" in chart["layout"]]
    assert "Budget vs Actual Spend over 2 months (SGD)" in titles


def test_l9_direction_decides_the_category_of_each_transfer(db):
    add(db, "2025-02-01,ALEX TAN,,20.00,ICT", "2025-02-02,ALEX TAN,50.00,,ICT")
    st.cache_data.clear()
    df = load_all_transactions(db)
    alex = df[df["merchant"] == "ALEX TAN"].set_index("amount")["category"].to_dict()
    assert alex == {20.0: "Income", -50.0: "PayNow & FAST"}
