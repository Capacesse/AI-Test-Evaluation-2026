"""The running dashboard: what it shows, its filters, search and export."""

import sqlite3

import pytest
from playwright.sync_api import expect

from finance_helpers import (
    assert_no_crash,
    bars,
    chart,
    chart_titles,
    count_transactions,
    deselect,
    eventually,
    export_log,
    grid_rows,
    headline,
    make_db,
    open_dashboard,
    open_log,
    search_log,
    sidebar,
    tick,
)

TWO_MONTHS = [
    ("05/01/2025", "NTUC FAIRPRICE BEDOK", "40.00", "", "POS"),
    ("06/01/2025", "GRAB", "10.00", "", ""),
    ("07/01/2025", "SALARY CREDIT", "", "1,000.00", "IBG"),
    ("08/01/2025", "ATM CASH WITHDRAWAL", "100.00", "", "AWL"),
    ("05/02/2025", "NTUC FAIRPRICE BEDOK", "25.50", "", "POS"),
    ("09/02/2025", "NETFLIX.COM", "15.00", "", "MST"),
    ("10/02/2025", "SALARY CREDIT", "", "1,100.00", "IBG"),
    ("11/02/2025", "JOHN TAN", "30.00", "", "ICT"),
]


# ------------------------------------------------------------------ first visit

def test_a_first_visit_shows_the_sample_data(page, app_url, tmp_path):
    assert not (tmp_path / "finance.db").exists()
    open_dashboard(page, app_url)
    assert_no_crash(page)

    assert count_transactions(tmp_path / "finance.db") == 13
    expect(page.get_by_role("heading", name="Personal Finance Tracker")).to_be_visible()
    assert headline(page) == {
        "Total Spent": "SGD 548.45",
        "Total Income": "SGD 3,501.20",
        "Net Flow": "SGD 2,952.75",
        "Unique Merchants": "9",
    }
    expect(page.get_by_text("Showing 9 expense transactions")).to_be_visible()
    expect(page.get_by_text("All transactions are categorised")).to_be_visible()


def test_the_seven_charts_show_the_sample_data(page, app_url):
    open_dashboard(page, app_url)
    eventually(page, lambda: len(chart_titles(page)), 7)

    by_category = {
        "Utilities": 145.0, "Food & Drink": 67.7, "Transport": 32.7,
        "Subscriptions": 29.95, "Health & Wellness": 23.1,
    }
    assert bars(page, "Spend by Category") == by_category
    assert bars(page, "Category Share of Total Spend") == {
        "Utilities": 48.6, "Food & Drink": 22.7, "Transport": 11.0,
        "Subscriptions": 10.0, "Health & Wellness": 7.7,
    }
    budget = chart(page, "Budget vs Actual Spend")
    assert budget["Actual Spend"] == by_category
    assert set(budget["Budget Limit"].values()) == {0.0}
    assert {k: list(v.values()) for k, v in chart(page, "Income vs Spend by Month").items()} == {
        "Income": [3501.2], "Spend": [548.45]
    }
    assert chart(page, "Daily Spending") == {
        "Food & Drink": {"2": 45.3, "15": 22.4},
        "Subscriptions": {"3": 9.99, "9": 15.98, "11": 3.98},
        "Transport": {"4": 14.2, "5": 18.5},
        "Health & Wellness": {"8": 23.1},
        "Utilities": {"12": 145.0},
    }
    merchants = bars(page, "Top Merchants by Spend")
    assert len(merchants) == 9
    assert (merchants["SINGAPORE POWER SERVICES"], merchants["GRAB"]) == (145.0, 18.5)
    running = list(bars(page, "Running Spend Total").values())
    assert (running[0], running[-1], len(running)) == (45.3, 298.45, 9)
    assert running == sorted(running)


def test_an_existing_database_is_shown_instead_of_the_sample(page, app_url, tmp_path):
    db = make_db(tmp_path / "finance.db", ("05/01/2025", "MYSTERY PLACE", "12.00", "", ""))
    open_dashboard(page, app_url)
    assert_no_crash(page)
    assert headline(page)["Total Spent"] == "SGD 12.00"
    assert count_transactions(db) == 1
    # A merchant that no rule knows is brought to the user's attention
    expect(page.get_by_text("1 uncategorised transactions")).to_be_visible()
    review = page.get_by_test_id("stDataFrame").first
    assert grid_rows(review)[0][:2] == ["MYSTERY PLACE", "1"]


# ---------------------------------------------------------------------- filters

def test_choosing_a_month_changes_every_figure(page, app_url, tmp_path):
    make_db(tmp_path / "finance.db", *TWO_MONTHS)
    open_dashboard(page, app_url)
    assert headline(page) == {
        "Total Spent": "SGD 220.50",
        "Total Income": "SGD 2,100.00",
        "Net Flow": "SGD 1,879.50",
        "Unique Merchants": "3",
    }
    assert bars(page, "Spend by Category") == {"Food & Drink": 65.5, "Subscriptions": 15.0, "Transport": 10.0}
    assert {k: list(v.values()) for k, v in chart(page, "Income vs Spend by Month").items()} == {
        "Income": [1000.0, 1100.0], "Spend": [150.0, 70.5]
    }

    deselect(page, "Month(s)", "2025-01")
    february = {
        "Total Spent": "SGD 70.50",
        "Total Income": "SGD 1,100.00",
        "Net Flow": "SGD 1,029.50",
        "Unique Merchants": "2",
    }
    eventually(page, lambda: headline(page), february)
    eventually(page, lambda: bars(page, "Spend by Category"), {"Food & Drink": 25.5, "Subscriptions": 15.0})
    eventually(page, lambda: bars(page, "Top Merchants by Spend"), {"FAIRPRICE": 25.5, "NETFLIX.COM": 15.0})
    eventually(page, lambda: list(bars(page, "Running Spend Total").values()), [25.5, 40.5])
    eventually(
        page,
        lambda: {k: list(v.values()) for k, v in chart(page, "Income vs Spend by Month").items()},
        {"Income": [1100.0], "Spend": [70.5]},
    )
    _, log = open_log(page)
    assert {row[0][:7] for row in grid_rows(log)} == {"2025-02"}
    assert_no_crash(page)


def test_choosing_categories_changes_the_spending_views(page, app_url, tmp_path):
    make_db(tmp_path / "finance.db", *TWO_MONTHS)
    open_dashboard(page, app_url)
    deselect(page, "Categories", "Food & Drink")
    eventually(page, lambda: bars(page, "Spend by Category"), {"Subscriptions": 15.0, "Transport": 10.0})
    eventually(page, lambda: headline(page)["Unique Merchants"], "2")
    assert set(bars(page, "Top Merchants by Spend")) == {"GRAB", "NETFLIX.COM"}
    _, log = open_log(page)
    assert "FAIRPRICE" not in {row[3] for row in grid_rows(log)}
    # The totals in the top row are for the months, whatever the categories
    assert headline(page)["Total Spent"] == "SGD 220.50"


def test_transfers_and_income_stay_hidden_until_they_are_switched_on(page, app_url, tmp_path):
    make_db(tmp_path / "finance.db", *TWO_MONTHS)
    open_dashboard(page, app_url)
    hidden = {"Cash Withdrawals", "PayNow & FAST", "Income"}
    assert not hidden & set(bars(page, "Spend by Category"))
    _, log = open_log(page)
    assert "SALARY CREDIT" not in {row[3] for row in grid_rows(log)}

    tick(page, "Include Transfers / PayNow")
    eventually(
        page,
        lambda: bars(page, "Spend by Category"),
        {
            "Cash Withdrawals": 100.0, "Food & Drink": 65.5, "PayNow & FAST": 30.0,
            "Subscriptions": 15.0, "Transport": 10.0,
        },
    )
    eventually(page, lambda: headline(page)["Unique Merchants"], "5")

    tick(page, "Include Income & Credits")
    _, log = open_log(page)
    eventually(page, lambda: [r[1] for r in grid_rows(log) if r[3] == "SALARY CREDIT"], ["1100", "1000"])


# --------------------------------------------------------- the transaction log

def test_the_log_is_newest_first_and_hides_nothing(page, app_url, tmp_path):
    make_db(tmp_path / "finance.db", *TWO_MONTHS)
    open_dashboard(page, app_url)
    section, log = open_log(page)
    assert [row[:5] for row in grid_rows(log)] == [
        ["2025-02-11", "-30", "ICT", "JOHN TAN", "PayNow & FAST"],
        ["2025-02-09", "-15", "MST", "NETFLIX.COM", "Subscriptions"],
        ["2025-02-05", "-25.5", "POS", "FAIRPRICE", "Food & Drink"],
        ["2025-01-08", "-100", "AWL", "ATM CASH WITHDRAWAL", "Cash Withdrawals"],
        ["2025-01-06", "-10", "", "GRAB", "Transport"],
        ["2025-01-05", "-40", "POS", "FAIRPRICE", "Food & Drink"],
    ]
    expect(section.get_by_text("6 rows shown")).to_be_visible()


@pytest.fixture
def odd_names(tmp_path):
    return make_db(
        tmp_path / "finance.db",
        ("2025-01-01", "KOPI (BUGIS) 1.5", "1.00", "", "POS"),
        ("2025-01-02", "KOPI BUGIS 125", "2.00", "", "POS"),
        ("2025-01-03", "GRAB* GPC-000000000000 SI SGP 03JAN 5264-7110-0000-0000", "3.00", "", ""),
        ("2025-01-04", "100% O'BRIEN_CAFÉ 🍜", "4.00", "", "POS"),
    )


def test_search_finds_text_as_typed_in_the_merchant_or_the_description(page, app_url, odd_names):
    open_dashboard(page, app_url)
    section, log = open_log(page)

    def amounts():
        return sorted(row[1] for row in grid_rows(log))

    for typed, found in [
        ("kopi", ["-1", "-2"]),  # ignores case
        ("KoPi BuGis", ["-2"]),
        ("(bugis)", ["-1"]),  # signs have no special meaning
        ("1.5", ["-1"]),
        ("gpc-0000", ["-3"]),  # only in the description
        ("grab*", ["-3"]),
        ("%", ["-4"]),
        ("o'brien_café", ["-4"]),
        ("🍜", ["-4"]),
        ("(", ["-1"]),
        ("[", []),
        ("no such shop", []),
        ("", ["-1", "-2", "-3", "-4"]),
    ]:
        search_log(page, typed)
        eventually(page, amounts, found)
        assert_no_crash(page)
        rows = "4" if not typed else str(len(found))
        expect(section.get_by_text(f"{rows} rows shown")).to_be_visible()


def test_the_export_holds_what_the_search_found(page, app_url, odd_names):
    open_dashboard(page, app_url)
    open_log(page)
    everything = export_log(page)
    assert [row["Date"] for row in everything] == ["2025-01-04", "2025-01-03", "2025-01-02", "2025-01-01"]
    assert everything[0]["Merchant"] == "100% O'BRIEN_CAFÉ 🍜"
    assert float(everything[0]["Amount (SGD)"]) == -4.0
    assert everything[1]["Description"] == "GRAB* GPC-000000000000 SI SGP 03JAN 5264-7110-0000-0000"

    search_log(page, "kopi")
    assert [row["Merchant"] for row in export_log(page)] == ["KOPI BUGIS 125", "KOPI (BUGIS) 1.5"]


def test_a_long_list_is_complete(page, app_url, tmp_path):
    """More rows than fit on the screen: none is skipped, repeated or out of order."""
    rows = [
        (f"{1 + n % 28:02}/{1 + n // 28 % 12:02}/2025", f"SHOP NUMBER {n:04}", f"{n + 1}.00", "", "POS")
        for n in range(1500)
    ]
    make_db(tmp_path / "finance.db", *rows)
    open_dashboard(page, app_url)
    section, _ = open_log(page)
    expect(section.get_by_text("1,500 rows shown")).to_be_visible()
    exported = export_log(page)
    assert sorted(float(r["Amount (SGD)"]) for r in exported) == [-float(n) for n in range(1500, 0, -1)]
    dates = [r["Date"] for r in exported]
    assert dates == sorted(dates, reverse=True)
    assert headline(page)["Total Spent"] == "SGD 1,125,750.00"


# -------------------------------------------------- unusual data and other screens

def test_a_database_without_transactions_explains_itself(page, app_url, tmp_path):
    db = make_db(tmp_path / "finance.db", ("2025-01-01", "KOPI", "1", "", "POS"))
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM Transactions")
    conn.commit()
    conn.close()
    page.goto(app_url)
    expect(page.get_by_test_id("stAlert").filter(has_text="has no transactions")).to_be_visible(timeout=60_000)
    assert_no_crash(page)


def test_a_statement_with_only_income_still_draws_the_page(page, app_url, tmp_path):
    make_db(tmp_path / "finance.db", ("2025-01-01", "SALARY CREDIT", "", "100", "IBG"))
    open_dashboard(page, app_url)
    assert_no_crash(page)
    assert tuple(headline(page).values()) == ("SGD 0.00", "SGD 100.00", "SGD 100.00", "0")
    assert page.locator(".js-plotly-plot").count() == 7


def test_dates_do_not_move_with_the_time_zone_of_the_browser(browser, app_url, tmp_path):
    make_db(
        tmp_path / "finance.db",
        ("01/02/2025", "FIRST OF MONTH", "1", "", "POS"),
        ("31/01/2025", "END OF MONTH", "2", "", "POS"),
    )
    context = browser.new_context(timezone_id="America/Los_Angeles", viewport={"width": 1400, "height": 1000})
    try:
        page = context.new_page()
        open_dashboard(page, app_url)
        _, log = open_log(page)
        assert [(row[0], row[3]) for row in grid_rows(log)] == [
            ("2025-02-01", "FIRST OF MONTH"), ("2025-01-31", "END OF MONTH")
        ]
        for month in ("2025-01", "2025-02"):
            expect(sidebar(page).get_by_role("button", name=f"Remove {month}")).to_have_count(1)
        assert [d[:10] for d in bars(page, "Running Spend Total")] == ["2025-01-31", "2025-02-01"]
        assert bars(page, "Daily Spending") == {"1": 1.0, "31": 2.0}
    finally:
        context.close()


def test_the_page_works_on_a_phone(browser, app_url):
    context = browser.new_context(viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    try:
        page = context.new_page()
        open_dashboard(page, app_url)
        assert_no_crash(page)
        assert headline(page)["Total Spent"] == "SGD 548.45"
        for label in ("Total Spent", "Total Income", "Net Flow", "Unique Merchants"):
            box = page.get_by_test_id("stMetric").filter(has_text=label).bounding_box()
            assert box["x"] >= 0 and box["x"] + box["width"] <= 391, label
        too_wide = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
        assert too_wide <= 1
    finally:
        context.close()
