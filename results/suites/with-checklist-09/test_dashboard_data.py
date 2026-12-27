"""The figures behind the dashboard: dashboard/data.py."""

import pandas as pd
import pytest

from helpers import (
    categories_of, connect, create_database, create_ledger, import_statement, query, statement, stored,
)
from dashboard import data
from dashboard.data import FilterState

JAN, FEB = "2025-01", "2025-02"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "finance.db"
    create_ledger(path)
    return str(path)


@pytest.fixture
def ledger(db):
    return data.load_all_transactions(db)


def state(months=(JAN, FEB), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def pairs(df, key, value):
    """Two columns of a table as {key: value}, in the table's order."""
    return dict(zip(df[key], df[value].round(2)))


# Loading ----------------------------------------------------------------------------

def test_every_transaction_is_loaded_with_its_details(ledger):
    assert len(ledger) == 12
    newest = ledger[ledger["description"] == "ZZYZX TRADING"].iloc[0]
    assert newest["transaction_date"] == pd.Timestamp("2025-02-12")
    assert newest["amount"] == -12.25
    assert (newest["merchant"], newest["category"]) == ("ZZYZX TRADING", "Uncategorised")
    assert (newest["month"], newest["day"], newest["is_expense"]) == (FEB, 12, True)
    salary = ledger[ledger["merchant"] == "SALARY CREDIT"].iloc[0]
    assert (salary["amount"], salary["month"], salary["is_expense"]) == (3000, JAN, False)


def test_transactions_are_listed_newest_first(ledger):
    assert ledger["transaction_date"].is_monotonic_decreasing


def test_a_transaction_without_a_code_is_not_lost(ledger):
    assert ledger["transaction_code"].isna().sum() == 4
    assert set(ledger[ledger["transaction_code"] == "AWL"]["code_description"]) == {"Cash Withdrawal"}


@pytest.mark.parametrize("first, second", [
    (("60.00", ""), ("", "25.00")),
    (("", "25.00"), ("60.00", "")),
])
def test_two_way_codes_follow_the_sign_of_each_transaction(tmp_path, first, second):
    db = tmp_path / "two_way.db"
    create_ledger(db, statement(
        ("08/02/2025", "JOHN TAN", *first, "ICT"),
        ("09/02/2025", "JOHN TAN", *second, "ICT"),
    ))
    df = data.load_all_transactions(str(db))
    assert pairs(df, "category", "amount") == {"Income": 25, "PayNow & FAST": -60}


def test_a_two_way_transaction_keeps_a_category_chosen_by_the_user(db):
    data.update_merchant_category(db, "JOHN TAN", "Food & Drink")
    df = data.load_all_transactions(db)
    assert set(df[df["merchant"] == "JOHN TAN"]["category"]) == {"Food & Drink"}


def test_a_missing_database_loads_as_empty_and_is_not_created(tmp_path):
    missing = tmp_path / "missing.db"
    assert data.load_all_transactions(str(missing)).empty
    assert data.load_category_names(str(missing)) == []
    assert data.load_budgets(str(missing)).empty
    assert not missing.exists()


def test_an_empty_database_loads_as_empty(tmp_path):
    create_database(tmp_path / "empty.db")
    assert data.load_all_transactions(str(tmp_path / "empty.db")).empty


def test_category_names_are_complete_and_sorted(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert {"Food & Drink", "PayNow & FAST", "Loans & Mortgage", "Uncategorised"} <= set(names)
    assert len(names) == 20


# Filters ------------------------------------------------------------------------------

SPENDING = {"SPOTIFY", "GRAB", "FAIRPRICE", "ZZYZX TRADING"}


@pytest.mark.parametrize("months, count", [((JAN,), 5), ((FEB,), 7), ((JAN, FEB), 12), ((), 12)])
def test_month_scope(ledger, months, count):
    scoped = data.get_month_scoped(ledger, state(months))
    assert len(scoped) == count
    assert set(scoped["month"]) == set(months or (JAN, FEB))


def test_spending_hides_income_and_every_kind_of_transfer(ledger):
    view = data.get_expense_view(ledger, state())
    assert set(view["merchant"]) == SPENDING
    assert view["amount"].sum() == pytest.approx(-129.25)


def test_spending_shows_transfers_when_switched_on_but_never_income(ledger):
    view = data.get_expense_view(ledger, state(transfers=True, income=True))
    assert set(view["merchant"]) == SPENDING | {"ATM CASH WITHDRAWAL", "JOHN TAN", "TOP-UP TO PAYLAH!"}
    assert (view["amount"] < 0).all()
    assert view["amount"].sum() == pytest.approx(-339.25)


def test_spending_follows_the_month_and_category_filters(ledger):
    assert set(data.get_expense_view(ledger, state([JAN]))["merchant"]) == {"SPOTIFY", "GRAB", "FAIRPRICE"}
    view = data.get_expense_view(ledger, state([FEB], ["Transport"]))
    assert list(view["amount"]) == [-7.0, -5.5]


def test_the_log_shows_money_in_only_when_switched_on(ledger):
    assert len(data.get_full_view(ledger, state())) == 10
    assert (data.get_full_view(ledger, state())["amount"] < 0).all()
    assert len(data.get_full_view(ledger, state(income=True))) == 12


def test_the_log_follows_the_month_and_category_filters(ledger):
    view = data.get_full_view(ledger, state([FEB], ["Transport", "Income"], income=True))
    assert sorted(view["amount"]) == [-7.0, -5.5, 25.0]


def test_filtering_does_not_change_the_loaded_data(ledger):
    before = ledger.copy()
    for view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        result = view(ledger, state())
        result["amount"] = 0
    pd.testing.assert_frame_equal(ledger, before)


# Totals ---------------------------------------------------------------------------------

@pytest.fixture
def spending(ledger):
    return data.get_expense_view(ledger, state())


def test_spend_by_category_is_positive_and_largest_first(spending):
    result = pairs(data.agg_by_category(spending), "category", "spent")
    assert list(result.items()) == [
        ("Food & Drink", 74.50), ("Transport", 32.50), ("Uncategorised", 12.25), ("Subscriptions", 10.00),
    ]


def test_spend_by_month(spending):
    df = data.agg_monthly_trend(spending)
    assert dict(zip(zip(df["month"], df["category"]), df["spent"])) == {
        (JAN, "Food & Drink"): 30, (JAN, "Subscriptions"): 10, (JAN, "Transport"): 20,
        (FEB, "Food & Drink"): 44.5, (FEB, "Transport"): 12.5, (FEB, "Uncategorised"): 12.25,
    }


def test_spend_by_day_of_the_month(spending):
    df = data.agg_daily_spend(spending)
    assert dict(zip(zip(df["day"], df["category"]), df["spent"])) == {
        (3, "Subscriptions"): 10, (5, "Food & Drink"): 30, (5, "Transport"): 25.5,
        (7, "Food & Drink"): 44.5, (12, "Transport"): 7, (12, "Uncategorised"): 12.25,
    }


def test_top_merchants_are_the_largest_by_total(spending):
    df = data.agg_top_merchants(spending)
    assert df[["merchant", "category", "total", "txns"]].values.tolist() == [
        ["FAIRPRICE", "Food & Drink", 74.5, 2], ["GRAB", "Transport", 32.5, 3],
        ["ZZYZX TRADING", "Uncategorised", 12.25, 1], ["SPOTIFY", "Subscriptions", 10.0, 1],
    ]
    assert list(data.agg_top_merchants(spending, n=2)["merchant"]) == ["FAIRPRICE", "GRAB"]


def test_top_merchants_stop_at_twelve(tmp_path):
    db = tmp_path / "many.db"
    create_ledger(db, statement(*[("01/01/2025", f"SHOP {chr(65 + i)}", str(i + 1), "", "POS") for i in range(15)]))
    top = data.agg_top_merchants(data.load_all_transactions(str(db)))
    assert list(top["total"]) == list(range(15, 3, -1))


def test_category_shares_are_percentages_of_the_total(spending):
    df = data.agg_category_share(spending)
    shares = dict(zip(df["category"], df["share_pct"]))
    assert shares == pytest.approx(
        {"Food & Drink": 57.6, "Transport": 25.1, "Uncategorised": 9.5, "Subscriptions": 7.7}, abs=0.06
    )


def test_the_running_total_adds_up_day_by_day(spending):
    df = data.agg_cumulative_spend(spending)
    assert list(df["transaction_date"].dt.strftime("%Y-%m-%d")) == [
        "2025-01-03", "2025-01-05", "2025-02-05", "2025-02-07", "2025-02-12",
    ]
    assert list(df["cumulative_spend"].round(2)) == [10, 60, 65.5, 110, 129.25]


def test_totals_of_nothing_are_empty(ledger):
    nothing = data.get_expense_view(ledger, state(categories=["Income"]))
    assert nothing.empty
    for total in (
        data.agg_by_category, data.agg_monthly_trend, data.agg_daily_spend, data.agg_top_merchants,
        data.agg_category_share, data.agg_cumulative_spend,
    ):
        assert total(nothing).empty


# Budgets ----------------------------------------------------------------------------------

def budget(**limits):
    return pd.DataFrame({"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]})


def test_a_new_database_has_no_budgets(db):
    df = data.load_budgets(db)
    assert df.empty
    assert list(df.columns) == ["category", "monthly_limit"]


def test_saved_budgets_are_read_back(db):
    data.save_budgets(db, budget(Transport=80.55, Shopping=0))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {"Transport": 80.55, "Shopping": 0}


def test_saving_again_replaces_the_limits(db):
    data.save_budgets(db, budget(Transport=80, Shopping=10))
    data.save_budgets(db, budget(Transport=90, Shopping=10))
    data.save_budgets(db, budget(Transport=90, Shopping=10))
    assert data.load_budgets(db)["monthly_limit"].tolist() == [90, 10]


def test_saving_budgets_leaves_the_transactions_alone(db):
    before, categories = stored(db), categories_of(db)
    data.save_budgets(db, budget(Transport=80))
    assert stored(db) == before
    assert categories_of(db) == categories


def test_importing_a_statement_keeps_the_budgets(db):
    data.save_budgets(db, budget(Transport=80))
    import_statement(db, statement(("01/03/2025", "GRAB", "1", "", "")))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {"Transport": 80}


def test_a_database_from_before_budgets_still_works(db):
    conn = connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    df = data.load_budgets(db)
    assert df.empty and list(df.columns) == ["category", "monthly_limit"]
    data.save_budgets(db, budget(Transport=80))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {"Transport": 80}


def test_categories_without_a_limit_are_added_at_zero():
    rows = data.add_missing_budget_rows(budget(Transport=80, Education=5), ["Shopping", "Transport"])
    assert pairs(rows, "category", "monthly_limit") == {"Transport": 80, "Education": 5, "Shopping": 0}
    assert len(rows) == 3


def test_budget_rows_can_be_built_from_nothing():
    empty = pd.DataFrame(columns=["category", "monthly_limit"])
    assert pairs(data.add_missing_budget_rows(empty, ["Shopping"]), "category", "monthly_limit") == {"Shopping": 0}
    assert data.add_missing_budget_rows(empty, []).empty


@pytest.mark.parametrize("months", [1, 2, 12])
def test_spending_is_compared_with_the_limit_times_the_months(spending, months):
    limits = budget(Transport=40, Education=5, Shopping=0)
    df = data.get_budget_variance(spending, limits, months).set_index("category")
    assert df["monthly_limit"].to_dict() == {
        "Transport": 40 * months, "Education": 5 * months,
        "Food & Drink": 0, "Uncategorised": 0, "Subscriptions": 0,   # no limit, but money was spent
    }
    assert df["spent"].to_dict() == {
        "Transport": 32.5, "Education": 0, "Food & Drink": 74.5, "Uncategorised": 12.25, "Subscriptions": 10,
    }
    assert df.loc["Transport", "remaining"] == pytest.approx(40 * months - 32.5)
    assert df.loc["Transport", "utilisation_pct"] == pytest.approx(100 * 32.5 / (40 * months))
    assert limits["monthly_limit"].tolist() == [40, 5, 0]   # the saved limits are not multiplied


# Changing a merchant's category --------------------------------------------------------------

def test_a_new_category_applies_to_all_of_one_merchants_transactions(db, ledger):
    data.update_merchant_category(db, "GRAB", "Entertainment")
    after = data.load_all_transactions(db)   # not the copy from before the change
    assert set(after[after["merchant"] == "GRAB"]["category"]) == {"Entertainment"}
    others = ledger[ledger["merchant"] != "GRAB"].reset_index(drop=True)
    pd.testing.assert_frame_equal(after[after["merchant"] != "GRAB"].reset_index(drop=True), others)


def test_a_later_import_keeps_the_category_chosen_by_the_user(db):
    data.update_merchant_category(db, "GRAB", "Entertainment")
    import_statement(db, statement(("01/03/2025", "GRAB* GPC-444444444444", "9", "", "")))
    df = data.load_all_transactions(db)
    assert list(df[df["merchant"] == "GRAB"]["category"]) == ["Entertainment"] * 4


def test_an_unknown_category_or_merchant_changes_nothing(db):
    before = categories_of(db)
    data.update_merchant_category(db, "GRAB", "No such category")
    data.update_merchant_category(db, "NOBODY", "Shopping")
    data.update_merchant_category(db, "GRAB' OR '1'='1", "Shopping")
    data.update_merchant_category(db, "GRAB", "Shopping'; DROP TABLE Merchants;--")
    assert categories_of(db) == before
    assert query(db, "SELECT COUNT(*) FROM Categories") == [(20,)]


def test_merchants_with_unusual_names_can_be_changed(db):
    import_statement(db, statement(
        ("01/03/2025", "O'BRIEN'S CAFÉ", "9", "", "POS"),
        ("01/03/2025", "100%", "9", "", "POS"),
        ("01/03/2025", "100 PLUS", "9", "", "POS"),
    ))
    data.update_merchant_category(db, "O'BRIEN'S CAFÉ", "Entertainment")
    data.update_merchant_category(db, "100%", "Entertainment")
    found = categories_of(db)
    assert (found["O'BRIEN'S CAFÉ"], found["100%"]) == ("Entertainment", "Entertainment")
    assert found["100 PLUS"] == "Shopping"


def test_new_transactions_appear_after_the_saved_copy_is_cleared(db, ledger):
    import_statement(db, statement(("01/03/2025", "GRAB", "9", "", "")))
    data.save_budgets(db, budget(Transport=80))   # any save must refresh what the pages show
    assert len(data.load_all_transactions(db)) == len(ledger) + 1
