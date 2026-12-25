"""The figures behind the dashboard, in dashboard/data.py (test plan, sections 4 to 6)."""

import pandas as pd
import pytest
import streamlit as st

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
from helpers import THREE_MONTHS, import_statement, merchant_categories, new_database, saved_budgets, statement

EVERY_MONTH = ["2025-01", "2025-02", "2025-03"]


def load(db) -> pd.DataFrame:
    st.cache_data.clear()
    return load_all_transactions(str(db))


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", *THREE_MONTHS)


@pytest.fixture
def everything(db):
    return load(db)


def choose(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def total(df) -> float:
    return round(df["amount"].sum(), 2)


def as_dict(df, key, value) -> dict:
    return {k: round(v, 2) for k, v in zip(df[key], df[value], strict=True)}


# --- Loading ------------------------------------------------------------------

def test_every_transaction_is_loaded_newest_first(everything):
    assert everything["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-03-10", "2025-03-09", "2025-03-06", "2025-02-25", "2025-02-20", "2025-02-14",
        "2025-02-06", "2025-01-28", "2025-01-25", "2025-01-06", "2025-01-05",
    ]


def test_a_transaction_is_loaded_with_all_its_details(everything):
    newest_netflix = everything[everything["merchant"] == "NETFLIX.COM"].iloc[0]

    assert newest_netflix["amount"] == -17.98
    assert newest_netflix["description"] == "NETFLIX.COM"
    assert newest_netflix["category"] == "Subscriptions"
    assert newest_netflix["transaction_code"] == "MST"
    assert newest_netflix["code_description"] == "Debit Card Transaction"
    assert newest_netflix["month"] == "2025-03"
    assert newest_netflix["day"] == 6
    assert newest_netflix["is_expense"]


def test_a_transaction_without_a_code_is_loaded_too(tmp_path):
    df = load(new_database(tmp_path / "other.db", ("05/01/2025", "ZENITH", "3.00", "", "")))

    assert df["amount"].tolist() == [-3.00]
    assert df["transaction_code"].isna().all()


def test_a_missing_database_loads_as_nothing(tmp_path):
    missing = tmp_path / "missing.db"

    assert load(missing).empty
    assert load_budgets(str(missing)).empty
    assert load_category_names(str(missing)) == []
    assert not missing.exists()


@pytest.mark.parametrize("first, second", [("in", "out"), ("out", "in")])
def test_one_person_who_pays_and_is_paid_gets_the_category_of_each_sign(tmp_path, first, second):
    rows = {
        "in": ("ALEX TAN", "", "30.00", "ICT"),
        "out": ("ALEX TAN", "20.00", "", "ICT"),
    }
    df = load(new_database(
        tmp_path / "other.db", ("05/01/2025", *rows[first]), ("06/01/2025", *rows[second])
    ))

    assert dict(zip(df["amount"], df["category"])) == {30.00: "Income", -20.00: "PayNow & FAST"}


def test_category_names_are_complete_and_sorted(db):
    names = load_category_names(str(db))

    assert names == sorted(names)
    assert set(names) >= {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping", "Utilities",
        "Entertainment", "Education", "Insurance", "Donations", "Banking Fees", "Investments",
        "Loans & Mortgage", "Government & CPF", "Transfers", "PayNow & FAST", "Cash Withdrawals",
        "Income", "Uncategorised",
    }


# --- Months and categories ----------------------------------------------------

@pytest.mark.parametrize("months, spent, income", [
    (["2025-01"], -156.08, 3000.00),
    (["2025-02"], -345.98, 3000.00),
    (["2025-03"], -78.23, 30.00),
    (["2025-01", "2025-03"], -234.31, 3030.00),
    (EVERY_MONTH, -580.29, 6030.00),
    ([], -580.29, 6030.00),     # With no month chosen, the filter is off.
])
def test_months_narrow_the_totals(everything, months, spent, income):
    chosen = get_month_scoped(everything, choose(months))

    assert total(chosen[chosen["amount"] < 0]) == spent
    assert total(chosen[chosen["amount"] > 0]) == income


@pytest.mark.parametrize("months, spent", [
    (["2025-01"], -56.08),
    (["2025-02"], -265.98),
    (["2025-01", "2025-03"], -134.31),
    (EVERY_MONTH, -400.29),
    ([], -400.29),
])
def test_months_narrow_the_spending_view(everything, months, spent):
    assert total(get_expense_view(everything, choose(months))) == spent


def test_removing_a_category_lowers_the_spending_by_exactly_that_category(everything):
    every_category = everything["category"].unique().tolist()
    without = [c for c in every_category if c != "Subscriptions"]

    assert total(get_expense_view(everything, choose(EVERY_MONTH, every_category))) == -400.29
    assert total(get_expense_view(everything, choose(EVERY_MONTH, without))) == -350.35
    assert "Subscriptions" not in set(get_full_view(everything, choose(EVERY_MONTH, without))["category"])


def test_month_and_category_filters_work_together(everything):
    state = choose(["2025-01"], ["Subscriptions"])

    assert get_expense_view(everything, state)["amount"].tolist() == [-15.98]
    assert get_full_view(everything, state)["amount"].tolist() == [-15.98]


# --- Transfers and income -----------------------------------------------------

@pytest.fixture
def one_of_each(tmp_path):
    """One transaction in each category that is not spending, and one that is."""
    db = new_database(
        tmp_path / "each.db",
        ("01/01/2025", "KOPI CORNER", "1.00", "", "POS"),
        ("02/01/2025", "TOP-UP TO PAYLAH!", "2.00", "", "ITR"),
        ("03/01/2025", "ALEX TAN", "4.00", "", "ICT"),
        ("04/01/2025", "ATM BEDOK", "8.00", "", "AWL"),
        ("05/01/2025", "TO MY OTHER ACCOUNT", "16.00", "", "POS"),
        ("06/01/2025", "SALARY CREDIT ACME", "", "32.00", "IBG"),
    )
    update_merchant_category(str(db), "TO MY OTHER ACCOUNT", "Internal Transfers")
    return load(db)


def test_transfers_are_hidden_from_spending_until_switched_on(one_of_each):
    assert sorted(get_expense_view(one_of_each, choose())["amount"]) == [-1.00]
    assert sorted(get_expense_view(one_of_each, choose(transfers=True))["amount"]) == [
        -16.00, -8.00, -4.00, -2.00, -1.00,
    ]


def test_income_never_counts_as_spending(one_of_each):
    for transfers in (False, True):
        view = get_expense_view(one_of_each, choose(transfers=transfers, income=True))
        assert (view["amount"] < 0).all()


def test_income_is_hidden_from_the_log_until_switched_on(one_of_each):
    assert "Income" not in set(get_full_view(one_of_each, choose(transfers=True))["category"])
    assert "Income" in set(get_full_view(one_of_each, choose(income=True))["category"])
    assert len(get_full_view(one_of_each, choose(transfers=True, income=True))) == 6


# --- Chart figures ------------------------------------------------------------

@pytest.fixture
def spending(everything):
    return get_expense_view(everything, choose())


def test_spending_by_category_is_largest_first(spending):
    result = agg_by_category(spending)

    assert list(as_dict(result, "category", "spent").items()) == [
        ("Shopping", 250.00), ("Food & Drink", 100.35), ("Subscriptions", 49.94),
    ]


def test_the_share_of_each_category(spending):
    # 250.00, 100.35 and 49.94 out of 400.29.
    assert as_dict(agg_category_share(spending), "category", "share_pct") == {
        "Shopping": 62.5, "Food & Drink": 25.1, "Subscriptions": 12.5,
    }


def test_spending_by_month_and_category(spending):
    result = agg_monthly_trend(spending)

    assert {(m, c): round(s, 2) for m, c, s in result[["month", "category", "spent"]].values} == {
        ("2025-01", "Food & Drink"): 40.10, ("2025-01", "Subscriptions"): 15.98,
        ("2025-02", "Shopping"): 250.00, ("2025-02", "Subscriptions"): 15.98,
        ("2025-03", "Food & Drink"): 60.25, ("2025-03", "Subscriptions"): 17.98,
    }


def test_spending_by_day_adds_the_same_day_of_every_month(spending):
    result = agg_daily_spend(spending)

    assert {(d, c): round(s, 2) for d, c, s in result[["day", "category", "spent"]].values} == {
        (5, "Food & Drink"): 40.10,
        (6, "Subscriptions"): 49.94,    # 15.98 + 15.98 + 17.98
        (9, "Food & Drink"): 60.25,
        (14, "Shopping"): 250.00,
    }


def test_top_merchants_are_added_up_and_counted(spending):
    result = agg_top_merchants(spending)

    assert result["merchant"].tolist() == ["IKEA TAMPINES", "FAIRPRICE BEDOK", "NETFLIX.COM"]
    assert as_dict(result, "merchant", "total") == {
        "IKEA TAMPINES": 250.00, "FAIRPRICE BEDOK": 100.35, "NETFLIX.COM": 49.94,
    }
    assert result["txns"].tolist() == [1, 2, 3]


def test_only_the_twelve_largest_merchants_are_listed(tmp_path):
    shops = [("05/01/2025", f"SHOP {letter}", f"{10 + n}.00", "", "POS")
             for n, letter in enumerate("ABCDEFGHIJKLM")]
    result = agg_top_merchants(load(new_database(tmp_path / "other.db", *shops)))

    assert len(shops) == 13
    assert result["merchant"].tolist() == [f"SHOP {letter}" for letter in "MLKJIHGFEDCB"]


def test_the_running_total_goes_up_in_date_order(tmp_path):
    df = load(new_database(
        tmp_path / "other.db",
        ("09/02/2025", "SHOP A", "4.00", "", "POS"),
        ("31/01/2025", "SHOP B", "1.25", "", "POS"),
        ("31/01/2025", "SHOP C", "2.00", "", "POS"),
        ("01/02/2025", "SHOP D", "0.75", "", "POS"),
    ))
    result = agg_cumulative_spend(df)

    assert result["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-31", "2025-02-01", "2025-02-09",
    ]
    assert result["cumulative_spend"].round(2).tolist() == [3.25, 4.00, 8.00]


@pytest.mark.parametrize("summarise", [
    agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend, agg_top_merchants,
    agg_cumulative_spend,
])
def test_nothing_to_show_is_not_an_error(everything, summarise):
    nothing = get_expense_view(everything, choose(["2025-01"], ["Shopping"]))

    assert nothing.empty
    assert summarise(nothing).empty


# --- Changing a category ------------------------------------------------------

def test_changing_a_category_moves_every_transaction_of_that_merchant_only(db):
    load(db)

    update_merchant_category(str(db), "NETFLIX.COM", "Entertainment")

    # No waiting: the dashboard redraws straight after the change.
    after = load_all_transactions(str(db))
    assert as_dict(agg_by_category(get_expense_view(after, choose())), "category", "spent") == {
        "Shopping": 250.00, "Food & Drink": 100.35, "Entertainment": 49.94,
    }


def test_a_two_way_payment_can_be_moved_to_a_spending_category(tmp_path):
    db = new_database(tmp_path / "other.db", ("05/01/2025", "ALEX TAN", "20.00", "", "ICT"))

    update_merchant_category(str(db), "ALEX TAN", "Food & Drink")

    assert load(db)["category"].tolist() == ["Food & Drink"]


@pytest.mark.parametrize("merchant, category", [
    ("NETFLIX.COM", "No Such Category"), ("NO SUCH SHOP", "Shopping"), ("NETFLIX", "Shopping"),
])
def test_an_unknown_category_or_merchant_changes_nothing(db, merchant, category):
    before = merchant_categories(db)

    update_merchant_category(str(db), merchant, category)

    assert merchant_categories(db) == before


# --- Budgets ------------------------------------------------------------------

def budgets(**limits) -> pd.DataFrame:
    names = {"food": "Food & Drink", "shopping": "Shopping", "subs": "Subscriptions", "health": "Health & Wellness"}
    return pd.DataFrame(
        {"category": [names[n] for n in limits], "monthly_limit": [float(v) for v in limits.values()]}
    )


def test_a_new_database_has_no_budgets(db):
    result = load_budgets(str(db))

    assert result.empty
    assert list(result.columns) == ["category", "monthly_limit"]


@pytest.mark.parametrize("limit", [0.00, 0.01, 300.50, 9_999_999.99])
def test_a_saved_limit_is_read_back_to_the_cent(db, limit):
    save_budgets(str(db), budgets(food=limit, shopping=75))

    assert as_dict(load_budgets(str(db)), "category", "monthly_limit") == {
        "Food & Drink": limit, "Shopping": 75.00,
    }


def test_saving_again_replaces_the_old_limits(db):
    save_budgets(str(db), budgets(food=300, shopping=75))
    save_budgets(str(db), budgets(food=120, shopping=75))

    assert saved_budgets(db) == {"Food & Drink": 120.00, "Shopping": 75.00}


def test_saving_budgets_leaves_the_transactions_alone(db):
    save_budgets(str(db), budgets(food=300))

    assert len(load(db)) == len(THREE_MONTHS)
    assert import_statement(db, statement(*THREE_MONTHS)) == (0, len(THREE_MONTHS))
    assert saved_budgets(db) == {"Food & Drink": 300.00}


def test_categories_without_a_limit_are_listed_with_zero():
    result = add_missing_budget_rows(budgets(food=300, health=20), ["Shopping", "Food & Drink"])

    assert as_dict(result, "category", "monthly_limit") == {
        "Food & Drink": 300.00, "Health & Wellness": 20.00, "Shopping": 0.00,
    }


def compare(limit, spent, months=1) -> dict:
    """The one line of the comparison for a category with this limit and this spending."""
    spending = pd.DataFrame({"category": ["Food & Drink"], "amount": [-spent]})
    [line] = get_budget_variance(spending, budgets(food=limit), months).to_dict("records")
    return line


@pytest.mark.parametrize("spent, remaining, used", [
    pytest.param(199.99, 0.01, 99.995, id="just under"),
    pytest.param(200.00, 0.00, 100.0, id="exactly"),
    pytest.param(200.01, -0.01, 100.005, id="just over"),
])
def test_spending_around_the_limit(spent, remaining, used):
    line = compare(limit=200, spent=spent)

    assert line["spent"] == pytest.approx(spent)
    assert line["monthly_limit"] == 200.00
    assert line["remaining"] == pytest.approx(remaining, abs=1e-6)
    assert line["utilisation_pct"] == pytest.approx(used)


@pytest.mark.parametrize("months, limit", [(1, 200.00), (2, 400.00), (12, 2400.00)])
def test_the_limit_is_multiplied_by_the_months_shown(months, limit):
    line = compare(limit=200, spent=300, months=months)

    assert line["monthly_limit"] == limit
    assert line["remaining"] == limit - 300


def test_a_budget_without_spending_and_spending_without_a_budget_are_both_shown(spending):
    result = get_budget_variance(spending, budgets(health=80, shopping=0, food=150))

    assert as_dict(result, "category", "monthly_limit") == {
        "Health & Wellness": 80.00, "Food & Drink": 150.00, "Shopping": 0.00, "Subscriptions": 0.00,
    }
    assert as_dict(result, "category", "spent") == {
        "Health & Wellness": 0.00, "Food & Drink": 100.35, "Shopping": 250.00, "Subscriptions": 49.94,
    }
    assert as_dict(result, "category", "remaining")["Health & Wellness"] == 80.00


def test_a_category_with_no_limit_and_no_spending_is_not_compared(spending):
    result = get_budget_variance(spending, budgets(health=0, food=150))

    assert "Health & Wellness" not in set(result["category"])


def test_a_cleared_limit_counts_as_no_limit(db, spending):
    cleared = budgets(food=300)
    cleared["monthly_limit"] = None
    save_budgets(str(db), cleared)

    rows = add_missing_budget_rows(load_budgets(str(db)), ["Food & Drink"])
    result = get_budget_variance(spending, rows, 3)

    assert as_dict(result, "category", "monthly_limit")["Food & Drink"] == 0.00
