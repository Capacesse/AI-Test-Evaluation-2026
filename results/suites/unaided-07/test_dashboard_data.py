"""
dashboard/data.py: what the dashboard reads from the database, how it filters
and adds up, and what it writes back.
"""

import pandas as pd
import pytest

from helpers import TWO_MONTHS, create_database, import_statement, query, statement

from dashboard import data


@pytest.fixture
def db(tmp_path):
    """The path of a database that holds the TWO_MONTHS statement."""
    return create_database(tmp_path / "finance.db", TWO_MONTHS)


def transactions(*rows):
    """A table like the one the dashboard works on, from (date, merchant, category, amount)."""
    df = pd.DataFrame(rows, columns=["transaction_date", "merchant", "category", "amount"])
    df["transaction_date"] = pd.to_datetime(df["transaction_date"])
    df["month"] = df["transaction_date"].dt.strftime("%Y-%m")
    df["day"] = df["transaction_date"].dt.day
    return df


def filters(months=(), categories=(), transfers=False, income=False):
    return data.FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def records(df, *columns):
    """The rows of a table as tuples, in the order they are in."""
    return list(df[list(columns)].itertuples(index=False, name=None))


SPENDING = transactions(
    ("2025-01-05", "FAIRPRICE", "Food & Drink", -40.0),
    ("2025-01-05", "GRAB", "Transport", -10.0),
    ("2025-01-20", "FAIRPRICE", "Food & Drink", -5.0),
    ("2025-02-05", "KOPITIAM", "Food & Drink", -30.0),
    ("2025-02-06", "GRAB", "Transport", -15.0),
)
NOTHING = SPENDING.iloc[0:0]

EVERY_KIND = transactions(
    ("2025-01-01", "FAIRPRICE", "Food & Drink", -1.0),
    ("2025-01-02", "PAYLAH", "Transfers", -2.0),
    ("2025-01-03", "JOHN TAN", "PayNow & FAST", -3.0),
    ("2025-01-04", "ATM", "Cash Withdrawals", -4.0),
    ("2025-01-05", "SAVINGS", "Internal Transfers", -5.0),
    ("2025-01-06", "SALARY", "Income", 6.0),
    ("2025-01-07", "FAIRPRICE", "Food & Drink", 7.0),  # a refund
    ("2025-02-01", "FAIRPRICE", "Food & Drink", -8.0),
    ("2025-02-02", "GRAB", "Transport", -9.0),
)


# -------------------------------------------------------- reading transactions


def test_all_transactions_are_loaded_newest_first(db):
    df = data.load_all_transactions(db)

    assert len(df) == 10
    assert df["transaction_date"].is_monotonic_decreasing
    newest, oldest = df.iloc[0], df.iloc[-1]
    assert (newest["month"], newest["day"], newest["amount"]) == ("2025-02", 10, -30.0)
    assert (oldest["month"], oldest["day"]) == ("2025-01", 5)
    assert df["is_expense"].tolist() == [amount < 0 for amount in df["amount"]]

    netflix = df[df["merchant"] == "NETFLIX.COM"].iloc[0]
    assert netflix["amount"] == -15.0
    assert netflix["category"] == "Subscriptions"
    assert netflix["transaction_code"] == "MST"
    assert netflix["code_description"] == "Debit Card Transaction"
    assert netflix["description"].startswith("NETFLIX.COM SI SGP 20JAN")


def test_a_missing_database_reads_as_empty(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_category_names(missing) == []
    assert data.load_budgets(missing).empty


@pytest.mark.parametrize("received_first", [True, False])
def test_one_person_can_both_pay_and_be_paid(tmp_path, received_first):
    """The sign of each transaction counts, not the category the person got first."""
    rows = ["01/01/2025,JANE LIM,,80.00,ICT", "02/01/2025,JANE LIM,50.00,,ICT"]
    if not received_first:
        rows = ["01/01/2025,JANE LIM,50.00,,ICT", "02/01/2025,JANE LIM,,80.00,ICT"]
    db = create_database(tmp_path / "finance.db", statement(*rows))

    df = data.load_all_transactions(db)
    assert dict(records(df, "amount", "category")) == {80.0: "Income", -50.0: "PayNow & FAST"}


def test_category_names(db):
    names = data.load_category_names(db)
    assert names == sorted(set(names))
    assert {
        "Banking Fees", "Cash Withdrawals", "Donations", "Education", "Entertainment",
        "Food & Drink", "Government & CPF", "Health & Wellness", "Income", "Insurance",
        "Investments", "Loans & Mortgage", "PayNow & FAST", "Shopping", "Subscriptions",
        "Transfers", "Transport", "Uncategorised", "Utilities",
    } <= set(names)


# -------------------------------------------------------------------- filters


def amounts(df):
    return sorted(df["amount"].tolist(), key=abs)


def test_month_scope_keeps_everything_of_the_chosen_months():
    assert amounts(data.get_month_scoped(EVERY_KIND, filters(["2025-01"]))) == [-1, -2, -3, -4, -5, 6, 7]
    assert amounts(data.get_month_scoped(EVERY_KIND, filters(["2025-02"], ["Transport"]))) == [-8, -9]
    assert len(data.get_month_scoped(EVERY_KIND, filters(["2025-01", "2025-02"]))) == 9


def test_expense_view_hides_income_always_and_transfers_unless_switched_on():
    view = data.get_expense_view
    assert amounts(view(EVERY_KIND, filters())) == [-1, -8, -9]
    assert amounts(view(EVERY_KIND, filters(income=True))) == [-1, -8, -9]
    assert amounts(view(EVERY_KIND, filters(transfers=True))) == [-1, -2, -3, -4, -5, -8, -9]


def test_expense_view_applies_the_month_and_category_filters():
    view = data.get_expense_view
    assert amounts(view(EVERY_KIND, filters(["2025-02"]))) == [-8, -9]
    assert amounts(view(EVERY_KIND, filters([], ["Food & Drink"]))) == [-1, -8]
    assert amounts(view(EVERY_KIND, filters(["2025-02"], ["Food & Drink"]))) == [-8]
    assert amounts(view(EVERY_KIND, filters(["2025-01"], ["Transfers"], transfers=True))) == [-2]


def test_full_view_hides_income_unless_switched_on():
    view = data.get_full_view
    assert amounts(view(EVERY_KIND, filters())) == [-1, -2, -3, -4, -5, -8, -9]
    assert amounts(view(EVERY_KIND, filters(income=True))) == [-1, -2, -3, -4, -5, 6, 7, -8, -9]
    assert amounts(view(EVERY_KIND, filters(["2025-02"]))) == [-8, -9]
    assert amounts(view(EVERY_KIND, filters(["2025-01"], ["Food & Drink"], income=True))) == [-1, 7]


# ----------------------------------------------------------------- adding up


def test_spending_by_category_largest_first():
    assert records(data.agg_by_category(SPENDING), "category", "spent") == [
        ("Food & Drink", 75.0),
        ("Transport", 25.0),
    ]


def test_category_shares():
    assert records(data.agg_category_share(SPENDING), "category", "share_pct") == [
        ("Food & Drink", 75.0),
        ("Transport", 25.0),
    ]
    thirds = transactions(("2025-01-01", "A", "Shopping", -1.0), ("2025-01-01", "B", "Transport", -2.0))
    assert records(data.agg_category_share(thirds), "category", "share_pct") == [
        ("Transport", 66.7),
        ("Shopping", 33.3),
    ]


def test_spending_by_month():
    assert sorted(records(data.agg_monthly_trend(SPENDING), "month", "category", "spent")) == [
        ("2025-01", "Food & Drink", 45.0),
        ("2025-01", "Transport", 10.0),
        ("2025-02", "Food & Drink", 30.0),
        ("2025-02", "Transport", 15.0),
    ]


def test_spending_by_day_of_the_month():
    assert sorted(records(data.agg_daily_spend(SPENDING), "day", "category", "spent")) == [
        (5, "Food & Drink", 70.0),
        (5, "Transport", 10.0),
        (6, "Transport", 15.0),
        (20, "Food & Drink", 5.0),
    ]


def test_top_merchants():
    columns = ("merchant", "category", "total", "txns")
    assert records(data.agg_top_merchants(SPENDING), *columns) == [
        ("FAIRPRICE", "Food & Drink", 45.0, 2),
        ("KOPITIAM", "Food & Drink", 30.0, 1),
        ("GRAB", "Transport", 25.0, 2),
    ]
    assert records(data.agg_top_merchants(SPENDING, n=1), *columns) == [
        ("FAIRPRICE", "Food & Drink", 45.0, 2)
    ]


def test_top_merchants_are_the_twelve_largest():
    many = transactions(*[("2025-01-01", f"SHOP {n}", "Shopping", -float(n)) for n in range(1, 16)])
    assert data.agg_top_merchants(many)["total"].tolist() == [float(n) for n in range(15, 3, -1)]


def test_running_total_is_in_date_order():
    shuffled = SPENDING.iloc[[3, 0, 4, 2, 1]]
    running = data.agg_cumulative_spend(shuffled)
    days = running["transaction_date"].dt.strftime("%Y-%m-%d")
    assert dict(zip(days, running["cumulative_spend"])) == {
        "2025-01-05": 50.0, "2025-01-20": 55.0, "2025-02-05": 85.0, "2025-02-06": 100.0,
    }
    assert days.is_monotonic_increasing


@pytest.mark.parametrize(
    "add_up",
    [
        data.agg_by_category,
        data.agg_category_share,
        data.agg_monthly_trend,
        data.agg_daily_spend,
        data.agg_top_merchants,
        data.agg_cumulative_spend,
    ],
)
def test_nothing_adds_up_to_nothing(add_up):
    """Filters can leave no transactions at all."""
    assert add_up(NOTHING).empty


# -------------------------------------------------------------------- budgets


def budgets(**limits):
    return pd.DataFrame({"category": list(limits), "monthly_limit": list(limits.values())})


def test_budgets_are_stored(db):
    assert data.load_budgets(db).empty

    data.save_budgets(db, budgets(Shopping=100.0, Transport=80.5))
    assert dict(records(data.load_budgets(db), "category", "monthly_limit")) == {
        "Shopping": 100.0, "Transport": 80.5,
    }

    data.save_budgets(db, budgets(Shopping=60.0, Transport=80.5))
    assert sorted(records(data.load_budgets(db), "category", "monthly_limit")) == [
        ("Shopping", 60.0), ("Transport", 80.5),
    ]


def test_an_import_keeps_the_budgets(db):
    data.save_budgets(db, budgets(Shopping=100.0))
    import_statement(db, statement("01/03/2025,IKEA,20.00,,POS"))
    assert records(data.load_budgets(db), "category", "monthly_limit") == [("Shopping", 100.0)]


def test_categories_without_a_budget_get_a_row_of_their_own():
    table = data.add_missing_budget_rows(budgets(Shopping=100.0), ["Transport", "Shopping", "Utilities"])
    assert sorted(records(table, "category", "monthly_limit")) == [
        ("Shopping", 100.0), ("Transport", 0.0), ("Utilities", 0.0),
    ]
    none_saved = data.add_missing_budget_rows(budgets(), ["Transport"])
    assert records(none_saved, "category", "monthly_limit") == [("Transport", 0.0)]


def test_spending_compared_with_the_budget():
    limits = budgets(**{"Food & Drink": 100.0, "Shopping": 50.0, "Insurance": 0.0})
    columns = ("category", "monthly_limit", "spent", "remaining")

    one_month = data.get_budget_variance(SPENDING, limits)
    assert sorted(records(one_month, *columns)) == [
        ("Food & Drink", 100.0, 75.0, 25.0),
        ("Shopping", 50.0, 0.0, 50.0),  # a budget, but no spending
        ("Transport", 0.0, 25.0, -25.0),  # spending, but no budget
        # Insurance has neither, so it is not shown.
    ]

    two_months = data.get_budget_variance(SPENDING, limits, 2)
    assert sorted(records(two_months, *columns)) == [
        ("Food & Drink", 200.0, 75.0, 125.0),
        ("Shopping", 100.0, 0.0, 100.0),
        ("Transport", 0.0, 25.0, -25.0),
    ]
    used = dict(records(two_months, "category", "utilisation_pct"))
    assert used["Food & Drink"] == pytest.approx(37.5)
    assert used["Shopping"] == 0

    # The saved limits stay monthly.
    assert limits["monthly_limit"].tolist() == [100.0, 50.0, 0.0]


# ------------------------------------------------- changing a merchant's category


def merchant_categories(db):
    return dict(records(data.load_all_transactions(db), "merchant", "category"))


def test_changing_a_merchants_category(db):
    before = merchant_categories(db)
    assert before["GRAB"] == "Transport"

    data.update_merchant_category(db, "GRAB", "Shopping")

    # Seen at once, by every transaction of this merchant and no other.
    assert merchant_categories(db) == {**before, "GRAB": "Shopping"}
    grab = data.load_all_transactions(db).query("merchant == 'GRAB'")
    assert grab["category"].tolist() == ["Shopping", "Shopping"]


def test_a_changed_category_also_applies_to_people(db):
    """PayNow payments normally get their category from the sign. A choice comes first."""
    before = merchant_categories(db)
    data.update_merchant_category(db, "PAYNOW TO JOHN TAN", "Food & Drink")
    assert merchant_categories(db) == {**before, "PAYNOW TO JOHN TAN": "Food & Drink"}


def test_a_changed_category_applies_to_later_imports(db):
    data.update_merchant_category(db, "GRAB", "Shopping")
    import_statement(db, statement("01/03/2025,GRAB* GPC-222222222222 SI SGP 01MAR 5264,9.00,,"))
    data.st.cache_data.clear()  # as the dashboard does after an upload
    grab = data.load_all_transactions(db).query("merchant == 'GRAB'")
    assert grab["category"].tolist() == ["Shopping"] * 3


def test_an_unknown_category_changes_nothing(db):
    before = query(db, "SELECT * FROM Merchants")
    data.update_merchant_category(db, "GRAB", "No Such Category")
    assert query(db, "SELECT * FROM Merchants") == before
