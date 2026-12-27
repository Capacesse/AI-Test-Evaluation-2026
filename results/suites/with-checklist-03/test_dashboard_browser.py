"""
The running dashboard in a real browser: clicks, table edits, uploads, downloads.

Each test starts its own server (the app_url fixture), and the server uses
tmp_path/finance.db. A test that calls make_db first decides what is in it.
"""

import re
import sqlite3
import urllib.error
import urllib.request

import pandas as pd
import pytest
from playwright.sync_api import expect
from support import (
    CHARTS, ROWS, budget_grid, edit_cell, kpi, log_grid, make_db, merchant_category,
    open_dashboard, open_log, page_charts, pick_chart, process_button, save_problem,
    saved_budgets, settle, statement, stored, type_in_cell, upload, wait_for_chart, wait_for_rows,
)

DESKTOP = {"width": 1400, "height": 1000}

CATEGORY_SAVED = re.compile(r"categor\w* .*(updated|saved)", re.I)
BUDGET_SAVED = re.compile(r"budget\w* .*(updated|saved)", re.I)


@pytest.fixture
def db(tmp_path):
    """The dashboard's own database, holding support.ROWS."""
    return make_db(tmp_path / "finance.db")


def upload_message(page):
    return page.locator("[data-testid=stSidebar] [data-testid=stAlert]")


def expect_uploaded(page, added, skipped):
    message = upload_message(page).filter(has_text=re.compile(rf"\b{added}\b\D+\b{skipped}\b"))
    expect(message).to_be_visible()


def save_categories(page):
    page.get_by_role("button", name=re.compile("save category", re.I)).click()


def save_budget(page):
    page.get_by_role("button", name=re.compile("save budget", re.I)).click()


def search_log(page, text):
    box = page.get_by_label(re.compile("search by merchant", re.I))
    box.fill(text)
    box.press("Enter")


def merchants_in(rows):
    return [row[3] for row in rows]


# ── first visit ─────────────────────────────────────────────────────────────

def test_a_new_owner_sees_a_working_dashboard(page, app_url, tmp_path):
    """There is no database yet, so the app builds one from the sample statement."""
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    open_dashboard(page, app_url)

    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    expect(kpi(page, "Total Spent")).to_have_text("SGD 548.45")
    expect(kpi(page, "Total Income")).to_have_text("SGD 3,501.20")
    expect(kpi(page, "Net Flow")).to_have_text("SGD 2,952.75")
    expect(kpi(page, "Unique Merchants")).to_have_text("9")
    charts = page_charts(page)
    for name in CHARTS:
        assert pick_chart(charts, name).totals(), f"the {name} chart is empty"
    assert pick_chart(charts, "category").totals()["Food & Drink"] == 67.70
    expect(page.locator("[data-testid=stException]")).to_have_count(0)
    assert errors == []
    assert len(stored(tmp_path / "finance.db")) == 13


# ── uploading ───────────────────────────────────────────────────────────────

def test_an_upload_is_saved_once_despite_double_clicks_refreshes_and_repeats(page, app_url, db):
    new = statement(("05/04/2025", "KOUFU", "5.00", "", "POS"),
                    ("06/04/2025", "KOUFU", "6.50", "", "POS"))
    total = "SGD 476.25"   # 464.75 + 5.00 + 6.50
    open_dashboard(page, app_url)

    upload(page, new)
    process_button(page).click()
    expect_uploaded(page, 2, 0)
    expect(kpi(page, "Total Spent")).to_have_text(total)
    assert len(stored(db)) == len(ROWS) + 2

    # the file is still chosen, so an impatient owner clicks again, twice
    process_button(page).dblclick()
    expect_uploaded(page, 0, 2)
    settle(page)
    expect(kpi(page, "Total Spent")).to_have_text(total)

    page.reload()
    expect(kpi(page, "Total Spent")).to_have_text(total)
    assert len(stored(db)) == len(ROWS) + 2


def test_a_first_double_click_saves_the_file_once(page, app_url, db):
    open_dashboard(page, app_url)
    upload(page, statement(("05/04/2025", "KOUFU", "5.00", "", "POS")))
    process_button(page).dblclick()
    expect(kpi(page, "Total Spent")).to_have_text("SGD 469.75")
    settle(page)
    assert len(stored(db)) == len(ROWS) + 1


def test_files_that_are_not_statements_are_refused(page, app_url, db):
    open_dashboard(page, app_url)
    upload(page, b"%PDF-1.7 not a statement", name="statement.pdf", mime="application/pdf")
    expect(page.locator("[data-testid=stSidebar]").get_by_text("not allowed")).to_be_visible()
    expect(process_button(page)).to_have_count(0)

    page.reload()
    open_dashboard(page, app_url)
    upload(page, bytes(range(256)), name="photo.csv")   # the right ending, the wrong content
    process_button(page).click()
    expect(upload_message(page).filter(has_text=re.compile("error", re.I))).to_be_visible()
    expect(kpi(page, "Total Spent")).to_have_text("SGD 464.75")
    assert len(stored(db)) == len(ROWS)


# ── changing a category ─────────────────────────────────────────────────────

def test_a_changed_category_is_saved_and_shown_everywhere(page, app_url, db, browser):
    open_dashboard(page, app_url)
    open_log(page)
    edit_cell(page, log_grid(page), "FAIRPRICE", "categor", "Education")
    edit_cell(page, log_grid(page), "MYSTERY PAYEE", "categor", "Entertainment")
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink", "nothing is saved before Save"

    save_categories(page)
    expect(page.get_by_text(CATEGORY_SAVED)).to_be_visible()
    assert merchant_category(db, "FAIRPRICE") == "Education"
    assert merchant_category(db, "MYSTERY PAYEE") == "Entertainment"
    assert merchant_category(db, "NETFLIX.COM") == "Subscriptions"

    # the charts, the filter and the merchant's other transaction follow at once
    expected = {"Education": 100.0, "Shopping": 99.0, "Subscriptions": 15.5,
                "Transport": 12.25, "Entertainment": 8.0}
    wait_for_chart(page, "category", lambda c: c.totals() == expected, "The chart is out of date")
    wait_for_rows(
        page, log_grid(page),
        lambda rows: [r[4] for r in rows if "FAIRPRICE" in r] == ["Education", "Education"],
        "The log is out of date",
    )
    expect(page.locator("[data-testid=stSidebar]").get_by_text("Education")).to_be_visible()

    # someone else sees it too
    other = browser.new_context(viewport=DESKTOP).new_page()
    open_dashboard(other, app_url)
    wait_for_chart(other, "category", lambda c: c.totals() == expected, "Another browser is behind")
    other.context.close()


def test_an_edit_after_a_search_changes_the_merchant_on_that_row(page, app_url, db):
    """The first row on screen is another merchant than the first row of the full log."""
    open_dashboard(page, app_url)
    open_log(page)
    search_log(page, "netflix")
    wait_for_rows(page, log_grid(page), lambda r: merchants_in(r) == ["NETFLIX.COM"], "Search failed")
    edit_cell(page, log_grid(page), "NETFLIX.COM", "categor", "Entertainment")
    save_categories(page)
    expect(page.get_by_text(CATEGORY_SAVED)).to_be_visible()
    assert merchant_category(db, "NETFLIX.COM") == "Entertainment"

    # the finished edit must not stick to the next merchant that is searched for
    search_log(page, "zzyzx")
    rows = wait_for_rows(
        page, log_grid(page), lambda r: merchants_in(r) == ["ZZYZX TRADING"], "Search failed"
    )
    settle(page)
    assert rows[0][4] == "Shopping"
    expect(page.get_by_role("button", name=re.compile("save category", re.I))).to_have_count(0)
    categories = {m: merchant_category(db, m) for m in ("ZZYZX TRADING", "MYSTERY PAYEE", "GRAB")}
    assert categories == {
        "ZZYZX TRADING": "Shopping", "MYSTERY PAYEE": "Uncategorised", "GRAB": "Transport"
    }


# ── budgets ─────────────────────────────────────────────────────────────────

def test_a_budget_is_saved_and_compared_with_spending(page, app_url, db, browser):
    open_dashboard(page, app_url)
    edit_cell(page, budget_grid(page), "Food & Drink", "limit", "50")
    assert not any(saved_budgets(db).values()), "nothing is saved before Save"
    save_budget(page)
    expect(page.get_by_text(BUDGET_SAVED)).to_be_visible()
    budgets = saved_budgets(db)
    assert budgets.pop("Food & Drink") == 50
    assert not any(budgets.values())
    wait_for_chart(   # three months are shown
        page, "budget", lambda c: c.totals("limit").get("Food & Drink") == 150, "Limit not shown"
    )

    # a second budget joins the first, also after a refresh and in another browser
    other = browser.new_context(viewport=DESKTOP).new_page()
    open_dashboard(other, app_url)
    edit_cell(other, budget_grid(other), "Transport", "limit", "20.5")
    save_budget(other)
    expect(other.get_by_text(BUDGET_SAVED)).to_be_visible()
    other.context.close()

    page.reload()
    open_dashboard(page, app_url)
    rows = wait_for_rows(page, budget_grid(page), lambda r: len(r) >= 5, "No budgets")
    shown = {row[-2]: row[-1] for row in rows}
    assert (shown["Food & Drink"], shown["Transport"]) == ("50", "20.5")
    budgets = saved_budgets(db)
    assert (budgets["Food & Drink"], budgets["Transport"]) == (50, 20.5)


def test_a_negative_budget_cannot_be_saved(page, app_url, db):
    open_dashboard(page, app_url)
    type_in_cell(page, budget_grid(page), "Transport", "limit", "-20")
    page.wait_for_timeout(500)   # the table needs a moment to pass the number on
    settle(page)
    save_budget(page)
    expect(page.get_by_text(BUDGET_SAVED).or_(save_problem(page)).first).to_be_visible()
    assert min(saved_budgets(db).values(), default=0) >= 0


# ── when saving fails ───────────────────────────────────────────────────────

def test_a_failed_save_is_never_reported_as_saved(page, app_url, db):
    """Another program keeps the database locked, then lets go."""
    open_dashboard(page, app_url)
    edit_cell(page, budget_grid(page), "Food & Drink", "limit", "50")
    lock = sqlite3.connect(db, isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")
    try:
        save_budget(page)
        expect(save_problem(page).first).to_be_visible()
        expect(page.get_by_text(BUDGET_SAVED)).to_have_count(0)
    finally:
        lock.execute("ROLLBACK")
        lock.close()
    assert not any(saved_budgets(db).values())

    # the number is still in the table, so a second try saves it
    settle(page)
    save_budget(page)
    expect(page.get_by_text(BUDGET_SAVED)).to_be_visible()
    assert saved_budgets(db)["Food & Drink"] == 50


def test_a_failed_category_change_is_never_reported_as_saved(page, app_url, db):
    open_dashboard(page, app_url)
    open_log(page)
    edit_cell(page, log_grid(page), "ZZYZX TRADING", "categor", "Education")
    lock = sqlite3.connect(db, isolation_level=None)
    lock.execute("BEGIN IMMEDIATE")
    try:
        save_categories(page)
        expect(save_problem(page).first).to_be_visible()
        expect(page.get_by_text(CATEGORY_SAVED)).to_have_count(0)
    finally:
        lock.execute("ROLLBACK")
        lock.close()
    assert merchant_category(db, "ZZYZX TRADING") == "Shopping"


# ── searching and exporting ─────────────────────────────────────────────────

def test_the_export_holds_exactly_the_rows_that_were_searched_for(page, app_url, tmp_path):
    make_db(
        tmp_path / "finance.db",
        ("05/01/2025", "Café O'Brien ☕ (Orchard)", "1,234.50", "", "POS"),
        ("06/02/2025", "CAFÉ O'BRIEN, \"KIOSK\"", "7.25", "", "POS"),
        ("07/02/2025", "CAFE OTHER", "3", "", "POS"),
        ("08/02/2025", "CAFÉ O'BRIEN REFUND", "", "9", "POS"),
    )
    open_dashboard(page, app_url)
    open_log(page)
    search_log(page, "café o'brien")
    expected = ["CAFÉ O'BRIEN, \"KIOSK\"", "CAFÉ O'BRIEN ☕ (ORCHARD)"]
    wait_for_rows(page, log_grid(page), lambda r: merchants_in(r) == expected, "Search failed")
    settle(page)

    with page.expect_download() as download:
        page.get_by_role("button", name=re.compile("export", re.I)).click()
    assert download.value.suggested_filename.endswith(".csv")
    table = pd.read_csv(download.value.path(), encoding="utf-8")
    assert table["Merchant"].tolist() == expected
    assert table["Description"].tolist() == expected
    assert table["Date"].tolist() == ["2025-02-06", "2025-01-05"]
    assert table["Amount (SGD)"].tolist() == [-7.25, -1234.50]


# ── filters ─────────────────────────────────────────────────────────────────

def test_the_sidebar_filters_work_by_clicking(page, app_url, db):
    open_dashboard(page, app_url)
    page.get_by_role("button", name="Remove 2025-02").click()
    expect(kpi(page, "Total Spent")).to_have_text("SGD 362.50")
    page.get_by_role("button", name="Remove 2025-01").click()
    expect(kpi(page, "Total Spent")).to_have_text("SGD 107.00")
    expect(kpi(page, "Net Flow")).to_have_text("SGD -107.00")
    page.get_by_role("button", name="Remove Shopping").click()
    expect(kpi(page, "Unique Merchants")).to_have_text("1")
    wait_for_chart(
        page, "category", lambda c: c.totals() == {"Uncategorised": 8.0}, "The filter did nothing"
    )

    page.reload()
    open_dashboard(page, app_url)
    page.get_by_text("Include Transfers").click()
    wait_for_chart(
        page, "category", lambda c: c.totals().get("Cash Withdrawals") == 200, "No transfers"
    )
    page.get_by_text("Include Income").click()
    open_log(page)
    wait_for_rows(page, log_grid(page), lambda r: len(r) == len(ROWS), "Income is missing")


# ── what people type ────────────────────────────────────────────────────────

def test_html_in_a_statement_is_shown_as_text(page, app_url, db):
    code = "".join(f"&#{ord(c)};" for c in "window.hacked=1")   # still works in capitals
    nasty = f"<img src=x onerror=\"{code}\"> SHOP"
    open_dashboard(page, app_url)
    upload(page, statement(("05/04/2025", nasty, "500", "", "POS"),
                           ("06/04/2025", "<script>window.hacked=1</script>", "600", "", "POS")))
    process_button(page).click()
    expect_uploaded(page, 2, 0)
    open_log(page)
    wait_for_rows(
        page, log_grid(page), lambda r: any(nasty.upper() in row for row in r), "Text was changed"
    )
    assert page.locator("img[src='x' i]").count() == 0
    assert page.evaluate("window.hacked") is None
    expect(page.locator("[data-testid=stException]")).to_have_count(0)


# ── different visitors ──────────────────────────────────────────────────────

def test_dates_are_the_same_in_every_time_zone(browser, app_url, db):
    for zone in ("America/Los_Angeles", "Pacific/Kiritimati"):   # UTC-8 and UTC+14
        context = browser.new_context(timezone_id=zone, viewport=DESKTOP)
        page = context.new_page()
        open_dashboard(page, app_url)
        open_log(page)
        wait_for_rows(
            page, log_grid(page),
            lambda rows: [r[0] for r in rows][:3] == ["2025-03-11", "2025-03-10", "2025-02-07"],
            f"Wrong dates in {zone}",
        )
        running = pick_chart(page_charts(page), "running")
        assert list(running.by_day())[0] == "2025-01-05", zone
        assert list(running.by_day())[-1] == "2025-03-11", zone
        context.close()


def test_the_dashboard_fits_a_phone(browser, app_url, db):
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True
    )
    page = context.new_page()
    open_dashboard(page, app_url)
    close = page.locator("[data-testid=stSidebarCollapseButton] button")
    if close.is_visible():
        close.tap()
        page.wait_for_timeout(1000)

    for name in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants"):
        value = kpi(page, name)
        value.scroll_into_view_if_needed()
        box = value.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 390, f"{name} is off the screen"
    for chart in page.locator(".js-plotly-plot").all():
        box = chart.bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 391, "a chart is off the screen"
    assert page.evaluate("document.documentElement.scrollWidth") <= 390, "the page scrolls sideways"

    open_log(page)
    wait_for_rows(page, log_grid(page), lambda r: len(r) > 0, "The log is empty")
    context.close()


def test_the_log_can_be_searched_with_only_the_keyboard(page, app_url, db):
    open_dashboard(page, app_url)
    page.locator("[data-testid=stExpander] summary").focus()
    page.keyboard.press("Enter")
    expect(log_grid(page)).to_be_visible()
    for _ in range(5):
        page.keyboard.press("Tab")
        if page.evaluate("document.activeElement.tagName") == "INPUT":
            break
    page.keyboard.type("grab")
    page.keyboard.press("Enter")
    wait_for_rows(page, log_grid(page), lambda r: merchants_in(r) == ["GRAB"], "Search failed")


def test_the_database_file_cannot_be_downloaded(app_url, db):
    for path in ("finance.db", "app/static/finance.db", "static/finance.db", "media/finance.db",
                 "app.py", "..%2ffinance.db"):
        try:
            with urllib.request.urlopen(f"{app_url}/{path}", timeout=10) as reply:
                body = reply.read()
        except urllib.error.HTTPError as error:
            body = error.read()
        assert not body.startswith(b"SQLite format 3"), path
        assert b"ensure_database" not in body, path
