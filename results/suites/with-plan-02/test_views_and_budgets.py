"""dashboard/data.py: filters, totals behind the charts, budgets and category changes."""

import sqlite3

import pandas as pd
import pytest

from dashboard import data
from dashboard.data import FilterState
from helpers import (
    THREE_MONTHS, all_transactions, dump, import_statement, into, new_database, out, statement,
    stored,
)

ALL_MONTHS = ["2025-01", "2025-02", "2025-03"]
ALL_CATEGORIES = [
    "Cash Withdrawals", "Food & Drink", "Income", "PayNow & FAST", "Shopping", "Subscriptions",
    "Transport", "Uncategorised",
]


@pytest.fixture(scope="module")
def df(tmp_path_factory):
    return all_transactions(
        new_database(tmp_path_factory.mktemp("views") / "f.db", *THREE_MONTHS)
    )


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "f.db", *THREE_MONTHS)


def chosen(months=ALL_MONTHS, categories=ALL_CATEGORIES, transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def total(view) -> float:
    return round(view["amount"].sum(), 2)


def as_dict(frame, keys, value) -> dict:
    keys = frame[keys].itertuples(index=False, name=None) if isinstance(keys, list) else frame[keys]
    return {k: round(v, 2) for k, v in zip(keys, frame[value], strict=True)}


# ---------------------------------------------------------------- reading the database

def test_what_is_read_for_each_transaction(df):
    row = df[df["merchant"] == "SPOTIFY"].iloc[0]

    assert (row["month"], row["day"], row["is_expense"]) == ("2025-03", 31, True)
    assert (row["amount"], row["category"], row["transaction_code"]) == (-9.99, "Subscriptions", "MST")
    assert not df[df["merchant"] == "ACME PAYROLL"].iloc[0]["is_expense"]
    assert len(df) == 11


def test_the_newest_transactions_come_first(df):
    assert df["transaction_date"].is_monotonic_decreasing


def test_reading_a_missing_database_gives_nothing_and_makes_no_file(tmp_path):
    missing = tmp_path / "missing.db"

    assert data.load_all_transactions(str(missing)).empty
    assert data.load_category_names(str(missing)) == []
    assert data.load_budgets(str(missing)).empty
    assert not missing.exists()


def test_every_category_can_be_chosen(db):
    names = data.load_category_names(db)

    assert names == sorted(names)
    assert set(ALL_CATEGORIES) | {"Insurance", "Transfers", "Utilities"} <= set(names)


# ---------------------------------------------------------------- months

@pytest.mark.parametrize("months, everything, spending", [
    (["2025-01"], 2929.50, -30.50),
    (["2025-02"], -150.25, -75.25),
    (["2025-01", "2025-03"], 2883.76, -76.24),
    (ALL_MONTHS, 2733.51, -151.49),
    ([], 2733.51, -151.49),  # no month chosen means no month filter
])
def test_months(df, months, everything, spending):
    assert total(data.get_month_scoped(df, chosen(months))) == everything
    assert total(data.get_expense_view(df, chosen(months))) == spending
    assert total(data.get_full_view(df, chosen(months, income=True))) == everything


def test_a_month_without_transactions_shows_nothing(df):
    for view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        assert view(df, chosen(["2024-12"])).empty


# ---------------------------------------------------------------- categories

@pytest.mark.parametrize("category, amount", [
    ("Food & Drink", 51.25), ("Transport", 25.25), ("Shopping", 60.00), ("Subscriptions", 9.99),
    ("Uncategorised", 5.00), ("Income", 0.00), ("Cash Withdrawals", 0.00),
])
def test_removing_a_category_lowers_spending_by_exactly_that_category(df, category, amount):
    others = [c for c in ALL_CATEGORIES if c != category]

    assert total(data.get_expense_view(df, chosen(categories=others))) == round(-151.49 + amount, 2)
    # The top row covers the whole month, whatever categories are chosen.
    assert total(data.get_month_scoped(df, chosen(categories=others))) == 2733.51


def test_no_category_chosen_means_no_category_filter(df):
    assert total(data.get_expense_view(df, chosen(categories=[]))) == -151.49


# ---------------------------------------------------------------- transfers and income

@pytest.mark.parametrize("transfers, income, spending, rows", [
    (False, False, -151.49, 7),
    (True, False, -291.49, 9),
    (False, True, -151.49, 7),
    (True, True, -291.49, 9),
])
def test_transfers_are_hidden_from_spending_until_switched_on(df, transfers, income, spending, rows):
    view = data.get_expense_view(df, chosen(transfers=transfers, income=income))

    assert (total(view), len(view)) == (spending, rows)
    assert "Income" not in set(view["category"])


def test_income_is_hidden_from_the_log_until_switched_on(df):
    without, with_income = (
        data.get_full_view(df, chosen(income=income)) for income in (False, True)
    )

    assert (total(without), len(without)) == (-291.49, 9)
    assert (total(with_income), len(with_income)) == (2733.51, 11)


@pytest.mark.parametrize("category", [
    "Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers",
])
def test_every_kind_of_transfer_is_hidden(category):
    df = pd.DataFrame({
        "month": ["2025-01"] * 2, "category": [category, "Shopping"], "amount": [-7.0, -1.0],
    })

    assert total(data.get_expense_view(df, chosen(categories=[]))) == -1.0
    assert total(data.get_expense_view(df, chosen(categories=[], transfers=True))) == -8.0


# ---------------------------------------------------------------- the numbers behind the charts

@pytest.fixture(scope="module")
def spending(df):
    return data.get_expense_view(df, chosen())


def test_spending_by_category(spending):
    by_category = data.agg_by_category(spending)

    assert as_dict(by_category, "category", "spent") == {
        "Shopping": 60.00, "Food & Drink": 51.25, "Transport": 25.25, "Subscriptions": 9.99,
        "Uncategorised": 5.00,
    }
    assert by_category["spent"].is_monotonic_decreasing


def test_share_of_spending(spending):
    assert as_dict(data.agg_category_share(spending), "category", "share_pct") == {
        "Shopping": 39.6, "Food & Drink": 33.8, "Transport": 16.7, "Subscriptions": 6.6,
        "Uncategorised": 3.3,
    }


def test_spending_by_month(spending):
    assert as_dict(data.agg_monthly_trend(spending), ["month", "category"], "spent") == {
        ("2025-01", "Food & Drink"): 20.50, ("2025-01", "Transport"): 10.00,
        ("2025-02", "Shopping"): 60.00, ("2025-02", "Transport"): 15.25,
        ("2025-03", "Food & Drink"): 30.75, ("2025-03", "Subscriptions"): 9.99,
        ("2025-03", "Uncategorised"): 5.00,
    }


def test_spending_by_day_of_the_month(spending):
    assert as_dict(data.agg_daily_spend(spending), ["day", "category"], "spent") == {
        (1, "Food & Drink"): 30.75, (5, "Transport"): 25.25, (6, "Food & Drink"): 20.50,
        (14, "Shopping"): 60.00, (31, "Subscriptions"): 9.99, (31, "Uncategorised"): 5.00,
    }


def test_top_merchants(spending):
    top = data.agg_top_merchants(spending)

    assert list(top[["merchant", "txns"]].itertuples(index=False, name=None)) == [
        ("ZARA ORCHARD", 1), ("FAIRPRICE", 2), ("GRAB", 2), ("SPOTIFY", 1), ("QXJ TRADING", 1),
    ]
    assert [round(t, 2) for t in top["total"]] == [60.00, 51.25, 25.25, 9.99, 5.00]


def test_only_the_largest_merchants_are_shown():
    df = pd.DataFrame({
        "merchant": [f"SHOP {n}" for n in range(1, 16)], "category": "Shopping",
        "amount": [-float(n) for n in range(1, 16)],
    })

    assert list(data.agg_top_merchants(df)["merchant"]) == [f"SHOP {n}" for n in range(15, 3, -1)]
    assert list(data.agg_top_merchants(df, n=2)["merchant"]) == ["SHOP 15", "SHOP 14"]


def test_the_running_total(spending):
    running = data.agg_cumulative_spend(spending)

    assert [f"{d:%d/%m}" for d in running["transaction_date"]] == [
        "05/01", "06/01", "05/02", "14/02", "01/03", "31/03",
    ]
    assert [round(v, 2) for v in running["cumulative_spend"]] == [
        10.00, 30.50, 45.75, 105.75, 136.50, 151.49,
    ]


@pytest.mark.parametrize("sum_up", [
    data.agg_by_category, data.agg_category_share, data.agg_monthly_trend, data.agg_daily_spend,
    data.agg_top_merchants, data.agg_cumulative_spend,
])
def test_nothing_to_show_is_not_an_error(df, sum_up):
    assert sum_up(data.get_expense_view(df, chosen(["2024-12"]))).empty


# ---------------------------------------------------------------- budgets: saving

def budget_table(limits: dict) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": list(limits.values())})


def saved_budgets(db) -> dict:
    df = data.load_budgets(db)
    return {c: None if pd.isna(v) else v for c, v in zip(df["category"], df["monthly_limit"])}


def test_a_new_database_has_no_budgets(db):
    assert saved_budgets(db) == {}


def test_limits_are_stored_as_given(db):
    limits = {"Transport": 0.0, "Food & Drink": 250.75, "Shopping": 1234567.89, "Utilities": None}

    data.save_budgets(db, budget_table(limits))

    assert saved_budgets(db) == limits


def test_saving_again_replaces_the_earlier_limits_and_nothing_else(db):
    before = dump(db)
    data.save_budgets(db, budget_table({"Transport": 100.0, "Shopping": 50.0}))
    data.save_budgets(db, budget_table({"Transport": 120.0, "Shopping": 50.0}))

    after = dump(db)
    assert sorted(after.pop("Budgets")) == [("Shopping", 50.0), ("Transport", 120.0)]
    before.pop("Budgets")
    assert after == before


def test_an_upload_keeps_the_budgets(db):
    data.save_budgets(db, budget_table({"Transport": 100.0}))
    import_statement(db, statement(out("01/04/2025", "GRAB", "5.00")))

    assert saved_budgets(db) == {"Transport": 100.0}


def test_a_database_from_before_budgets_existed_can_be_read(db):
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()

    assert saved_budgets(db) == {}
    data.save_budgets(db, budget_table({"Transport": 100.0}))
    assert saved_budgets(db) == {"Transport": 100.0}


def test_the_table_lists_every_spending_category_once():
    table = data.add_missing_budget_rows(
        budget_table({"Transport": 100.0, "Education": 30.0}), ["Transport", "Shopping"]
    )

    # Education stays, although nothing is spent on it now.
    assert as_dict(table, "category", "monthly_limit") == {
        "Transport": 100.0, "Education": 30.0, "Shopping": 0.0,
    }
    assert len(table) == 3


def test_the_table_works_before_any_budget_is_saved(db):
    table = data.add_missing_budget_rows(data.load_budgets(db), ["Transport", "Shopping"])

    assert as_dict(table, "category", "monthly_limit") == {"Transport": 0.0, "Shopping": 0.0}


# ---------------------------------------------------------------- budgets: comparing with spending

def compare(spent: dict, limits: dict, months=1) -> dict:
    """category -> (spent, limit, remaining) from the numbers behind the budget chart"""
    expenses = pd.DataFrame({"category": list(spent), "amount": [-float(a) for a in spent.values()]})
    result = data.get_budget_variance(expenses, budget_table(limits), months)
    return {
        r.category: (round(r.spent, 2), round(r.monthly_limit, 2), round(r.remaining, 2))
        for r in result.itertuples()
    }


@pytest.mark.parametrize("spent, remaining", [(49.99, 0.01), (50.00, 0.00), (50.01, -0.01)])
def test_just_under_exactly_on_and_just_over_a_limit(spent, remaining):
    assert compare({"Transport": spent}, {"Transport": 50.0}) == {
        "Transport": (spent, 50.0, remaining)
    }


def test_the_share_of_a_limit_that_is_used():
    expenses = pd.DataFrame({"category": ["Transport"] * 2, "amount": [-30.0, -45.0]})
    result = data.get_budget_variance(expenses, budget_table({"Transport": 50.0}))
    assert result["utilisation_pct"].tolist() == [150.0]


@pytest.mark.parametrize("months, limit", [(1, 40.0), (2, 80.0), (12, 480.0)])
def test_the_limit_is_multiplied_by_the_months_shown(months, limit):
    assert compare({"Transport": 60.0}, {"Transport": 40.0}, months) == {
        "Transport": (60.0, limit, limit - 60.0)
    }


def test_a_budget_with_no_spending_and_spending_with_no_budget():
    assert compare({"Shopping": 60.0}, {"Transport": 40.0}) == {
        "Transport": (0.0, 40.0, 40.0), "Shopping": (60.0, 0.0, -60.0),
    }


@pytest.mark.parametrize("no_limit", [0.0, None])
def test_a_zero_or_cleared_limit_counts_as_no_budget(no_limit):
    assert compare({"Shopping": 60.0}, {"Shopping": no_limit, "Transport": no_limit}) == {
        "Shopping": (60.0, 0.0, -60.0)
    }


def test_comparing_does_not_change_the_saved_limits():
    limits = budget_table({"Transport": 40.0})
    data.get_budget_variance(pd.DataFrame({"category": ["Transport"], "amount": [-1.0]}), limits, 3)
    assert limits["monthly_limit"].tolist() == [40.0]


# ---------------------------------------------------------------- changing a category

def categories(db) -> dict:
    return {(merchant, amount): category for _, amount, merchant, category in stored(db)}


def test_a_change_moves_every_transaction_of_that_merchant_and_no_other(db):
    import_statement(db, statement(out("02/03/2025", "COMFORT DELGRO", "7.00")))
    before = categories(db)

    data.update_merchant_category(db, "GRAB", "Shopping")

    changed = {("GRAB", -10.00): "Shopping", ("GRAB", -15.25): "Shopping"}
    assert categories(db) == before | changed
    assert before[("COMFORT DELGRO", -7.00)] == "Transport"


def test_a_change_is_seen_at_once(db):
    """The transactions are cached for a minute. A change must not wait for that."""
    data.load_all_transactions(db)

    data.update_merchant_category(db, "GRAB", "Shopping")
    seen = data.load_all_transactions(db)

    assert set(seen[seen["merchant"] == "GRAB"]["category"]) == {"Shopping"}


def test_a_person_paid_both_ways_can_be_moved_to_a_spending_category(db):
    data.update_merchant_category(db, "JOHN TAN", "Food & Drink")

    assert categories(db)[("JOHN TAN", -40.00)] == "Food & Drink"
    assert categories(db)[("JOHN TAN", 25.00)] == "Food & Drink"


def test_later_uploads_keep_a_changed_category(db):
    data.update_merchant_category(db, "GRAB", "Shopping")

    import_statement(db, statement(
        out("05/04/2025", "GRAB* GPC-333333333333 SI SGP 05APR 5264-7110-0000-0000", "8.00"),
        into("06/04/2025", "NEW FRIEND", "3.00", "ICT"),
    ))

    assert categories(db)[("GRAB", -8.00)] == "Shopping"
    assert categories(db)[("GRAB", -10.00)] == "Shopping"


@pytest.mark.parametrize("merchant, category", [
    ("GRAB", "No Such Category"), ("NO SUCH SHOP", "Shopping"),
])
def test_an_unknown_name_changes_nothing(db, merchant, category):
    before = dump(db)
    data.update_merchant_category(db, merchant, category)
    assert dump(db) == before
