"""What the running dashboard shows: totals, charts, filters, search and export."""

import csv
import io

import pytest
from playwright.sync_api import expect

from helpers import create_database, create_ledger, import_statement, statement
from ui import AMOUNT, DATE, DESCRIPTION, MERCHANT, SLOW, Dashboard, eventually

CHARTS = [
    "category_chart", "budget_chart", "share_chart", "income_chart", "daily_chart", "merchants_chart",
    "cumulative_chart",
]
SPENT = {"Food & Drink": 74.5, "Transport": 32.5, "Uncategorised": 12.25, "Subscriptions": 10}


@pytest.fixture
def dashboard(page, app_url, tmp_path):
    """The dashboard, open on the two-month ledger from helpers.py."""
    create_ledger(tmp_path / "finance.db")
    return Dashboard(page, app_url).open()


# Opening the dashboard -------------------------------------------------------------------

def test_a_first_visit_shows_the_sample_statement(page, app_url):
    app = Dashboard(page, app_url).open()
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    app.assert_no_crash()
    assert app.totals() == {"Total Spent": "SGD 548.45", "Total Income": "SGD 3,501.20", "Net Flow": "SGD 2,952.75"}
    assert app.metric("Unique Merchants") == "9"
    assert app.options_chosen("Month(s)") == ["2025-01"]
    app.expect_bars("category_chart", {
        "Utilities": 145, "Food & Drink": 67.7, "Transport": 32.7, "Subscriptions": 29.95, "Health & Wellness": 23.1,
    })
    for key in CHARTS:
        assert app.bars(key), f"{key} is empty"
    expect(page.get_by_text("All transactions are categorised")).to_be_visible()
    assert set(app.budgets()) == {"Food & Drink", "Utilities", "Subscriptions", "Health & Wellness", "Transport"}


def test_a_database_with_no_transactions_is_explained(page, app_url, tmp_path):
    create_database(tmp_path / "finance.db")
    page.goto(app_url)
    expect(page.get_by_text("has no transactions")).to_be_visible(timeout=SLOW)
    Dashboard(page, app_url).assert_no_crash()


# Totals and charts --------------------------------------------------------------------------

def test_the_totals_and_the_seven_charts(dashboard):
    app = dashboard
    app.assert_no_crash()
    assert app.totals() == {"Total Spent": "SGD 339.25", "Total Income": "SGD 3,025.00", "Net Flow": "SGD 2,685.75"}
    assert app.metric("Unique Merchants") == "4"

    app.expect_bars("category_chart", SPENT)
    assert app.bars("share_chart") == pytest.approx(
        {"Food & Drink": 57.6, "Transport": 25.1, "Uncategorised": 9.5, "Subscriptions": 7.7}, abs=0.06)
    assert app.chart("income_chart") == {
        "Income": {"2025-01": 3000, "2025-02": 25}, "Spend": {"2025-01": 160, "2025-02": 179.25},
    }
    assert app.chart("daily_chart") == {
        "Food & Drink": {5: 30, 7: 44.5}, "Transport": {5: 25.5, 12: 7},
        "Subscriptions": {3: 10}, "Uncategorised": {12: 12.25},
    }
    assert app.chart("merchants_chart") == {
        "Food & Drink": {"FAIRPRICE": 74.5}, "Transport": {"GRAB": 32.5},
        "Uncategorised": {"ZZYZX TRADING": 12.25}, "Subscriptions": {"SPOTIFY": 10},
    }
    assert app.bars("cumulative_chart") == {
        "2025-01-03": 10, "2025-01-05": 60, "2025-02-05": 65.5, "2025-02-07": 110, "2025-02-12": 129.25,
    }
    assert app.chart("budget_chart") == {"Actual Spend": SPENT, "Budget Limit": dict.fromkeys(SPENT, 0)}

    titles = [app.chart_title(key) for key in CHARTS]
    for title, word in zip(titles, ["Category", "Budget", "Share", "Income", "Daily", "Merchants", "Running"]):
        assert word in title


# Filters ----------------------------------------------------------------------------------------

def test_the_month_filter_applies_to_everything(dashboard):
    app = dashboard
    app.open_log()
    app.remove_option("2025-02")
    app.expect_metric("Total Spent", "SGD 160.00")
    assert app.totals() == {"Total Spent": "SGD 160.00", "Total Income": "SGD 3,000.00", "Net Flow": "SGD 2,840.00"}
    assert app.metric("Unique Merchants") == "3"
    january = {"Food & Drink": 30, "Transport": 20, "Subscriptions": 10}
    app.expect_bars("category_chart", january)
    assert app.bars("share_chart") == {"Food & Drink": 50, "Transport": 33.3, "Subscriptions": 16.7}
    assert app.chart("budget_chart")["Actual Spend"] == january
    assert app.chart("income_chart") == {"Income": {"2025-01": 3000}, "Spend": {"2025-01": 160}}
    assert app.bars("daily_chart") == {3: 10, 5: 50}
    assert app.bars("merchants_chart") == {"FAIRPRICE": 30, "GRAB": 20, "SPOTIFY": 10}
    assert app.bars("cumulative_chart") == {"2025-01-03": 10, "2025-01-05": 60}
    eventually(lambda: [d for (d,) in app.log(DATE)], ["2025-01-10", "2025-01-05", "2025-01-05", "2025-01-03"])

    # The other month: more was spent than earned.
    app.add_option("Month(s)", "2025-02")
    app.remove_option("2025-01")
    app.expect_metric("Total Spent", "SGD 179.25")
    assert app.totals() == {"Total Spent": "SGD 179.25", "Total Income": "SGD 25.00", "Net Flow": "SGD -154.25"}
    app.expect_bars("category_chart", {"Food & Drink": 44.5, "Transport": 12.5, "Uncategorised": 12.25})


def test_the_category_filter_applies_to_the_spending_views(dashboard):
    app = dashboard
    app.open_log()
    app.remove_option("Food & Drink", "Uncategorised")
    app.expect_bars("category_chart", {"Transport": 32.5, "Subscriptions": 10})
    assert app.bars("merchants_chart") == {"GRAB": 32.5, "SPOTIFY": 10}
    assert app.bars("daily_chart") == {3: 10, 5: 25.5, 12: 7}
    assert app.bars("cumulative_chart")["2025-02-12"] == 42.5
    assert app.metric("Unique Merchants") == "2"
    assert "FAIRPRICE" not in [m for (m,) in app.log(MERCHANT)]
    # The totals are for the selected months, whatever the category filter says.
    assert app.totals() == {"Total Spent": "SGD 339.25", "Total Income": "SGD 3,025.00", "Net Flow": "SGD 2,685.75"}

    # With no spending category left, the charts say so.
    app.remove_option("Transport", "Subscriptions")
    expect(app.page.get_by_text("No expense data for selected filters.").first).to_be_visible(timeout=SLOW)
    assert app.metric("Unique Merchants") == "0"
    app.assert_no_crash()


def test_transfers_and_income_are_hidden_until_switched_on(dashboard):
    app = dashboard
    app.open_log()
    assert "25" not in [a for (a,) in app.log(AMOUNT)]
    app.switch("Include Transfers / PayNow")
    app.expect_bars("category_chart", {
        **SPENT, "Cash Withdrawals": 100, "PayNow & FAST": 60, "Transfers": 50,
    })
    assert app.bars("merchants_chart")["ATM CASH WITHDRAWAL"] == 100
    app.switch("Include Income & Credits")
    eventually(lambda: "25" in [a for (a,) in app.log(AMOUNT)], True)
    assert "Income" not in app.bars("category_chart")   # money in is never spending
    app.switch("Include Transfers / PayNow")
    app.expect_bars("category_chart", SPENT)


# Uncategorised transactions -------------------------------------------------------------------------

def test_uncategorised_merchants_are_listed(page, app_url, tmp_path):
    create_ledger(tmp_path / "finance.db")
    import_statement(tmp_path / "finance.db", statement(
        ("13/02/2025", "ZZYZX TRADING", "7.75", "", ""), ("14/02/2025", "QWERTY", "", "5.00", ""),
    ))
    app = Dashboard(page, app_url).open()
    alert = " ".join(app.alerts())
    assert "3 uncategorised transactions" in alert
    assert "SGD -15.00" in alert
    table = page.locator('[data-testid="stDataFrame"]').filter(has_text="Total_SGD").first
    cells = table.locator("td").all_text_contents()
    assert cells == ["ZZYZX TRADING", "2", "-20", "QWERTY", "1", "5"]


# The transaction log ------------------------------------------------------------------------------------

def test_the_log_lists_the_newest_transactions_first(dashboard):
    app = dashboard.open_log()
    rows = app.log()
    assert len(rows) == 10
    assert [r[DATE] for r in rows] == sorted((r[DATE] for r in rows), reverse=True)
    assert rows[-1] == ["2025-01-03", "-10", "MST", "SPOTIFY", "Subscriptions",
                        "SPOTIFY SI SGP 03JAN 5264-7110-0000-0000"]


def test_searching_the_log(page, app_url, tmp_path):
    create_ledger(tmp_path / "finance.db", statement(
        ("01/01/2025", "KFC (JURONG)", "1", "", "POS"),
        ("02/01/2025", "A+ STUDIO", "2", "", "POS"),
        ("03/01/2025", "BOOKS.COM", "3", "", "POS"),
        ("04/01/2025", "BOOKSXCOM", "4", "", "POS"),
        ("05/01/2025", "CAFÉ [EAST]", "5", "", "POS"),
        ("06/01/2025", "FAIRPRICE XTRA JURONG SI SGP 06JAN 5264-7110-0000-0000", "6", "", "POS"),
        ("07/01/2025", "O'BRIEN", "7", "", "POS"),
    ))
    app = Dashboard(page, app_url).open().open_log()
    # Each search finds something else than the one before it, so that no old result can pass.
    for text, amounts in {
        "kfc": ["-1"],
        "JURONG": ["-6", "-1"],
        "Kfc": ["-1"],
        "xtra jurong": ["-6"],        # only in the description
        "(": ["-1"],
        "BOOKS.COM": ["-3"],          # a dot is a dot
        "+": ["-2"],
        "[": ["-5"],
        "\\": [],
        "café": ["-5"],
        "KFC|A+": [],
        "o'brien": ["-7"],
        "' OR '1'='1": [],
        "": ["-7", "-6", "-5", "-4", "-3", "-2", "-1"],
    }.items():
        app.search(text)
        expect(page.get_by_text(f"{len(amounts)} rows shown"), f"search for {text!r}").to_be_visible()
        if amounts:   # an empty table draws one blank row
            eventually(lambda: [a for (a,) in app.log(AMOUNT)], amounts)
        app.assert_no_crash()


def test_the_export_holds_what_the_log_shows(dashboard):
    app = dashboard.open_log()
    app.remove_option("2025-01")
    app.search("grab")
    eventually(lambda: len(app.log()), 2)
    rows = list(csv.reader(io.StringIO(app.export())))
    assert rows == [
        ["Date", "Amount (SGD)", "Code", "Merchant", "Category", "Description"],
        ["2025-02-12", "-7.0", "", "GRAB", "Transport", "GRAB* GPC-333333333333 SI SGP 12FEB 5264-7110-0000-0000"],
        ["2025-02-05", "-5.5", "", "GRAB", "Transport", "GRAB* GPC-222222222222 SI SGP 05FEB 5264-7110-0000-0000"],
    ]


def test_a_long_log_is_complete(page, app_url, tmp_path):
    days = [(f"{d:02}/{m:02}/2025", f"SHOP {m}-{d}-{n}", str(n + 1), "", "POS")
            for m in range(1, 13) for d in range(1, 29) for n in range(4)]
    create_ledger(tmp_path / "finance.db", statement(*days))
    app = Dashboard(page, app_url).open().open_log()
    expect(page.get_by_text("1,344 rows shown")).to_be_visible()
    rows = list(csv.DictReader(io.StringIO(app.export())))
    assert {r["Description"] for r in rows} == {d[1] for d in days}
    assert len(rows) == 1344
    dates = [r["Date"] for r in rows]
    assert dates == sorted(dates, reverse=True)
    assert app.log(DATE)[0] == ["2025-12-28"]
    assert len(app.bars("merchants_chart")) == 12
    assert "12 months selected" in app.text()


# Other devices ----------------------------------------------------------------------------------------------

def test_dates_do_not_shift_in_other_time_zones(browser, app_url, tmp_path):
    create_ledger(tmp_path / "finance.db", statement(
        ("01/02/2025", "FIRST", "1", "", "POS"), ("28/02/2025", "LAST", "2", "", "POS"),
    ))
    for timezone in ("Pacific/Honolulu", "Pacific/Kiritimati"):   # the last and the first to see a new day
        context = browser.new_context(viewport={"width": 1400, "height": 1000}, timezone_id=timezone)
        try:
            app = Dashboard(context.new_page(), app_url).open().open_log()
            assert app.log(DATE, DESCRIPTION) == [["2025-02-28", "LAST"], ["2025-02-01", "FIRST"]], timezone
            assert app.bars("cumulative_chart") == {"2025-02-01": 1, "2025-02-28": 3}, timezone
            assert app.bars("daily_chart") == {1: 1, 28: 2}, timezone
        finally:
            context.close()


def test_the_dashboard_fits_a_phone(browser, app_url, tmp_path):
    create_ledger(tmp_path / "finance.db")
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        app = Dashboard(context.new_page(), app_url).open()
        app.assert_no_crash()
        assert app.metric("Total Spent") == "SGD 339.25"
        app.expect_bars("category_chart", SPENT)
        assert app.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    finally:
        context.close()
