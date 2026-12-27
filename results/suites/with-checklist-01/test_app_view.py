"""The running dashboard: first visit, the top row, charts, filters and different screens."""

import csv
import sqlite3
import urllib.request

import pytest
from playwright.sync_api import expect

from helpers import (
    PROJECT,
    SAMPLE_CSV,
    WAIT,
    Dashboard,
    build_database,
    count_transactions,
    eventually,
)

ROWS = [
    "05/01/2025,FAIRPRICE XTRA JURONG SI SGP 05JAN 5264-7110-0000-0000,40.00,,POS",
    "06/01/2025,GRAB* GPC-000000000000 SI SGP 06JAN 5264-7110-0000-0000,10.00,,",
    "07/01/2025,ACME PAYROLL,,3000.00,IBG",
    "08/01/2025,ATM BUGIS,100.00,,AWL",
    "05/02/2025,FAIRPRICE XTRA BISHAN,60.00,,POS",
    "10/02/2025,JOHN TAN,25.00,,ICT",
    "11/02/2025,JOHN TAN,,5.00,ICT",
    "12/02/2025,MYSTERY SHOP,7.50,,",
]


@pytest.fixture
def dashboard(page, app_url, tmp_path) -> Dashboard:
    build_database(tmp_path / "finance.db", *ROWS)
    return Dashboard(page, app_url).open()


# ── First visit ──────────────────────────────────────────────────────────────

def test_the_first_visit_shows_the_sample_statement(page, app_url, tmp_path):
    with open(SAMPLE_CSV, encoding="utf-8-sig", newline="") as f:
        sample = list(csv.DictReader(f))
    spent = sum(float(r["Withdrawal Amount"] or 0) for r in sample)
    income = sum(float(r["Deposit Amount"] or 0) for r in sample)

    dashboard = Dashboard(page, app_url).open()
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    dashboard.expect_kpis(
        spent=f"SGD {spent:,.2f}", income=f"SGD {income:,.2f}", net=f"SGD {income - spent:,.2f}"
    )
    assert count_transactions(tmp_path / "finance.db") == len(sample)
    dashboard.assert_no_crash()

    dashboard.reload()
    assert count_transactions(tmp_path / "finance.db") == len(sample)


def test_a_database_with_no_transactions_explains_what_to_do(page, app_url, tmp_path):
    from core.loader import initialise_schema

    conn = sqlite3.connect(tmp_path / "finance.db")
    initialise_schema(conn)
    conn.commit()
    conn.close()

    page.goto(app_url)
    expect(page.get_by_test_id("stAlert")).to_contain_text("has no transactions", timeout=WAIT)
    expect(page.get_by_test_id("stException")).to_have_count(0)


# ── Top row and charts ───────────────────────────────────────────────────────

def test_the_top_row_covers_all_months(dashboard):
    dashboard.expect_kpis(spent="SGD 242.50", income="SGD 3,005.00", net="SGD 2,762.50", merchants="3")
    expect(dashboard.main.get_by_text("Showing 4 expense transactions · 2025-01, 2025-02")).to_be_visible()


def test_spending_more_than_comes_in_shows_a_negative_net_flow(page, app_url, tmp_path):
    build_database(tmp_path / "finance.db", "05/01/2025,KOPI,1500.00,,POS", "06/01/2025,ACME PAYROLL,,200.00,IBG")
    dashboard = Dashboard(page, app_url).open()
    dashboard.expect_kpis(spent="SGD 1,500.00", income="SGD 200.00", net="SGD -1,300.00")


def test_all_seven_charts_show_the_right_numbers(dashboard):
    expect(dashboard.main.locator(".js-plotly-plot")).to_have_count(7)
    by_category = {"Food & Drink": 100.0, "Transport": 10.0, "Uncategorised": 7.5}
    dashboard.expect_bars("Spend by Category", by_category)
    dashboard.expect_bars("Budget vs Actual Spend over 2 months (SGD)", by_category, series="Actual Spend")
    dashboard.expect_bars(
        "Category Share of Total Spend", {"Food & Drink": 85.1, "Transport": 8.5, "Uncategorised": 6.4}
    )
    dashboard.expect_bars("Top Merchants by Spend", {"FAIRPRICE": 100.0, "GRAB": 10.0, "MYSTERY SHOP": 7.5})
    assert dashboard.columns("Income vs Spend by Month") == {
        "Income": {"2025-01": 3000.0, "2025-02": 5.0},
        "Spend": {"2025-01": 150.0, "2025-02": 92.5},
    }
    assert dashboard.columns("Daily Spending") == {
        "Food & Drink": {5: 100.0}, "Transport": {6: 10.0}, "Uncategorised": {12: 7.5},
    }
    [running] = dashboard.columns("Running Spend Total (SGD)").values()
    assert {day[:10]: total for day, total in running.items()} == {
        "2025-01-05": 40.0, "2025-01-06": 50.0, "2025-02-05": 110.0, "2025-02-12": 117.5,
    }
    dashboard.assert_no_crash()


# ── Filters ──────────────────────────────────────────────────────────────────

def test_the_month_filter_changes_the_whole_page(dashboard):
    dashboard.remove_filter("2025-02")
    dashboard.expect_kpis(spent="SGD 150.00", income="SGD 3,000.00", net="SGD 2,850.00", merchants="2")
    expect(dashboard.main.get_by_text("Showing 2 expense transactions · 2025-01")).to_be_visible()
    dashboard.expect_bars("Spend by Category", {"Food & Drink": 40.0, "Transport": 10.0})
    dashboard.expect_bars(
        "Budget vs Actual Spend (SGD)", {"Food & Drink": 40.0, "Transport": 10.0}, series="Actual Spend"
    )
    assert dashboard.columns("Income vs Spend by Month") == {"Income": {"2025-01": 3000.0}, "Spend": {"2025-01": 150.0}}
    dashboard.open_log()
    dashboard.toggle("Include Income & Credits")
    assert {row["Date"][:7] for row in dashboard.log_rows()} == {"2025-01"}

    # Clearing the filter altogether shows every month again.
    dashboard.remove_filter("2025-01")
    dashboard.expect_kpis(spent="SGD 242.50", income="SGD 3,005.00")
    dashboard.assert_no_crash()


def test_the_category_filter_changes_the_spending_views_only(dashboard):
    dashboard.remove_filter("Food & Drink")
    dashboard.expect_bars("Spend by Category", {"Transport": 10.0, "Uncategorised": 7.5})
    dashboard.expect_bars("Top Merchants by Spend", {"GRAB": 10.0, "MYSTERY SHOP": 7.5})
    dashboard.expect_kpis(spent="SGD 242.50", income="SGD 3,005.00", merchants="2")
    dashboard.open_log()
    assert "Food & Drink" not in {row["Category"] for row in dashboard.log_rows()}


def test_transfers_are_hidden_until_switched_on(dashboard):
    everyday = {"Food & Drink": 100.0, "Transport": 10.0, "Uncategorised": 7.5}
    dashboard.expect_bars("Spend by Category", everyday)
    dashboard.toggle("Include Transfers / PayNow")
    dashboard.expect_bars("Spend by Category", {**everyday, "Cash Withdrawals": 100.0, "PayNow & FAST": 25.0})
    dashboard.expect_kpis(spent="SGD 242.50", merchants="5")
    dashboard.toggle("Include Transfers / PayNow")
    dashboard.expect_bars("Spend by Category", everyday)


def test_income_is_hidden_from_the_log_until_switched_on(dashboard):
    dashboard.open_log()
    assert all(float(row["Amount (SGD)"]) < 0 for row in dashboard.log_rows())
    dashboard.toggle("Include Transfers / PayNow")
    dashboard.toggle("Include Income & Credits")
    dashboard.expect_log_count(8)
    eventually(
        lambda: [row["Amount (SGD)"] for row in dashboard.log_rows() if row["Category"] == "Income"], ["5", "3000"]
    )


def test_uncategorised_transactions_are_listed_for_review(dashboard):
    expect(dashboard.main.get_by_test_id("stAlert").filter(has_text="uncategorised")).to_contain_text(
        "1 uncategorised transactions totalling SGD -7.50"
    )
    review = dashboard.main.get_by_test_id("stDataFrame").first
    review.scroll_into_view_if_needed()
    eventually(lambda: dashboard.rows(review, 3), [["MYSTERY SHOP", "1", "-7.5"]])


# ── Other screens, time zones and visitors ───────────────────────────────────

def test_the_page_works_on_a_phone(browser, app_url, tmp_path):
    build_database(tmp_path / "finance.db", *ROWS)
    context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    try:
        dashboard = Dashboard(context.new_page(), app_url).open()
        dashboard.close_sidebar()
        for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants"):
            box = dashboard.kpi(label).bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 390
        assert dashboard.page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        dashboard.open_log()
        assert len(dashboard.log_rows()) > 0
        dashboard.assert_no_crash()
    finally:
        context.close()


def test_dates_do_not_shift_in_another_time_zone(request, monkeypatch, browser, tmp_path):
    zone = "America/Los_Angeles"
    monkeypatch.setenv("TZ", zone)
    app_url = request.getfixturevalue("app_url")
    build_database(tmp_path / "finance.db", "01/02/2025,KOPI,1.50,,POS", "28/02/2025,LUNCH,2.50,,POS")
    context = browser.new_context(viewport={"width": 1400, "height": 1000}, timezone_id=zone)
    try:
        dashboard = Dashboard(context.new_page(), app_url).open()
        expect(dashboard.main.get_by_text("Showing 2 expense transactions · 2025-02")).to_be_visible()
        assert dashboard.columns("Daily Spending") == {"Shopping": {1: 1.5, 28: 2.5}}
        dashboard.open_log()
        assert [row["Date"] for row in dashboard.log_rows()] == ["2025-02-28", "2025-02-01"]
        assert "2025-02-01,-1.5" in dashboard.export_log()
    finally:
        context.close()


def test_project_files_and_the_database_cannot_be_downloaded(app_url, tmp_path):
    build_database(tmp_path / "finance.db", *ROWS)
    secrets = [b"SQLite format 3", b"set_page_config", SAMPLE_CSV.read_bytes()[:60]]
    for path in ("finance.db", "app.py", "bank_export_sample.csv", "static/finance.db", "app/static/finance.db",
                 "media/finance.db", f"..{tmp_path}/finance.db", f"static/..%2f..{PROJECT}/app.py"):
        try:
            with urllib.request.urlopen(f"{app_url}/{path}", timeout=10) as response:
                body = response.read()
        except OSError:
            continue
        assert not any(secret in body for secret in secrets), path
