"""The running dashboard, used through a browser."""

import csv
import re
from pathlib import Path

import pandas as pd
import pytest

from core.bootstrap import ensure_database
from dashboard.data import save_budgets
from dashboard_page import Dashboard, number
from statements import statement

PROJECT = Path(__file__).resolve().parent.parent

# Two months with easy sums. Spending without transfers is 200.00 in all:
# Food & Drink 100, Transport 50, Shopping 24, Subscriptions 16, Uncategorised 10.
STATEMENT = statement(
    "02/01/2025,FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000,40.00,,POS",
    "05/01/2025,GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000,30.00,,MST",
    '07/01/2025,SALARY CREDIT ACME,,"3,000.00",IBG',
    "09/01/2025,SPOTIFY SI SGP 09JAN 5264-7110-0000-0000,16.00,,MST",
    "10/01/2025,ATM CASH WITHDRAWAL,100.50,,AWL",
    "15/01/2025,PAYNOW AH SENG,30.25,,ICT",
    "02/02/2025,FAIRPRICE FINEST BEDOK SI SGP 02FEB 5264-7110-0000-0000,60.00,,POS",
    "06/02/2025,GRAB* GPC-111111111111 SI SGP 06FEB 5264-7110-0000-0000,20.00,,MST",
    '07/02/2025,SALARY CREDIT ACME,,"3,100.00",IBG',
    "12/02/2025,QWERTY TRADING,24.00,,POS",
    "15/02/2025,PAYNOW AH SENG,,45.00,ICT",
    "20/02/2025,ZZYZX*UNIT (B1),10.00,,",
)

BOTH_MONTHS = {
    "Total Spent": 330.75, "Total Income": 6145.0, "Net Flow": 5814.25, "Unique Merchants": 5,
}
FEBRUARY = {
    "Total Spent": 114.0, "Total Income": 3145.0, "Net Flow": 3031.0, "Unique Merchants": 4,
}


@pytest.fixture
def first_visit(page, app_url):
    """The dashboard as a new owner sees it, with no database yet."""
    dashboard = Dashboard(page, app_url).open()
    yield dashboard
    assert dashboard.crash() == []


@pytest.fixture
def dashboard(page, app_url, tmp_path):
    """The dashboard on STATEMENT, with limits of 80 for food and 10 for transport.

    The app_url fixture keeps its database at tmp_path / "finance.db" and the
    app only looks for it when the page opens, so it can be filled in first.
    """
    database = str(tmp_path / "finance.db")
    export = tmp_path / "statement.csv"
    export.write_text(STATEMENT, encoding="utf-8")
    ensure_database(database, sample_csv=export)
    save_budgets(database, pd.DataFrame(
        {"category": ["Food & Drink", "Transport"], "monthly_limit": [80.0, 10.0]}
    ))
    dashboard = Dashboard(page, app_url).open()
    yield dashboard
    assert dashboard.crash() == []


def test_first_visit_shows_the_sample_statement(first_visit):
    with open(PROJECT / "bank_export_sample.csv", encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    spent = round(sum(number(r["Withdrawal Amount"] or "0") for r in rows), 2)
    income = round(sum(number(r["Deposit Amount"] or "0") for r in rows), 2)

    top_row = first_visit.top_row()

    assert top_row["Total Spent"] == spent
    assert top_row["Total Income"] == income
    assert top_row["Net Flow"] == round(income - spent, 2)


def test_top_row_follows_the_selected_months(dashboard):
    assert dashboard.top_row() == BOTH_MONTHS
    dashboard.leave_out("2025-01")
    dashboard.eventually(dashboard.top_row, FEBRUARY)


def test_charts_show_the_spending(dashboard):
    by_category = {
        "Food & Drink": 100.0, "Transport": 50.0, "Shopping": 24.0,
        "Subscriptions": 16.0, "Uncategorised": 10.0,
    }
    dashboard.expect_chart(by_category)
    # Share of the total
    dashboard.expect_chart({
        "Food & Drink": 50.0, "Transport": 25.0, "Shopping": 12.0,
        "Subscriptions": 8.0, "Uncategorised": 5.0,
    })
    # Day of the month
    dashboard.expect_chart({
        "2": 100.0, "5": 30.0, "6": 20.0, "9": 16.0, "12": 24.0, "20": 10.0,
    })
    # Merchants
    dashboard.expect_chart({
        "FAIRPRICE": 100.0, "GRAB": 50.0, "QWERTY TRADING": 24.0, "SPOTIFY": 16.0,
        "ZZYZX (B1)": 10.0,
    })
    # Running total
    dashboard.expect_chart({
        "2025-01-02": 40.0, "2025-01-05": 70.0, "2025-01-09": 86.0, "2025-02-02": 146.0,
        "2025-02-06": 166.0, "2025-02-12": 190.0, "2025-02-20": 200.0,
    })
    dashboard.expect_two_series_chart(
        income={"2025-01": 3000.0, "2025-02": 3145.0},
        spent={"2025-01": 216.75, "2025-02": 114.0},
    )
    # Two months are shown, so each monthly limit counts twice
    dashboard.expect_two_series_chart(
        spent=by_category, limit={"Food & Drink": 160.0, "Transport": 20.0},
    )

    for caption, value in dashboard.bar_captions():
        assert number(caption) == pytest.approx(value, abs=0.51), caption


def test_charts_follow_the_selected_months(dashboard):
    dashboard.leave_out("2025-01")

    by_category = {
        "Food & Drink": 60.0, "Transport": 20.0, "Shopping": 24.0, "Uncategorised": 10.0,
    }
    dashboard.expect_chart(by_category)
    dashboard.expect_chart({
        "FAIRPRICE": 60.0, "GRAB": 20.0, "QWERTY TRADING": 24.0, "ZZYZX (B1)": 10.0,
    })
    dashboard.expect_chart({"2": 60.0, "6": 20.0, "12": 24.0, "20": 10.0})
    dashboard.expect_chart({
        "2025-02-02": 60.0, "2025-02-06": 80.0, "2025-02-12": 104.0, "2025-02-20": 114.0,
    })
    dashboard.expect_two_series_chart(income={"2025-02": 3145.0}, spent={"2025-02": 114.0})
    # One month is shown, so each monthly limit counts once
    dashboard.expect_two_series_chart(
        spent=by_category, limit={"Food & Drink": 80.0, "Transport": 10.0},
    )


def test_category_filter_narrows_the_charts_and_the_log(dashboard):
    dashboard.open_log()
    dashboard.leave_out("Food & Drink", "Transport")

    dashboard.expect_chart({"Shopping": 24.0, "Subscriptions": 16.0, "Uncategorised": 10.0})
    dashboard.expect_chart({"QWERTY TRADING": 24.0, "SPOTIFY": 16.0, "ZZYZX (B1)": 10.0})
    dashboard.expect_chart({"2025-01-09": 16.0, "2025-02-12": 40.0, "2025-02-20": 50.0})
    merchants = dashboard.log_column("Merchant")
    assert {"QWERTY TRADING", "SPOTIFY", "ZZYZX (B1)"} <= set(merchants)
    assert not {"FAIRPRICE", "GRAB"} & set(merchants)

    # The totals at the top are for the months, whatever the categories
    top_row = dashboard.top_row()
    assert top_row["Total Spent"] == 330.75
    assert top_row["Total Income"] == 6145.0


def test_transfers_join_the_charts_when_switched_on(dashboard):
    dashboard.switch_on("transfers")

    dashboard.expect_chart({
        "Food & Drink": 100.0, "Transport": 50.0, "Shopping": 24.0, "Subscriptions": 16.0,
        "Uncategorised": 10.0, "Cash Withdrawals": 100.5, "PayNow & FAST": 30.25,
    })
    dashboard.expect_chart({
        "FAIRPRICE": 100.0, "GRAB": 50.0, "QWERTY TRADING": 24.0, "SPOTIFY": 16.0,
        "ZZYZX (B1)": 10.0, "ATM CASH WITHDRAWAL": 100.5, "PAYNOW AH SENG": 30.25,
    })


def test_income_joins_the_log_when_switched_on(dashboard):
    dashboard.open_log()
    assert "SALARY CREDIT ACME" not in dashboard.log_column("Merchant")

    dashboard.switch_on("income")

    dashboard.eventually(lambda: dashboard.log_column("Merchant").count("SALARY CREDIT ACME"), 2)
    # The same person paid and was paid: each row goes by its own direction
    ah_seng = {
        number(row["Amount (SGD)"]): row["Category"]
        for row in dashboard.log_rows() if row["Merchant"] == "PAYNOW AH SENG"
    }
    assert ah_seng == {-30.25: "PayNow & FAST", 45.0: "Income"}


@pytest.mark.parametrize("nothing_left_of", ["Month(s)", "Categories"])
def test_dashboard_survives_an_emptied_filter(dashboard, nothing_left_of):
    group = dashboard.page.get_by_test_id("stMultiSelect").filter(has_text=nothing_left_of)
    group.get_by_role("button", name="Clear all").click()

    dashboard.eventually(lambda: group.get_by_role("button", name="Remove").count(), 0)
    dashboard.page.wait_for_timeout(1000)
    assert dashboard.crash() == []
    assert dashboard.top_row()["Total Spent"] == 330.75


def test_dashboard_survives_a_selection_without_spending(dashboard):
    dashboard.leave_out(
        "Cash Withdrawals", "Food & Drink", "PayNow & FAST", "Shopping", "Subscriptions",
        "Transport", "Uncategorised",
    )

    dashboard.eventually(lambda: dashboard.top_row()["Unique Merchants"], 0)
    assert dashboard.crash() == []
    # The months still have their totals
    dashboard.expect_two_series_chart(
        income={"2025-01": 3000.0, "2025-02": 3145.0},
        spent={"2025-01": 216.75, "2025-02": 114.0},
    )


@pytest.mark.parametrize("typed, found", [
    ("fairprice", ["FAIRPRICE", "FAIRPRICE"]),  # merchant, in any case
    ("jUrOnG", ["FAIRPRICE"]),                  # only in the bank's description
    ("ZZYZX*UNIT (B1)", ["ZZYZX (B1)"]),        # symbols are just text
    ("GRA.", []),
])
def test_log_search(dashboard, typed, found):
    dashboard.open_log()
    dashboard.search(typed)
    dashboard.eventually(lambda: dashboard.log_column("Merchant"), found)

    assert sorted(row["Merchant"] for row in dashboard.export_log()) == found


def test_export_holds_the_transactions(dashboard):
    dashboard.switch_on("income")
    dashboard.open_log()
    dashboard.eventually(lambda: len(dashboard.log_rows()), 12)

    exported = {
        (row["Date"], float(row["Amount (SGD)"]), row["Merchant"], row["Category"])
        for row in dashboard.export_log()
    }

    assert exported == {
        ("2025-01-02", -40.0, "FAIRPRICE", "Food & Drink"),
        ("2025-01-05", -30.0, "GRAB", "Transport"),
        ("2025-01-07", 3000.0, "SALARY CREDIT ACME", "Income"),
        ("2025-01-09", -16.0, "SPOTIFY", "Subscriptions"),
        ("2025-01-10", -100.5, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-01-15", -30.25, "PAYNOW AH SENG", "PayNow & FAST"),
        ("2025-02-02", -60.0, "FAIRPRICE", "Food & Drink"),
        ("2025-02-06", -20.0, "GRAB", "Transport"),
        ("2025-02-07", 3100.0, "SALARY CREDIT ACME", "Income"),
        ("2025-02-12", -24.0, "QWERTY TRADING", "Shopping"),
        ("2025-02-15", 45.0, "PAYNOW AH SENG", "Income"),
        ("2025-02-20", -10.0, "ZZYZX (B1)", "Uncategorised"),
    }


def test_changing_categories_changes_the_whole_merchant(dashboard):
    dashboard.eventually(dashboard.merchants_to_review, ["ZZYZX (B1)"])
    dashboard.open_log()
    dashboard.choose_category("FAIRPRICE", "Shopping")
    dashboard.choose_category("ZZYZX (B1)", "Entertainment")
    before = dashboard.messages()
    dashboard.press("save category")

    dashboard.wait_for_message("Success", already_there=before)
    moved = {"Transport": 50.0, "Shopping": 124.0, "Subscriptions": 16.0, "Entertainment": 10.0}
    dashboard.expect_chart(moved)

    # It was stored, so a new visit shows it too
    dashboard.open()
    dashboard.expect_chart(moved)
    dashboard.open_log()
    categories = {
        merchant: [r["Category"] for r in dashboard.log_rows() if r["Merchant"] == merchant]
        for merchant in ("FAIRPRICE", "ZZYZX (B1)", "GRAB")
    }
    assert categories == {
        "FAIRPRICE": ["Shopping"] * 2, "ZZYZX (B1)": ["Entertainment"], "GRAB": ["Transport"] * 2,
    }
    assert dashboard.merchants_to_review() == []


def test_changing_a_category_in_a_searched_log(dashboard):
    dashboard.open_log()
    dashboard.search("spotify")
    dashboard.eventually(lambda: dashboard.log_column("Merchant"), ["SPOTIFY"])
    dashboard.choose_category("SPOTIFY", "Entertainment")
    dashboard.press("save category")

    dashboard.expect_chart({
        "Food & Drink": 100.0, "Transport": 50.0, "Shopping": 24.0, "Entertainment": 16.0,
        "Uncategorised": 10.0,
    })


def test_saving_a_budget(dashboard):
    limits = dashboard.budget_limits()
    assert limits == {
        "Food & Drink": 80.0, "Transport": 10.0,
        "Shopping": 0.0, "Subscriptions": 0.0, "Uncategorised": 0.0,
    }
    before = dashboard.messages()
    dashboard.type_budget("Shopping", 15.5)
    dashboard.eventually(lambda: dashboard.budget_limits()["Shopping"], 15.5)
    dashboard.press("save budget")

    dashboard.wait_for_message("Success", already_there=before)
    spent = {
        "Food & Drink": 100.0, "Transport": 50.0, "Shopping": 24.0,
        "Subscriptions": 16.0, "Uncategorised": 10.0,
    }
    doubled = {"Food & Drink": 160.0, "Transport": 20.0, "Shopping": 31.0}
    dashboard.expect_two_series_chart(spent=spent, limit=doubled)

    # It was stored, so a new visit shows it too
    dashboard.open()
    dashboard.expect_two_series_chart(spent=spent, limit=doubled)
    assert dashboard.budget_limits() == limits | {"Shopping": 15.5}


def test_upload_adds_new_transactions_once(dashboard):
    march = statement(
        "03/03/2025,FAIRPRICE XTRA JURONG SI SGP 03MAR 5264-7110-0000-0000,1,,POS",
        '04/03/2025,QWERTY TRADING,"1,234.50",,POS',
        "05/03/2025,SALARY CREDIT ACME,,200.25,IBG",
    )
    with_march = {
        "Total Spent": 1566.25, "Total Income": 6345.25, "Net Flow": 4779.0,
        "Unique Merchants": 5,
    }

    dashboard.upload(march)

    told = dashboard.wait_for_message("Success")
    assert re.search(r"\d+", told).group() == "3"
    dashboard.eventually(dashboard.top_row, with_march)
    dashboard.expect_two_series_chart(
        income={"2025-01": 3000.0, "2025-02": 3145.0, "2025-03": 200.25},
        spent={"2025-01": 216.75, "2025-02": 114.0, "2025-03": 1235.5},
    )

    dashboard.press("process")

    told = dashboard.wait_for_message("Success", already_there=[told])
    assert re.search(r"\d+", told).group() == "0"
    assert dashboard.top_row() == with_march


def test_upload_names_the_lines_it_could_not_read(dashboard):
    before = dashboard.messages()
    dashboard.upload(statement(
        "03/03/2025,QWERTY TRADING,1.00,,POS",
        "someday,QWERTY TRADING,500.00,,POS",
        "05/03/2025,QWERTY TRADING,2.00,,POS",
        "06/03/2025,QWERTY TRADING,lots,,POS",
    ))

    told = dashboard.wait_for_message("Warning", already_there=before)
    assert re.search(r"\b3\b.*\b5\b", told)
    dashboard.eventually(lambda: dashboard.top_row()["Total Spent"], 333.75)


def test_upload_refuses_files_without_transactions(dashboard):
    for name, content in {
        "other.csv": "Name,Phone\nAh Seng,91234567\n",
        "headings.csv": statement(),
        "empty.csv": "",
        "picture.csv": b"\x89PNG\r\n\x1a\n\xff\xfe\x00",
    }.items():
        dashboard.open()
        dashboard.upload(content, name)
        dashboard.wait_for_message("Error")
        assert dashboard.crash() == [], name

    assert dashboard.top_row() == BOTH_MONTHS
