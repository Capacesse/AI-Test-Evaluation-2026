"""Test plan 4 to 6, below the screen: filters, totals, budgets and category changes."""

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
from statements import (
    QUARTER,
    database_with,
    import_statement,
    paid,
    query,
    received,
    statement,
    view,
)

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"
SPENDING = {"Food & Drink", "Subscriptions", "Shopping"}
MOVED = {"Cash Withdrawals", "PayNow & FAST", "Transfers"}


def choose(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def cents(value):
    return pytest.approx(value, abs=0.001)


@pytest.fixture
def db(tmp_path):
    return database_with(tmp_path / "finance.db", QUARTER)


@pytest.fixture
def df(db):
    return view(db)


@pytest.fixture
def spending(df):
    return get_expense_view(df, choose())


@pytest.fixture
def nothing(df):
    """What the charts get when the filters leave nothing to show."""
    empty = get_expense_view(df, choose(categories=["Income"]))
    assert empty.empty
    return empty


# ── Loading ──────────────────────────────────────────────────────────────────


def test_loading_gives_every_transaction_newest_first(df):
    assert len(df) == 14
    assert df["amount"].sum() == cents(5707.52)
    assert list(df["transaction_date"]) == sorted(df["transaction_date"], reverse=True)
    assert set(df["month"]) == {JAN, FEB, MAR}

    newest = df.iloc[0]
    assert (newest["merchant"], newest["category"], newest["day"], newest["month"]) == (
        "UNIQLO", "Shopping", 31, MAR,
    )
    assert newest["code_description"] == "Point-of-Sale Transaction or Proceeds"


def test_loading_marks_money_out_as_an_expense(df):
    income = df[~df["is_expense"]]

    assert sorted(income["amount"]) == [25.50, 3000.00, 3000.00]
    assert (df[df["is_expense"]]["amount"] < 0).all()


def test_transactions_without_a_code_are_loaded_too(tmp_path):
    df = view(database_with(tmp_path / "x.db", statement(paid("05/01/2025", "KIOSK", "2.00"))))

    assert list(df["amount"]) == [-2.00]


def test_loading_without_a_database(tmp_path):
    missing = str(tmp_path / "missing.db")

    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_every_category_can_be_chosen(db):
    names = load_category_names(db)

    assert names == sorted(names)
    assert len(names) == len(set(names)) == 20
    assert SPENDING | MOVED | {"Income", "Insurance", "Uncategorised"} <= set(names)


# ── Months ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "months, spent, income, spending_view",
    [
        pytest.param([JAN], 122.79, 3000.00, 22.79, id="January"),
        pytest.param([FEB], 120.09, 3025.50, 80.09, id="February"),
        pytest.param([MAR], 75.10, 0.00, 25.10, id="March"),
        pytest.param([JAN, MAR], 197.89, 3000.00, 47.89, id="two that are apart"),
        pytest.param([JAN, FEB, MAR], 317.98, 6025.50, 127.98, id="all"),
        pytest.param([], 317.98, 6025.50, 127.98, id="none, which means all"),
    ],
)
def test_months(df, months, spent, income, spending_view):
    scoped = get_month_scoped(df, choose(months))
    out = scoped[scoped["amount"] < 0]["amount"].sum()
    into = scoped[scoped["amount"] > 0]["amount"].sum()

    assert (-out, into) == (cents(spent), cents(income))
    assert -get_expense_view(df, choose(months))["amount"].sum() == cents(spending_view)
    assert -get_full_view(df, choose(months))["amount"].sum() == cents(spent)


# ── Categories, transfers and income ─────────────────────────────────────────


def spent_by_category(df_expenses):
    return dict(agg_by_category(df_expenses).itertuples(index=False, name=None))


def test_transfers_and_income_are_hidden_at_first(df):
    assert set(get_expense_view(df, choose())["category"]) == SPENDING
    assert "Income" not in set(get_full_view(df, choose())["category"])


def test_switching_transfers_on(df):
    shown = get_expense_view(df, choose(transfers=True))

    assert spent_by_category(shown) == {
        "Food & Drink": cents(28.00),
        "Subscriptions": cents(19.98),
        "Shopping": cents(80.00),
        "Cash Withdrawals": cents(100.00),
        "PayNow & FAST": cents(40.00),
        "Transfers": cents(50.00),
    }


def test_switching_income_on_adds_it_to_the_log_and_never_to_spending(df):
    log = get_full_view(df, choose(income=True))

    assert len(log) == 14
    assert log[log["amount"] > 0]["amount"].sum() == cents(6025.50)
    assert set(get_expense_view(df, choose(income=True))["category"]) == SPENDING


def test_switching_both_on(df):
    both = choose(transfers=True, income=True)

    assert -get_expense_view(df, both)["amount"].sum() == cents(317.98)
    assert get_full_view(df, both)["amount"].sum() == cents(5707.52)


@pytest.mark.parametrize(
    "removed, left", [("Food & Drink", 99.98), ("Subscriptions", 108.00), ("Shopping", 47.98)]
)
def test_removing_a_category_lowers_spending_by_exactly_that_category(df, removed, left):
    everything = sorted(df["category"].unique())
    kept = choose(categories=[c for c in everything if c != removed])

    shown = get_expense_view(df, kept)

    assert -shown["amount"].sum() == cents(left)
    assert set(shown["category"]) == SPENDING - {removed}
    assert removed not in set(get_full_view(df, kept)["category"])


def test_months_and_categories_together(df):
    shown = get_expense_view(df, choose([FEB, MAR], ["Shopping", "Transfers"]))

    assert sorted(shown["amount"]) == [-59.90, -20.10]


def test_views_do_not_change_the_loaded_data(df):
    before = df.copy()

    for view_of in (get_month_scoped, get_expense_view, get_full_view):
        shown = view_of(df, choose([JAN]))
        shown["amount"] = 0

    pd.testing.assert_frame_equal(df, before)


# ── Numbers behind the charts ────────────────────────────────────────────────


def test_category_amounts_largest_first_and_adding_up(spending):
    by_category = agg_by_category(spending)

    assert list(by_category["category"]) == ["Shopping", "Food & Drink", "Subscriptions"]
    assert list(by_category["spent"]) == [cents(80.00), cents(28.00), cents(19.98)]
    assert by_category["spent"].sum() == cents(127.98)


def test_category_share(spending):
    share = agg_category_share(spending)

    # 80.00, 28.00 and 19.98 of 127.98.
    assert dict(zip(share["category"], share["share_pct"])) == {
        "Shopping": 62.5, "Food & Drink": 21.9, "Subscriptions": 15.6,
    }


def test_monthly_amounts(spending):
    rows = agg_monthly_trend(spending).itertuples(index=False, name=None)

    assert {(month, category): spent for month, category, spent in rows} == {
        (JAN, "Food & Drink"): cents(12.80),
        (JAN, "Subscriptions"): cents(9.99),
        (FEB, "Food & Drink"): cents(10.20),
        (FEB, "Shopping"): cents(59.90),
        (FEB, "Subscriptions"): cents(9.99),
        (MAR, "Food & Drink"): cents(5.00),
        (MAR, "Shopping"): cents(20.10),
    }


def test_daily_amounts_put_the_same_day_of_every_month_together(spending):
    rows = agg_daily_spend(spending).itertuples(index=False, name=None)

    assert {(day, category): spent for day, category, spent in rows} == {
        (1, "Food & Drink"): cents(5.00),
        (5, "Food & Drink"): cents(23.00),
        (14, "Shopping"): cents(59.90),
        (20, "Subscriptions"): cents(19.98),
        (31, "Shopping"): cents(20.10),
    }


def test_top_merchants(spending):
    top = agg_top_merchants(spending)

    assert list(top[["merchant", "category", "total", "txns"]].itertuples(index=False, name=None)) == [
        ("UNIQLO", "Shopping", cents(80.00), 2),
        ("TOAST BOX", "Food & Drink", cents(28.00), 4),
        ("SPOTIFY", "Subscriptions", cents(19.98), 2),
    ]


def test_top_merchants_stops_after_the_twelve_largest(tmp_path):
    data = statement(*[
        paid("05/01/2025", f"KIOSK {chr(64 + n)}", f"{n}.00", "POS") for n in range(1, 15)
    ])

    top = agg_top_merchants(get_expense_view(view(database_with(tmp_path / "x.db", data)), choose()))

    assert list(top["total"]) == [14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3]


def test_running_total_follows_the_calendar(spending):
    running = agg_cumulative_spend(spending)

    assert [d.strftime("%d %b") for d in running["transaction_date"]] == [
        "05 Jan", "20 Jan", "05 Feb", "14 Feb", "20 Feb", "01 Mar", "31 Mar",
    ]
    assert list(running["cumulative_spend"]) == [
        cents(12.80), cents(22.79), cents(32.99), cents(92.89),
        cents(102.88), cents(107.88), cents(127.98),
    ]


@pytest.mark.parametrize(
    "aggregate",
    [
        agg_by_category, agg_category_share, agg_monthly_trend,
        agg_daily_spend, agg_top_merchants, agg_cumulative_spend,
    ],
)
def test_nothing_to_show_gives_an_empty_result(nothing, aggregate):
    assert aggregate(nothing).empty


# ── Budgets ──────────────────────────────────────────────────────────────────


def limits(**by_name):
    names = {"food": "Food & Drink", "shopping": "Shopping", "subs": "Subscriptions",
             "transport": "Transport"}
    return pd.DataFrame(
        [(names[k], v) for k, v in by_name.items()], columns=["category", "monthly_limit"]
    ).astype({"category": "str", "monthly_limit": "float64"})


def variance(*args):
    result = get_budget_variance(*args)
    return {row["category"]: row for row in result.to_dict("records")}


@pytest.mark.parametrize(
    "limit, remaining, used",
    [
        pytest.param(80.01, 0.01, 99.9875, id="just under"),
        pytest.param(80.00, 0.00, 100.0, id="exactly on"),
        pytest.param(79.99, -0.01, 100.0125, id="just over"),
        pytest.param(40.00, -40.00, 200.0, id="double"),
    ],
)
def test_spending_around_a_limit(spending, limit, remaining, used):
    shopping = variance(spending, limits(shopping=limit))["Shopping"]

    assert shopping["spent"] == cents(80.00)
    assert shopping["monthly_limit"] == cents(limit)
    assert shopping["remaining"] == cents(remaining)
    assert shopping["utilisation_pct"] == pytest.approx(used, abs=0.001)


def test_limit_is_multiplied_by_the_months_shown(spending):
    food = variance(spending, limits(food=10.00), 3)["Food & Drink"]

    assert (food["monthly_limit"], food["spent"], food["remaining"]) == (
        cents(30.00), cents(28.00), cents(2.00),
    )


def test_budget_without_spending_and_spending_without_budget(spending):
    result = variance(spending, limits(transport=120.00, food=0.00))

    assert set(result) == {"Transport"} | SPENDING
    assert (result["Transport"]["spent"], result["Transport"]["remaining"]) == (0, 120.00)
    assert result["Transport"]["utilisation_pct"] == 0
    for unlimited, spent in (("Food & Drink", 28.00), ("Shopping", 80.00)):
        assert result[unlimited]["monthly_limit"] == 0
        assert result[unlimited]["remaining"] == cents(-spent)


def test_category_with_neither_budget_nor_spending_is_not_compared(spending):
    assert "Transport" not in variance(spending, limits(transport=0.00, food=10.00))


def test_cleared_limit_counts_as_no_limit(spending):
    result = variance(spending, limits(shopping=float("nan"), transport=float("nan")))

    assert result["Shopping"]["monthly_limit"] == 0
    assert "Transport" not in result


def test_budgets_with_nothing_to_show(nothing):
    assert get_budget_variance(nothing, limits(food=0.00)).empty
    assert set(variance(nothing, limits(food=10.00))) == {"Food & Drink"}


def test_comparing_does_not_change_the_limits(spending):
    budgets = limits(food=10.00)

    get_budget_variance(spending, budgets, 3)

    assert list(budgets["monthly_limit"]) == [10.00]


def test_limits_survive_saving(db):
    save_budgets(db, limits(food=300.50, shopping=0.00, subs=1234567890.12))

    saved = load_budgets(db)
    assert dict(zip(saved["category"], saved["monthly_limit"])) == {
        "Food & Drink": 300.50, "Shopping": 0.00, "Subscriptions": 1234567890.12,
    }


def test_saving_again_replaces_the_earlier_limits(db):
    save_budgets(db, limits(food=300.00, shopping=50.00))
    save_budgets(db, limits(food=250.00, shopping=float("nan")))

    saved = load_budgets(db).set_index("category")["monthly_limit"]
    assert len(saved) == 2
    assert saved["Food & Drink"] == 250.00
    assert pd.isna(saved["Shopping"])


def test_saving_limits_leaves_transactions_alone(db):
    before = query(db, "SELECT * FROM Transactions")

    save_budgets(db, limits(food=300.00))

    assert query(db, "SELECT * FROM Transactions") == before


def test_every_category_gets_a_budget_row_once():
    rows = add_missing_budget_rows(limits(food=300.50), ["Shopping", "Food & Drink"])

    assert list(rows.itertuples(index=False, name=None)) == [
        ("Food & Drink", 300.50), ("Shopping", 0.00),
    ]


def test_budget_rows_when_nothing_is_saved_yet(db):
    rows = add_missing_budget_rows(load_budgets(db), ["Shopping"])

    assert list(rows.itertuples(index=False, name=None)) == [("Shopping", 0.00)]
    assert rows["monthly_limit"].dtype == "float64"


def test_limit_of_a_category_that_is_no_longer_used_is_kept():
    rows = add_missing_budget_rows(limits(transport=80.00), ["Shopping"])

    assert dict(rows.itertuples(index=False, name=None)) == {"Transport": 80.00, "Shopping": 0.00}


# ── Changing a merchant's category ───────────────────────────────────────────


def categories_by_merchant(df):
    return {(m, c) for m, c in zip(df["merchant"], df["category"])}


def test_changing_a_category_moves_every_transaction_of_that_merchant(db):
    before = categories_by_merchant(view(db))

    update_merchant_category(db, "TOAST BOX", "Entertainment")

    # Without clearing anything here: the next page load must show the change.
    df = load_all_transactions(db)
    assert categories_by_merchant(df) == (
        before - {("TOAST BOX", "Food & Drink")} | {("TOAST BOX", "Entertainment")}
    )
    assert (df["merchant"] == "TOAST BOX").sum() == 4
    assert spent_by_category(get_expense_view(df, choose())) == {
        "Shopping": cents(80.00), "Entertainment": cents(28.00), "Subscriptions": cents(19.98),
    }


def test_changing_a_category_needs_the_exact_merchant(tmp_path):
    db = database_with(tmp_path / "x.db", statement(
        paid("05/01/2025", "KIOSK", "1.00", "POS"),
        paid("05/01/2025", "KIOSK 2", "2.00", "POS"),
    ))

    update_merchant_category(db, "KIOSK", "Transport")

    assert categories_by_merchant(view(db)) == {("KIOSK", "Transport"), ("KIOSK 2", "Shopping")}


def test_unknown_category_changes_nothing(db):
    before = categories_by_merchant(view(db))

    update_merchant_category(db, "TOAST BOX", "No such category")

    assert categories_by_merchant(view(db)) == before


def test_chosen_category_also_applies_to_later_imports(db):
    update_merchant_category(db, "TOAST BOX", "Entertainment")

    import_statement(db, statement(paid("02/04/2025", "TOAST BOX", "7.00", "POS")))

    df = view(db)
    assert set(df[df["merchant"] == "TOAST BOX"]["category"]) == {"Entertainment"}


def test_chosen_category_beats_the_sign_of_a_two_way_code(tmp_path):
    db = database_with(tmp_path / "x.db", statement(
        received("05/01/2025", "JOHN TAN", "50.00", "ICT"),
        paid("06/01/2025", "JOHN TAN", "30.00", "ICT"),
    ))

    update_merchant_category(db, "JOHN TAN", "Food & Drink")

    assert set(view(db)["category"]) == {"Food & Drink"}


def test_loaded_data_is_reread_after_saving_budgets(db):
    st.cache_data.clear()
    assert len(load_all_transactions(db)) == 14
    import_statement(db, statement(paid("02/04/2025", "TOAST BOX", "7.00", "POS")))

    save_budgets(db, limits(food=10.00))

    assert len(load_all_transactions(db)) == 15
