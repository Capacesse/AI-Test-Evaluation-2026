"""
The running dashboard: everything that is saved.

After each change these tests check what the user is told, what the screen shows, and what is
still there after a reload.
"""

import pandas as pd
import pytest

from dashboard import data
from helpers import (
    CHART_TITLES, DBS_COLUMNS, THREE_MONTHS, Dashboard, check, dump, into, new_database, out,
    running_dashboard, statement, stored,
)

GRAB_FEB = out("03/02/2025", "GRAB* GPC-123456789012 SI SGP 03FEB 5264-7110-0000-0000", "1,011.55")
FREELANCE = into("05/02/2025", "ANN LEE", "200.00", "ICT")
UNIQLO = out("06/02/2025", "UNIQLO", "39.90", "POS")


# ---------------------------------------------------------------- starting

def test_the_first_start_shows_the_sample_data(page, app_url):
    dashboard = Dashboard(page, app_url)

    assert page.get_by_role("heading", name="Personal Finance Tracker").is_visible()
    assert dashboard.errors() == []
    assert dashboard.total_transactions() == 13
    assert dashboard.top_row() == (548.45, 3501.20, 2952.75, 9)
    assert dashboard.selected("Month(s)") == ["2025-01"]
    assert len(dashboard.charts()) == len(CHART_TITLES) == 7
    assert dashboard.spend_by_category() == {
        "Utilities": 145.00, "Food & Drink": 67.70, "Transport": 32.70, "Subscriptions": 29.95,
        "Health & Wellness": 23.10,
    }
    # One budget row for each spending category, none for income or transfers.
    assert dashboard.budgets() == dict.fromkeys(dashboard.spend_by_category(), 0.0)


def test_starting_again_changes_nothing(page, tmp_path):
    db = tmp_path / "finance.db"
    with running_dashboard(db) as url:
        Dashboard(page, url)
    assert len(stored(str(db))) == 13
    data.save_budgets(str(db), pd.DataFrame({"category": ["Transport"], "monthly_limit": [80.0]}))
    data.update_merchant_category(str(db), "GRAB", "Shopping")
    before = dump(db)

    with running_dashboard(db) as url:
        dashboard = Dashboard(page, url)
        assert dashboard.total_transactions() == 13
        assert dashboard.budgets()["Transport"] == 80.00
        assert dashboard.spend_by_category()["Shopping"] == 18.50

    assert dump(db) == before


# ---------------------------------------------------------------- uploading

def test_an_upload_is_added_to_the_totals_and_the_month_filter(page, app_url):
    dashboard = Dashboard(page, app_url)
    content = statement(GRAB_FEB, FREELANCE, UNIQLO)
    # 548.45 + 1011.55 + 39.90 spent, 3501.20 + 200.00 received, and UNIQLO is a new merchant.
    after = (1599.90, 3701.20, 2101.30, 10)

    told = dashboard.upload(content)

    assert "3 new transactions" in told
    assert "0 duplicates" in told
    assert "left out" not in told

    def shown():
        return dashboard.top_row(), dashboard.selected("Month(s)"), dashboard.total_transactions()

    check(shown, (after, ["2025-01", "2025-02"], 16))
    assert dashboard.spend_by_category()["Transport"] == 1044.25
    assert dashboard.spend_by_category()["Shopping"] == 39.90
    assert dashboard.budgets()["Shopping"] == 0.0

    dashboard.reload()
    check(shown, (after, ["2025-01", "2025-02"], 16))

    # The same file again adds nothing, and one that overlaps adds only what is new.
    told = dashboard.upload(content)
    assert "0 new transactions" in told
    assert "3 duplicates" in told
    assert shown() == (after, ["2025-01", "2025-02"], 16)

    told = dashboard.upload(statement(FREELANCE, UNIQLO, out("01/03/2025", "UNIQLO", "0.10", "POS")))
    assert "1 new transactions" in told
    assert "2 duplicates" in told
    check(shown, ((1600.00, 3701.20, 2101.20, 10), ["2025-01", "2025-02", "2025-03"], 17))


def test_the_user_is_told_which_lines_were_left_out(page, app_url):
    dashboard = Dashboard(page, app_url)
    rows = [
        GRAB_FEB,                                       # line 2
        out("31/02/2025", "NO SUCH DAY", "5.00"),       # line 3
        UNIQLO,                                         # line 4
        out("07/02/2025", "NO AMOUNT", "five"),         # line 5
    ]

    told = dashboard.upload(statement(*rows))

    assert "2 new transactions" in told
    assert "lines 3 and 5" in told
    check(dashboard.total_transactions, 15)
    assert dashboard.top_row()[0] == 1599.90

    # The user corrects the two lines and uploads the file again.
    rows[1], rows[3] = out("28/02/2025", "A DAY", "5.00"), out("07/02/2025", "AN AMOUNT", "5.00")
    told = dashboard.upload(statement(*rows))

    assert "2 new transactions" in told
    assert "2 duplicates" in told
    assert "left out" not in told
    dashboard.reload()
    check(dashboard.total_transactions, 17)
    assert dashboard.top_row()[0] == 1609.90


def test_a_rejected_file_changes_nothing_and_says_why(page, app_url, tmp_path):
    dashboard = Dashboard(page, app_url)
    before = dump(tmp_path / "finance.db")
    good = ["05/02/2025", "ZARA", "60.00", "", "POS"]

    for content, reason in [
        (statement(good[:1] + good[2:], columns=DBS_COLUMNS[:1] + DBS_COLUMNS[2:]), "description"),
        (statement(), "no transactions"),
        (b"", "No columns"),
        (b"Name,Phone\nAnn,123\n", "Unsupported"),
    ]:
        told = dashboard.upload(content)
        assert "Error" in told and reason in told, told
        assert "Processed successfully" not in told
        assert dashboard.total_transactions() == 13
        assert dump(tmp_path / "finance.db") == before

    assert dashboard.top_row() == (548.45, 3501.20, 2952.75, 9)
    # A good file is still welcome afterwards.
    assert "1 new transactions" in dashboard.upload(statement(good))


# ---------------------------------------------------------------- changing a category

@pytest.fixture
def three_months(page, tmp_path):
    """The dashboard with THREE_MONTHS and one other taxi."""
    db = new_database(
        tmp_path / "finance.db", *THREE_MONTHS, out("02/03/2025", "COMFORT DELGRO", "7.00"),
    )
    with running_dashboard(db) as url:
        yield Dashboard(page, url)


def test_changing_a_category_moves_every_transaction_of_the_merchant(three_months):
    dashboard = three_months

    def shown():
        dashboard.open_log()
        moved = {row[3] for row in dashboard.log() if row[2] == "GRAB"}
        return moved, dashboard.spend_by_category().get("Transport"), \
            dashboard.spend_by_category().get("Shopping"), dashboard.expense_count()

    assert shown() == ({"Transport"}, 32.25, 60.00, 8)

    dashboard.search("grab")
    check(dashboard.rows_shown, 2)
    dashboard.pick_category(0, "Shopping")
    dashboard.wait_for_message("re-categorised 1 transaction")
    assert dashboard.spend_by_category()["Shopping"] == 60.00  # not saved yet

    dashboard.save_categories()

    dashboard.wait_for_message("Categories successfully updated")
    dashboard.search("")
    after = ({"Shopping"}, 7.00, 85.25, 8)
    check(shown, after)
    dashboard.reload()
    check(shown, after)

    # A move to Transfers takes the merchant out of the spending views.
    dashboard.search("grab")
    dashboard.pick_category(1, "Transfers")
    dashboard.save_categories()
    dashboard.wait_for_message("Categories successfully updated")
    dashboard.search("")
    after = ({"Transfers"}, 7.00, 60.00, 6)
    check(shown, after)
    # 151.49 + 7.00 - 25.25 is still spending. The top row counts all the money that moved.
    assert round(sum(dashboard.spend_by_category().values()), 2) == 133.24
    assert dashboard.top_row() == (298.49, 3025.00, 2726.51, 5)
    dashboard.reload()
    check(shown, after)


# ---------------------------------------------------------------- budgets

def test_setting_changing_and_clearing_a_limit(page, app_url):
    dashboard = Dashboard(page, app_url)
    others = dict.fromkeys(["Utilities", "Food & Drink", "Subscriptions", "Health & Wellness"], 0.0)
    assert dashboard.budgets() == others | {"Transport": 0.0}

    for typed, stored_as, compared in [
        ("100.50", 100.50, 100.50), ("20", 20.00, 20.00), ("", None, 0.0),
    ]:
        dashboard.type_budget("Transport", typed)
        dashboard.save_budgets()

        dashboard.wait_for_message("Budgets successfully updated")
        check(dashboard.budgets, others | {"Transport": stored_as})
        check(lambda: dashboard.budget_chart()["Transport"], (32.70, compared))
        dashboard.reload()
        check(dashboard.budgets, others | {"Transport": stored_as})
        assert dashboard.budget_chart()["Transport"] == (32.70, compared)
        assert dashboard.budget_chart()["Utilities"] == (145.00, 0.0)


def test_limits_of_zero_with_cents_very_large_and_negative(page, app_url):
    dashboard = Dashboard(page, app_url)

    dashboard.type_budget("Utilities", "50")
    dashboard.type_budget("Utilities", "0")
    dashboard.type_budget("Transport", "32.71")
    dashboard.type_budget("Food & Drink", "123456789.99")
    dashboard.type_budget("Subscriptions", "-5")
    dashboard.save_budgets()
    dashboard.wait_for_message("Budgets successfully updated")

    dashboard.reload()
    limits = dashboard.budgets()
    assert limits["Transport"] == 32.71
    assert limits["Food & Drink"] == 123456789.99
    assert limits["Subscriptions"] >= 0  # a negative limit cannot be typed
    assert limits["Utilities"] == limits["Health & Wellness"] == 0.0


def test_spending_is_compared_with_the_limit_for_the_months_shown(page, tmp_path):
    db = new_database(tmp_path / "finance.db", *THREE_MONTHS)
    limits = {"Transport": 10.00, "Food & Drink": 17.08, "Shopping": 20.00, "Education": 30.00}
    data.save_budgets(
        db, pd.DataFrame({"category": list(limits), "monthly_limit": list(limits.values())})
    )

    with running_dashboard(db) as url:
        dashboard = Dashboard(page, url)

        assert dashboard.budget_chart() == {
            "Transport": (25.25, 30.00),        # under
            "Food & Drink": (51.25, 51.24),     # one cent over
            "Shopping": (60.00, 60.00),         # exactly on
            "Education": (0.00, 90.00),         # a budget with no spending
            "Subscriptions": (9.99, 0.00),      # spending with no budget
            "Uncategorised": (5.00, 0.00),
        }
        assert "3 months" in dashboard.chart("budget")["title"]

        dashboard.unselect("Month(s)", "2025-02", "2025-03")
        check(dashboard.budget_chart, {
            "Transport": (10.00, 10.00), "Food & Drink": (20.50, 17.08), "Shopping": (0.00, 20.00),
            "Education": (0.00, 30.00),
        })
        # The table goes on showing the limit for one month.
        assert {c: v for c, v in dashboard.budgets().items() if v} == limits
