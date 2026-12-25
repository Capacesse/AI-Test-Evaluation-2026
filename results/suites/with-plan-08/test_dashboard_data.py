"""
Test plan, sections 4, 5 and 6, for the code behind the dashboard: dashboard/data.py.

Most tests use THREE_MONTHS from helpers.py, where the totals are worked out by hand.
"""

import sqlite3

import pandas as pd
import pytest
from pytest import approx

from helpers import THREE_MONTHS, contents, import_statement, new_database, statement
from dashboard.data import (
    FilterState, add_missing_budget_rows, agg_by_category, agg_category_share,
    agg_cumulative_spend, agg_daily_spend, agg_monthly_trend, agg_top_merchants,
    get_budget_variance, get_expense_view, get_full_view, get_month_scoped,
    load_all_transactions, load_budgets, load_category_names, save_budgets,
    update_merchant_category,
)

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"


def filters(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def build(path, text):
    conn = new_database(path)
    import_statement(conn, text)
    conn.close()
    return str(path)


@pytest.fixture
def db(tmp_path):
    return build(tmp_path / "three_months.db", THREE_MONTHS)


@pytest.fixture
def df(db):
    return load_all_transactions(db)


@pytest.fixture
def spending(df):
    return get_expense_view(df, filters())


def by(frame, key, value):
    return {k: round(v, 2) for k, v in zip(frame[key], frame[value])}


# ── Loading ────────────────────────────────────────────────────────────────

def test_every_transaction_is_loaded_newest_first(df):
    assert len(df) == 10
    assert df["transaction_date"].is_monotonic_decreasing
    newest, oldest = df.iloc[0], df.iloc[-1]
    assert (newest["merchant"], newest["amount"], newest["month"], newest["day"]) == ("SPOTIFY", -9.99, MAR, 31)
    assert (oldest["merchant"], oldest["amount"], oldest["month"], oldest["day"]) == ("SPOTIFY", -9.99, JAN, 10)
    assert oldest["category"] == "Subscriptions"
    assert oldest["code_description"] == "Debit Card Transaction"


def test_only_money_going_out_is_an_expense(df):
    assert df["is_expense"].sum() == 8
    assert (df["is_expense"] == (df["amount"] < 0)).all()


def test_category_names_are_complete_and_in_order(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert len(names) == len(set(names)) == 20
    assert {"Food & Drink", "Insurance", "Income", "PayNow & FAST", "Uncategorised"} <= set(names)


def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


# ── Months ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("months, rows, total", [
    pytest.param([JAN], 4, 3077.21, id="one"),
    pytest.param([MAR], 2, -29.94, id="another"),
    pytest.param([JAN, MAR], 6, 3047.27, id="two that are not neighbours"),
    pytest.param([JAN, FEB, MAR], 10, 2805.52, id="all"),
    pytest.param([], 10, 2805.52, id="none, which means all"),
    pytest.param(["2024-01"], 0, 0, id="one with no transactions"),
])
def test_months(df, months, rows, total):
    scoped = get_month_scoped(df, filters(months))
    assert len(scoped) == rows
    assert scoped["amount"].sum() == approx(total)


@pytest.mark.parametrize("months, spent", [
    ([JAN], 22.79), ([FEB], 257.25), ([MAR], 29.94), ([JAN, FEB], 280.04), ([], 309.98),
])
def test_months_limit_the_spending_views(df, months, spent):
    assert get_expense_view(df, filters(months))["amount"].sum() == approx(-spent)


# ── Categories ─────────────────────────────────────────────────────────────

def test_removing_a_category_lowers_spending_by_exactly_that_category(df):
    everything = sorted(df["category"].unique())
    before = agg_by_category(get_expense_view(df, filters(categories=everything)))
    assert by(before, "category", "spent") == {
        "Shopping": 269.95, "Food & Drink": 20.05, "Subscriptions": 19.98}
    without = [c for c in everything if c != "Food & Drink"]
    after = agg_by_category(get_expense_view(df, filters(categories=without)))
    assert by(after, "category", "spent") == {"Shopping": 269.95, "Subscriptions": 19.98}


def test_categories_and_months_work_together(df):
    view = get_expense_view(df, filters([FEB], ["Shopping", "Subscriptions"]))
    assert view["amount"].tolist() == [-250.00]


def test_no_category_selected_means_all(df):
    assert get_expense_view(df, filters(categories=[]))["amount"].sum() == approx(-309.98)
    assert len(get_full_view(df, filters(categories=[], income=True))) == 10


# ── Transfers and income ───────────────────────────────────────────────────

ALWAYS = {"Shopping": 269.95, "Food & Drink": 20.05, "Subscriptions": 19.98}
TRANSFERS = {"Cash Withdrawals": 100.00, "PayNow & FAST": 30.00}


@pytest.mark.parametrize("transfers, income, spent, log_rows", [
    pytest.param(False, False, ALWAYS, 8, id="both hidden"),
    pytest.param(True, False, {**ALWAYS, **TRANSFERS}, 8, id="transfers only"),
    pytest.param(False, True, ALWAYS, 10, id="income only"),
    pytest.param(True, True, {**ALWAYS, **TRANSFERS}, 10, id="both shown"),
])
def test_transfers_and_income(df, transfers, income, spent, log_rows):
    state = filters(transfers=transfers, income=income)
    view = get_expense_view(df, state)
    assert (view["amount"] < 0).all()                # income is never counted as spending
    assert by(agg_by_category(view), "category", "spent") == spent
    assert len(get_full_view(df, state)) == log_rows


@pytest.mark.parametrize("category", [
    "Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers",
])
def test_every_kind_of_transfer_is_hidden_from_spending(category):
    frame = pd.DataFrame({
        "month": [JAN, JAN], "amount": [-10.0, -3.0], "category": [category, "Banking Fees"]})
    assert get_expense_view(frame, filters())["category"].tolist() == ["Banking Fees"]
    assert len(get_expense_view(frame, filters(transfers=True))) == 2


def test_the_log_follows_the_month_and_category_filters(df):
    view = get_full_view(df, filters([FEB], ["Income", "Shopping"], income=True))
    assert sorted(view["amount"]) == [-250.00, 45.50]


# ── Figures behind the charts ──────────────────────────────────────────────

def test_spending_by_category_is_largest_first_and_adds_up(spending):
    result = agg_by_category(spending)
    assert list(by(result, "category", "spent").items()) == [
        ("Shopping", 269.95), ("Food & Drink", 20.05), ("Subscriptions", 19.98)]
    assert result["spent"].sum() == approx(309.98)


def test_category_shares(spending):
    shares = by(agg_category_share(spending), "category", "share_pct")
    # 269.95, 20.05 and 19.98 out of 309.98
    assert shares == {"Shopping": 87.1, "Food & Drink": 6.5, "Subscriptions": 6.4}


def test_spending_by_month(spending):
    result = agg_monthly_trend(spending)
    assert {(m, c): round(s, 2) for m, c, s in result[["month", "category", "spent"]].values} == {
        (JAN, "Food & Drink"): 12.80, (JAN, "Subscriptions"): 9.99,
        (FEB, "Food & Drink"): 7.25, (FEB, "Shopping"): 250.00,
        (MAR, "Shopping"): 19.95, (MAR, "Subscriptions"): 9.99,
    }


def test_spending_by_day_of_the_month(spending):
    result = agg_daily_spend(spending)
    assert {(d, c): round(s, 2) for d, c, s in result[["day", "category", "spent"]].values} == {
        (1, "Food & Drink"): 7.25, (5, "Shopping"): 19.95, (10, "Subscriptions"): 9.99,
        (14, "Shopping"): 250.00, (31, "Food & Drink"): 12.80, (31, "Subscriptions"): 9.99,
    }


def test_the_same_day_in_two_months_is_added_together(tmp_path):
    db = build(tmp_path / "test.db", statement(
        ("05/01/2025", "KOPITIAM", "10.00", "", "POS"), ("05/02/2025", "KOPITIAM", "2.50", "", "POS")))
    result = agg_daily_spend(get_expense_view(load_all_transactions(db), filters()))
    assert result[["day", "spent"]].values.tolist() == [[5, 12.50]]


def test_top_merchants(spending):
    result = agg_top_merchants(spending)
    assert [(m, c, round(t, 2), n) for m, c, t, n in
            result[["merchant", "category", "total", "txns"]].values] == [
        ("IKEA TAMPINES", "Shopping", 269.95, 2),
        ("KOPITIAM BEDOK", "Food & Drink", 20.05, 2),
        ("SPOTIFY", "Subscriptions", 19.98, 2),
    ]


def test_top_merchants_keeps_the_twelve_largest():
    frame = pd.DataFrame({
        "merchant": [f"SHOP {i}" for i in range(1, 15)],
        "category": "Shopping",
        "amount": [-float(i) for i in range(1, 15)],      # SHOP 14 is the largest
    })
    assert agg_top_merchants(frame)["merchant"].tolist() == [f"SHOP {i}" for i in range(14, 2, -1)]
    assert agg_top_merchants(frame, n=3)["total"].tolist() == [14.0, 13.0, 12.0]


def test_the_running_total_goes_up_day_by_day(spending):
    result = agg_cumulative_spend(spending)
    assert [(d.strftime("%Y-%m-%d"), round(t, 2)) for d, t in
            result[["transaction_date", "cumulative_spend"]].values.tolist()
            ] == [
        ("2025-01-10", 9.99), ("2025-01-31", 22.79), ("2025-02-01", 30.04),
        ("2025-02-14", 280.04), ("2025-03-05", 299.99), ("2025-03-31", 309.98),
    ]


def test_nothing_to_show_is_not_an_error(df):
    nothing = get_expense_view(df, filters(categories=["Income"]))
    assert nothing.empty
    for figures in (agg_by_category, agg_category_share, agg_monthly_trend,
                    agg_daily_spend, agg_top_merchants, agg_cumulative_spend):
        assert figures(nothing).empty, figures.__name__
    no_budgets = add_missing_budget_rows(load_budgets("missing.db"), [])
    assert get_budget_variance(nothing, no_budgets).empty


# ── Changing a merchant's category ─────────────────────────────────────────

def categories_of(db):
    frame = load_all_transactions(db)
    return {(m, a): c for m, a, c in frame[["merchant", "amount", "category"]].values}


def test_a_new_category_moves_every_transaction_of_that_merchant_only(db):
    before = categories_of(db)
    assert before["IKEA TAMPINES", -250.00] == before["IKEA TAMPINES", -19.95] == "Shopping"
    update_merchant_category(db, "IKEA TAMPINES", "Entertainment")
    assert categories_of(db) == {
        **before,
        ("IKEA TAMPINES", -250.00): "Entertainment",
        ("IKEA TAMPINES", -19.95): "Entertainment",
    }


def test_a_new_category_is_kept_when_more_transactions_arrive(db):
    update_merchant_category(db, "IKEA TAMPINES", "Entertainment")
    conn = sqlite3.connect(db)
    import_statement(conn, THREE_MONTHS)
    import_statement(conn, statement(("07/04/2025", "IKEA TAMPINES", "5.00", "", "POS")))
    conn.close()
    load_all_transactions.clear()
    after = categories_of(db)
    assert {a: c for (m, a), c in after.items() if m == "IKEA TAMPINES"} == {
        -250.00: "Entertainment", -19.95: "Entertainment", -5.00: "Entertainment"}


def test_a_person_with_a_two_way_code_can_be_given_a_category(db):
    update_merchant_category(db, "JOHN TAN", "Food & Drink")
    after = categories_of(db)
    assert after["JOHN TAN", -30.00] == after["JOHN TAN", 45.50] == "Food & Drink"


@pytest.mark.parametrize("merchant, category", [
    ("IKEA TAMPINES", "No Such Category"), ("NO SUCH SHOP", "Shopping")])
def test_an_unknown_name_changes_nothing(db, merchant, category):
    before = contents(db)
    update_merchant_category(db, merchant, category)
    assert contents(db) == before


# ── Saving budgets ─────────────────────────────────────────────────────────

def budgets(**limits):
    names = {"food": "Food & Drink", "shopping": "Shopping", "subs": "Subscriptions",
             "transport": "Transport"}
    return pd.DataFrame({
        "category": [names[k] for k in limits], "monthly_limit": list(limits.values())})


def saved_budgets(db):
    """Read from the file itself, as a restart would."""
    conn = sqlite3.connect(db)
    try:
        return dict(conn.execute("SELECT category, monthly_limit FROM Budgets").fetchall())
    finally:
        conn.close()


@pytest.mark.parametrize("limit", [0.0, 0.01, 250.75, 999_999_999.99])
def test_a_budget_is_saved_to_the_cent(db, limit):
    save_budgets(db, budgets(food=limit))
    assert saved_budgets(db) == {"Food & Drink": limit}
    loaded = load_budgets(db)
    assert dict(zip(loaded["category"], loaded["monthly_limit"])) == {"Food & Drink": limit}


def test_saving_again_replaces_the_old_limits(db):
    save_budgets(db, budgets(food=100.0, shopping=200.0))
    save_budgets(db, budgets(food=150.5, shopping=0.0))
    assert saved_budgets(db) == {"Food & Drink": 150.5, "Shopping": 0.0}


def test_saving_budgets_leaves_the_transactions_alone(db):
    before = contents(db)
    save_budgets(db, budgets(food=100.0))
    after = contents(db)
    assert {t: rows for t, rows in after.items() if t != "Budgets"} == {
        t: rows for t, rows in before.items() if t != "Budgets"}


def test_an_import_leaves_the_budgets_alone(db):
    save_budgets(db, budgets(food=100.0))
    new_database(db).close()             # applies the schema again, as an upload does
    assert saved_budgets(db) == {"Food & Drink": 100.0}


def test_an_older_database_without_a_budget_table_still_opens(tmp_path):
    path = tmp_path / "old.db"
    sqlite3.connect(path).close()
    assert load_budgets(str(path)).empty


def test_every_spending_category_gets_a_budget_row():
    rows = add_missing_budget_rows(budgets(food=100.5), ["Shopping", "Food & Drink", "Transport"])
    assert rows.values.tolist() == [["Food & Drink", 100.5], ["Shopping", 0.0], ["Transport", 0.0]]


# ── Comparing spending with budgets ────────────────────────────────────────

def variance(spent, limit, months=1):
    """The budget comparison for one category."""
    expenses = pd.DataFrame({"category": ["Shopping"], "amount": [-spent]})
    result = get_budget_variance(expenses, budgets(shopping=limit), months)
    return result.set_index("category").loc["Shopping"]


@pytest.mark.parametrize("spent, remaining, used", [
    pytest.param(99.99, 0.01, 99.99, id="just under"),
    pytest.param(100.00, 0.00, 100.00, id="exactly on"),
    pytest.param(100.01, -0.01, 100.01, id="just over"),
])
def test_spending_against_a_limit(spent, remaining, used):
    row = variance(spent, 100.00)
    assert row["spent"] == approx(spent)
    assert row["monthly_limit"] == approx(100.00)
    assert row["remaining"] == approx(remaining, abs=1e-6)
    assert row["utilisation_pct"] == approx(used)


@pytest.mark.parametrize("months, limit, remaining, used", [
    (1, 100.00, -50.00, 150.0), (2, 200.00, 50.00, 75.0), (3, 300.00, 150.00, 50.0)])
def test_the_limit_is_multiplied_by_the_months_shown(months, limit, remaining, used):
    row = variance(150.00, 100.00, months)
    assert (row["monthly_limit"], row["remaining"], row["utilisation_pct"]) == approx((limit, remaining, used))


def test_budgets_without_spending_and_spending_without_a_budget(spending):
    limits = add_missing_budget_rows(budgets(shopping=300.0, transport=80.0), ["Food & Drink", "Subscriptions"])
    before = limits.copy()
    result = get_budget_variance(spending, limits).set_index("category")
    assert result["spent"].round(2).to_dict() == {
        "Shopping": 269.95, "Food & Drink": 20.05, "Subscriptions": 19.98, "Transport": 0.0}
    assert result["monthly_limit"].to_dict() == {
        "Shopping": 300.0, "Food & Drink": 0.0, "Subscriptions": 0.0, "Transport": 80.0}
    assert result["remaining"].round(2).to_dict() == {
        "Shopping": 30.05, "Food & Drink": -20.05, "Subscriptions": -19.98, "Transport": 80.0}
    pd.testing.assert_frame_equal(limits, before)      # the saved limits are not multiplied


def test_spending_is_compared_even_when_its_category_has_no_budget_row(df):
    """Transfers never get a budget row, but are compared once they are switched on."""
    result = get_budget_variance(get_expense_view(df, filters(transfers=True)), budgets(shopping=300.0))
    rows = result.set_index("category")[["spent", "monthly_limit"]].round(2)
    assert {c: tuple(row) for c, row in zip(rows.index, rows.values.tolist())} == {
        "Shopping": (269.95, 300.0), "Food & Drink": (20.05, 0.0), "Subscriptions": (19.98, 0.0),
        "Cash Withdrawals": (100.0, 0.0), "PayNow & FAST": (30.0, 0.0)}


def test_a_category_with_neither_budget_nor_spending_is_not_compared(spending):
    result = get_budget_variance(spending, budgets(transport=0.0))
    assert "Transport" not in result["category"].tolist()


def test_a_cleared_limit_counts_as_no_limit(spending):
    row = get_budget_variance(spending, budgets(shopping=None)).set_index("category").loc["Shopping"]
    assert (row["spent"], row["monthly_limit"]) == approx((269.95, 0.0))
