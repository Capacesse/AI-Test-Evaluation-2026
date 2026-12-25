"""Loading, filtering and adding up transactions (dashboard/data.py)."""

import sqlite3
from contextlib import closing

import pandas as pd
import pytest

from helpers import build_database, count_transactions, import_statement, query, statement

from dashboard.data import (
    FilterState,
    add_missing_budget_rows,
    agg_by_category,
    agg_category_share,
    agg_cumulative_spend,
    agg_daily_spend,
    agg_monthly_trend,
    agg_top_merchants,
    get_budget_variance,
    get_expense_view,
    get_full_view,
    get_month_scoped,
    load_all_transactions,
    load_budgets,
    load_category_names,
    save_budgets,
    update_merchant_category,
)


# ---------------------------------------------------------------- example data

def make_transactions(*rows) -> pd.DataFrame:
    """Transactions as the app loads them. A row is (date, amount, merchant, category)."""
    df = pd.DataFrame(rows, columns=["transaction_date", "amount", "merchant", "category"])
    df["transaction_date"] = pd.to_datetime(df["transaction_date"])
    df["description"] = df["merchant"] + " SGP"
    df["transaction_code"] = "POS"
    df["month"] = df["transaction_date"].dt.strftime("%Y-%m")
    df["day"] = df["transaction_date"].dt.day
    df["is_expense"] = df["amount"] < 0
    return df


@pytest.fixture
def transactions():
    return make_transactions(
        ("2025-02-20", 25.0, "JANE LIM", "Income"),
        ("2025-02-14", -40.0, "CAFE", "Food & Drink"),
        ("2025-02-14", -5.0, "BUS", "Transport"),
        ("2025-02-03", -70.0, "JANE LIM", "PayNow & FAST"),
        ("2025-01-31", -300.0, "ATM", "Cash Withdrawals"),
        ("2025-01-25", 3000.0, "EMPLOYER", "Income"),
        ("2025-01-14", -10.0, "CAFE", "Food & Drink"),
        ("2025-01-14", -20.0, "GROCER", "Food & Drink"),
        ("2025-01-10", -80.0, "WALLET", "Transfers"),
        ("2025-01-09", -90.0, "OWN ACCOUNT", "Internal Transfers"),
    )


@pytest.fixture
def expenses(transactions):
    """The rows that the spending charts show at first: five with transfers and income hidden."""
    return get_expense_view(transactions, filters())


def filters(months=("2025-01", "2025-02"), categories=(), transfers=False, income=False):
    return FilterState(
        selected_months=list(months), selected_categories=list(categories),
        show_transfers=transfers, show_income=income,
    )


def table(df, *columns):
    """The rows of a table, sorted, so that a test does not depend on their order."""
    return sorted(df[list(columns)].itertuples(index=False, name=None))


# ---------------------------------------------------------------- loading

@pytest.fixture
def db(tmp_path):
    path = tmp_path / "finance.db"
    build_database(path, statement(
        ("28/02/2025", "FAIRPRICE", "12.50", "", "POS"),
        ("05/01/2025", "FAIRPRICE XTRA", "7.50", "", "POS"),
        ("06/01/2025", "JANE LIM", "", "100.00", "ICT"),
        ("07/01/2025", "JANE LIM", "40.00", "", "ICT"),
        ("15/03/2025", "MYSTERY", "3.00", "", ""),
    ))
    return str(path)


def test_transactions_are_loaded_newest_first(db):
    df = load_all_transactions(db)

    assert df["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-03-15", "2025-02-28", "2025-01-07", "2025-01-06", "2025-01-05",
    ]
    assert df["amount"].tolist() == [-3.00, -12.50, -40.00, 100.00, -7.50]
    assert df["merchant"].tolist() == ["MYSTERY", "FAIRPRICE", "JANE LIM", "JANE LIM", "FAIRPRICE"]
    assert df["month"].tolist() == ["2025-03", "2025-02", "2025-01", "2025-01", "2025-01"]
    assert df["day"].tolist() == [15, 28, 7, 6, 5]
    assert df["is_expense"].tolist() == [True, True, True, False, True]
    assert df["transaction_code"].isna().tolist() == [True, False, False, False, False]


def test_money_to_and_from_one_person_gets_a_category_for_each_direction(db):
    df = load_all_transactions(db)

    assert table(df, "amount", "merchant", "category") == [
        (-40.00, "JANE LIM", "PayNow & FAST"),
        (-12.50, "FAIRPRICE", "Food & Drink"),
        (-7.50, "FAIRPRICE", "Food & Drink"),
        (-3.00, "MYSTERY", "Uncategorised"),
        (100.00, "JANE LIM", "Income"),
    ]


@pytest.mark.parametrize("first, second", [("5.00", ""), ("", "5.00")], ids=["paid", "received"])
def test_the_direction_of_the_first_payment_does_not_matter(tmp_path, first, second):
    path = tmp_path / "finance.db"
    build_database(path, statement(("01/01/2025", "BOB", first, second, "ICT")))
    import_statement(path, statement(("02/01/2025", "BOB", second, first, "ICT")))

    assert table(load_all_transactions(str(path)), "amount", "category") == [
        (-5.00, "PayNow & FAST"), (5.00, "Income"),
    ]


def test_a_missing_database_is_reported_as_empty_and_is_not_created(tmp_path):
    path = tmp_path / "nothing.db"

    assert load_all_transactions(str(path)).empty
    assert load_category_names(str(path)) == []
    assert load_budgets(str(path)).empty
    assert list(load_budgets(str(path)).columns) == ["category", "monthly_limit"]
    assert not path.exists()


def test_category_names_are_sorted_for_the_menu(db):
    names = load_category_names(db)

    assert names == sorted(names)
    assert {"Food & Drink", "Transport", "Income", "Uncategorised"} <= set(names)
    assert len(names) == len(set(names)) == query(db, "SELECT COUNT(*) FROM Categories")[0][0]


# ---------------------------------------------------------------- changing a category

def test_a_category_change_applies_to_every_transaction_of_the_merchant(db):
    load_all_transactions(db)       # fill the cache, as the page does before the change

    update_merchant_category(db, "FAIRPRICE", "Shopping")

    df = load_all_transactions(db)
    assert table(df, "merchant", "amount", "category") == [
        ("FAIRPRICE", -12.50, "Shopping"),
        ("FAIRPRICE", -7.50, "Shopping"),
        ("JANE LIM", -40.00, "PayNow & FAST"),
        ("JANE LIM", 100.00, "Income"),
        ("MYSTERY", -3.00, "Uncategorised"),
    ]


def test_a_category_chosen_for_a_person_is_used_for_both_directions(db):
    update_merchant_category(db, "JANE LIM", "Entertainment")

    df = load_all_transactions(db)
    assert set(df.loc[df["merchant"] == "JANE LIM", "category"]) == {"Entertainment"}


def test_a_merchant_with_a_longer_name_keeps_its_category(tmp_path):
    path = str(tmp_path / "finance.db")
    build_database(path, statement(
        ("05/01/2025", "GRAB", "5.00", "", ""),
        ("06/01/2025", "GRAB FOOD", "6.00", "", ""),
        ("07/01/2025", "MY GRAB", "7.00", "", ""),
    ))

    update_merchant_category(path, "GRAB", "Shopping")

    assert table(load_all_transactions(path), "merchant", "category") == [
        ("GRAB", "Shopping"), ("GRAB FOOD", "Food & Drink"), ("MY GRAB", "Transport"),
    ]


def test_a_change_to_a_category_that_does_not_exist_is_ignored(db):
    before = table(load_all_transactions(db), "merchant", "category")

    update_merchant_category(db, "FAIRPRICE", "No Such Category")

    assert table(load_all_transactions(db), "merchant", "category") == before


# ---------------------------------------------------------------- the filters

def test_months_are_filtered(transactions):
    january = get_month_scoped(transactions, filters(months=["2025-01"]))

    assert set(january["month"]) == {"2025-01"}
    assert january["amount"].sum() == 3000 - 300 - 10 - 20 - 80 - 90
    assert len(get_month_scoped(transactions, filters())) == 10


def test_transfers_and_income_are_hidden_from_spending(transactions):
    assert table(get_expense_view(transactions, filters()), "merchant", "amount") == [
        ("BUS", -5.0), ("CAFE", -40.0), ("CAFE", -10.0), ("GROCER", -20.0),
    ]


def test_transfers_can_be_switched_on(transactions):
    shown = get_expense_view(transactions, filters(transfers=True))

    assert table(shown, "category", "amount") == [
        ("Cash Withdrawals", -300.0), ("Food & Drink", -40.0), ("Food & Drink", -20.0),
        ("Food & Drink", -10.0), ("Internal Transfers", -90.0), ("PayNow & FAST", -70.0),
        ("Transfers", -80.0), ("Transport", -5.0),
    ]


def test_income_is_never_spending(transactions):
    shown = get_expense_view(transactions, filters(transfers=True, income=True))

    assert (shown["amount"] < 0).all()


def test_spending_is_filtered_by_month_and_category(transactions):
    shown = get_expense_view(
        transactions, filters(months=["2025-02"], categories=["Food & Drink", "Income"]))

    assert table(shown, "merchant", "amount") == [("CAFE", -40.0)]


def test_the_log_hides_income_until_it_is_switched_on(transactions):
    without = get_full_view(transactions, filters())
    assert len(without) == 8 and (without["amount"] < 0).all()

    assert len(get_full_view(transactions, filters(income=True))) == 10


def test_the_log_is_filtered_by_month_and_category(transactions):
    shown = get_full_view(
        transactions,
        filters(months=["2025-02"], categories=["Income", "Transport"], income=True))

    assert table(shown, "merchant", "amount") == [("BUS", -5.0), ("JANE LIM", 25.0)]


def test_nothing_selected_means_everything(transactions):
    nothing = filters(months=[], categories=[], transfers=True, income=True)

    assert len(get_month_scoped(transactions, nothing)) == 10
    assert len(get_full_view(transactions, nothing)) == 10
    assert len(get_expense_view(transactions, nothing)) == 8


# ---------------------------------------------------------------- the totals behind the charts

def test_spending_by_category(expenses):
    result = agg_by_category(expenses)

    assert result[["category", "spent"]].values.tolist() == [
        ["Food & Drink", 70.0], ["Transport", 5.0],
    ]


def test_the_largest_category_comes_first():
    result = agg_by_category(make_transactions(
        ("2025-01-01", -1.0, "A", "Transport"),
        ("2025-01-01", -30.0, "B", "Utilities"),
        ("2025-01-01", -20.0, "C", "Shopping"),
    ))

    assert result["category"].tolist() == ["Utilities", "Shopping", "Transport"]


def test_category_shares_are_percentages_of_the_total():
    result = agg_category_share(make_transactions(
        ("2025-01-01", -10.0, "A", "Transport"),
        ("2025-01-02", -20.0, "B", "Utilities"),
        ("2025-01-03", -30.0, "C", "Shopping"),
    ))

    assert table(result, "category", "share_pct") == [
        ("Shopping", 50.0), ("Transport", 16.7), ("Utilities", 33.3),
    ]


def test_spending_by_month(expenses):
    assert table(agg_monthly_trend(expenses), "month", "category", "spent") == [
        ("2025-01", "Food & Drink", 30.0),
        ("2025-02", "Food & Drink", 40.0),
        ("2025-02", "Transport", 5.0),
    ]


def test_spending_by_day_of_the_month(expenses):
    # Day 14 of January and of February are added up.
    assert table(agg_daily_spend(expenses), "day", "category", "spent") == [
        (14, "Food & Drink", 70.0),
        (14, "Transport", 5.0),
    ]


def test_top_merchants(expenses):
    result = agg_top_merchants(expenses)

    assert result[["merchant", "category", "total", "txns"]].values.tolist() == [
        ["CAFE", "Food & Drink", 50.0, 2],
        ["GROCER", "Food & Drink", 20.0, 1],
        ["BUS", "Transport", 5.0, 1],
    ]
    assert agg_top_merchants(expenses, n=2)["merchant"].tolist() == ["CAFE", "GROCER"]


def test_two_payments_of_the_same_amount_count_as_two():
    result = agg_top_merchants(make_transactions(
        ("2025-01-01", -5.0, "BUS", "Transport"), ("2025-01-02", -5.0, "BUS", "Transport")))

    assert result[["merchant", "total", "txns"]].values.tolist() == [["BUS", 10.0, 2]]


def test_the_twelve_largest_merchants_are_kept():
    many = make_transactions(
        *[("2025-01-01", -float(n), f"SHOP {n}", "Shopping") for n in range(1, 21)])

    assert agg_top_merchants(many)["total"].tolist() == [float(n) for n in range(20, 8, -1)]


def test_the_running_total_is_in_date_order(expenses):
    result = agg_cumulative_spend(expenses)

    assert result["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-14", "2025-02-14",
    ]
    assert result["cumulative_spend"].tolist() == [30.0, 75.0]


def test_the_totals_work_when_nothing_is_shown(transactions):
    nothing = get_expense_view(transactions, filters(months=["1999-01"]))

    for total in (agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
                  agg_top_merchants, agg_cumulative_spend):
        assert total(nothing).empty, total.__name__


# ---------------------------------------------------------------- budgets

def limits(**amounts) -> pd.DataFrame:
    return pd.DataFrame({
        "category": list(amounts), "monthly_limit": [float(a) for a in amounts.values()],
    })


def test_budgets_are_saved_and_loaded(db):
    assert load_budgets(db).empty

    save_budgets(db, limits(Transport=80, Shopping=120.5))
    assert table(load_budgets(db), "category", "monthly_limit") == [
        ("Shopping", 120.5), ("Transport", 80.0),
    ]

    save_budgets(db, limits(Transport=95, Utilities=60))      # replaces the earlier ones
    assert table(load_budgets(db), "category", "monthly_limit") == [
        ("Transport", 95.0), ("Utilities", 60.0),
    ]
    assert count_transactions(db) == 5


def test_budgets_survive_a_later_import(db):
    save_budgets(db, limits(Transport=80))

    import_statement(db, statement(("01/04/2025", "NEW SHOP", "1.00", "", "POS")))

    assert table(load_budgets(db), "category", "monthly_limit") == [("Transport", 80.0)]


def test_an_older_database_without_budgets_still_opens(db):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE Budgets")
        conn.commit()

    result = load_budgets(db)

    assert result.empty and list(result.columns) == ["category", "monthly_limit"]


def test_the_budget_table_lists_every_spending_category_once():
    result = add_missing_budget_rows(
        limits(Transport=80, Utilities=60), ["Shopping", "Transport", "Education"])

    assert table(result, "category", "monthly_limit") == [
        ("Education", 0.0), ("Shopping", 0.0), ("Transport", 80.0), ("Utilities", 60.0),
    ]
    # The first time, there are no budgets at all.
    first = add_missing_budget_rows(limits(), ["Shopping"])
    assert table(first, "category", "monthly_limit") == [("Shopping", 0.0)]


@pytest.fixture
def quarter():
    """Three months of spending."""
    return make_transactions(
        ("2025-01-05", -100.0, "A", "Transport"),
        ("2025-02-05", -50.0, "A", "Transport"),
        ("2025-03-05", -400.0, "B", "Shopping"),
        ("2025-03-06", -20.0, "C", "Education"),
    )


def test_spending_is_compared_with_the_limit_for_all_months_shown(quarter):
    budgets = limits(Transport=100, Shopping=100, Utilities=40, Donations=0)

    result = get_budget_variance(quarter, budgets, months=3)

    rows = {r.category: (r.monthly_limit, r.spent, r.remaining) for r in result.itertuples()}
    assert rows == {
        "Transport": (300.0, 150.0, 150.0),
        "Shopping": (300.0, 400.0, -100.0),
        "Utilities": (120.0, 0.0, 120.0),       # a limit, but no spending yet
        "Education": (0.0, 20.0, -20.0),        # spending, but no limit yet
    }
    used = dict(zip(result["category"], result["utilisation_pct"]))
    assert used["Transport"] == pytest.approx(50.0)
    assert used["Shopping"] == pytest.approx(400 / 3)
    assert used["Utilities"] == 0


def test_one_month_uses_the_limit_as_it_is(quarter):
    february = quarter[quarter["month"] == "2025-02"]

    for result in (get_budget_variance(february, limits(Transport=100), 1),
                   get_budget_variance(february, limits(Transport=100))):
        assert table(result, "category", "monthly_limit", "spent") == [("Transport", 100.0, 50.0)]


def test_the_comparison_does_not_change_the_saved_limits(quarter):
    budgets = limits(Transport=100)

    get_budget_variance(quarter, budgets, months=3)

    assert budgets["monthly_limit"].tolist() == [100.0]
