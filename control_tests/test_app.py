"""
The whole page, run with Streamlit's own test tool.

There is no browser here. The script runs as it would for a visitor, and the
test reads what it put on the page. That takes about a second, so it suits
checks such as "this filter does not crash the page". Anything that depends on
how the page behaves on screen is tested with Playwright instead (see e2e/).
"""

import base64
import json
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from dashboard.data import save_budgets
from dashboard.filters import _ingest_upload
from tests.conftest import ROOT, make_csv


@pytest.fixture
def open_page(loaded_db, monkeypatch):
    """A function that opens the page on the sample database."""
    monkeypatch.setattr(sys, "argv", ["app.py", "--db", loaded_db])

    def _open() -> AppTest:
        st.cache_data.clear()
        page = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        assert not page.exception
        return page

    return _open


def multiselect(page: AppTest, label: str):
    return next(m for m in page.multiselect if m.label == label)


def budget_limits(page: AppTest) -> tuple[str, dict[str, float]]:
    """The title of the budget chart, and the limit it draws for each category."""
    figures = [json.loads(chart.proto.spec) for chart in page.get("plotly_chart")]
    figure = next(f for f in figures if "Budget" in f["layout"]["title"]["text"])
    trace = next(t for t in figure["data"] if t["name"] == "Budget Limit")
    # Plotly sends a column of numbers in a packed form
    limits = np.frombuffer(base64.b64decode(trace["x"]["bdata"]), trace["x"]["dtype"])
    return figure["layout"]["title"]["text"], dict(zip(trace["y"], limits.tolist()))


class TestNoSpending:
    """Defect 12: the page crashed when there was no spending to draw."""

    def test_selecting_only_income_does_not_crash(self, open_page):
        page = open_page()
        multiselect(page, "Categories").set_value(["Income"]).run()

        assert not page.exception
        assert "Showing 0 expense transactions" in page.caption[0].value

    def test_database_with_only_income_does_not_crash(self, open_page, loaded_db):
        conn = sqlite3.connect(loaded_db)
        conn.execute("DELETE FROM Transactions WHERE amount < 0")
        conn.commit()
        conn.close()

        open_page()  # fails if the page shows an error


@pytest.mark.parametrize(
    "search, rows",
    [
        ("(", 0),                # used to crash the page
        ("GOOGLE*YOUTUBE", 1),   # used to find nothing
        (".com", 1),             # used to match any character before "com"
    ],
)
def test_search_reads_symbols_as_plain_text(open_page, search, rows):
    """Defect 13: the search text was read as a pattern."""
    page = open_page()
    page.text_input(key="txn_log_search").set_value(search).run()

    assert not page.exception
    assert f"{rows} rows shown" in [c.value for c in page.caption]


def test_category_that_appears_after_saving_budgets_gets_a_row(open_page, loaded_db):
    """Defect 14: the budget table only listed the categories saved before."""
    save_budgets(loaded_db, pd.DataFrame({"category": ["Food & Drink"], "monthly_limit": [400.0]}))
    _ingest_upload(make_csv("2025-02-01,TEO HENG KTV,30.00,,MST"), loaded_db)

    table = open_page().dataframe[-1].value.set_index("category")["monthly_limit"]
    assert table["Food & Drink"] == 400.0
    assert table["Entertainment"] == 0.0


def test_budget_limit_covers_every_month_shown(open_page, loaded_db):
    """Defect 19: one month's limit was compared with several months of spending."""
    save_budgets(loaded_db, pd.DataFrame({"category": ["Food & Drink"], "monthly_limit": [400.0]}))
    _ingest_upload(make_csv("2025-02-01,FAIRPRICE,30.00,,POS"), loaded_db)
    page = open_page()

    title, limits = budget_limits(page)
    assert title == "Budget vs Actual Spend over 2 months (SGD)"
    assert limits["Food & Drink"] == 800.0

    multiselect(page, "Month(s)").set_value(["2025-02"]).run()
    title, limits = budget_limits(page)
    assert title == "Budget vs Actual Spend (SGD)"
    assert limits["Food & Drink"] == 400.0
