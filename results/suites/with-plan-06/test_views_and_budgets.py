"""The data behind the dashboard (test plan, sections 4, 6 and 7): filters, totals, budgets, start."""

import os
import subprocess
import sys

import pandas as pd
import pytest

from helpers import (
    PROJECT, SAMPLE_CSV, create_database, import_file, load, query, snapshot, statement, stored)

# Spending without transfers: Food & Drink 35.30, Shopping 59.90, Subscriptions 9.99 = 105.19.
# Transfers: Cash Withdrawals 100.00, PayNow & FAST 30.00, Transfers 50.00 = 180.00.
# Income: 3,000.00 + 12.50 = 3,012.50.
ROWS = [
    "31/01/2025,KOPITIAM,10.10,,POS",
    "01/02/2025,KOPITIAM,20.20,,POS",
    "14/02/2025,SPOTIFY,9.99,,MST",
    "15/02/2025,ATM CASH WITHDRAWAL,100.00,,AWL",
    '16/02/2025,SALARY CREDIT FEB,,"3,000.00",IBG',
    "17/02/2025,BEN LIM,30.00,,ICT",
    "18/02/2025,ANN TAN,,12.50,ICT",
    "19/02/2025,TOP-UP TO PAYLAH! : 91234567,50.00,,ITR",
    "02/03/2025,UNIQLO,59.90,,POS",
    "05/03/2025,KOPITIAM,5.00,,POS",
]
MONTHS = ["2025-01", "2025-02", "2025-03"]
SPENDING = ["Food & Drink", "Shopping", "Subscriptions"]
TRANSFERS = ["Cash Withdrawals", "PayNow & FAST", "Transfers"]
ALL = [*SPENDING, *TRANSFERS, "Income"]


@pytest.fixture
def db(tmp_path):
    return create_database(tmp_path / "finance.db", *ROWS)


@pytest.fixture
def df(db):
    return load(db)


def state(months=MONTHS, categories=ALL, transfers=False, income=False):
    from dashboard.data import FilterState

    return FilterState(selected_months=list(months), selected_categories=list(categories),
                       show_transfers=transfers, show_income=income)


def spent(view) -> dict[str, float]:
    """What the chart of spending by category gets for a view."""
    from dashboard.data import agg_by_category

    return agg_by_category(view).set_index("category")["spent"].round(2).to_dict()


# --------------------------------------------------------------------- filters

@pytest.mark.parametrize("months, food, total", [
    (["2025-01"], 10.10, 10.10),
    (["2025-02"], 20.20, 30.19),
    (["2025-01", "2025-03"], 15.10, 75.00),
    (MONTHS, 35.30, 105.19),
    ([], 35.30, 105.19),              # None selected shows every month.
])
def test_spending_for_the_selected_months(df, months, food, total):
    from dashboard.data import get_expense_view

    found = spent(get_expense_view(df, state(months)))
    assert found["Food & Drink"] == food
    assert round(sum(found.values()), 2) == total


def test_month_scope_ignores_the_other_filters(df):
    from dashboard.data import get_month_scoped

    february = get_month_scoped(df, state(["2025-02"], ["Shopping"]))
    assert sorted(february["amount"]) == [-100.00, -50.00, -30.00, -20.20, -9.99, 12.50, 3000.00]
    assert len(get_month_scoped(df, state([]))) == len(ROWS)


def test_removing_a_category_lowers_spending_by_exactly_that_category(df):
    from dashboard.data import get_expense_view

    everything = {"Food & Drink": 35.30, "Shopping": 59.90, "Subscriptions": 9.99}
    assert spent(get_expense_view(df, state())) == everything
    for category in everything:
        rest = [c for c in ALL if c != category]
        expected = {c: v for c, v in everything.items() if c != category}
        assert spent(get_expense_view(df, state(categories=rest))) == expected


def test_transfers_and_income_stay_out_of_spending_until_switched_on(df):
    from dashboard.data import get_expense_view, get_full_view

    transfers = {"Cash Withdrawals": 100.00, "PayNow & FAST": 30.00, "Transfers": 50.00}
    hidden = spent(get_expense_view(df, state()))
    assert not set(hidden) & {*TRANSFERS, "Income"}
    assert spent(get_expense_view(df, state(transfers=True))) == {**hidden, **transfers}
    # Income never counts as spending. The switch adds it to the transaction log.
    assert spent(get_expense_view(df, state(income=True))) == hidden
    assert spent(get_expense_view(df, state(transfers=True, income=True))) == {**hidden, **transfers}
    assert (get_full_view(df, state())["amount"] < 0).all()
    log = get_full_view(df, state(income=True))
    assert sorted(log[log["amount"] > 0]["amount"]) == [12.50, 3000.00]
    assert len(log) == len(ROWS)


def test_log_follows_the_month_and_category_filters(df):
    from dashboard.data import get_full_view

    log = get_full_view(df, state(["2025-02"], ["Food & Drink", "Shopping", "Income"], income=True))
    assert sorted(log["amount"]) == [-20.20, 12.50, 3000.00]


def test_views_do_not_change_the_loaded_data(df):
    from dashboard.data import get_expense_view, get_full_view, get_month_scoped

    before = df.copy(deep=True)
    for get_view in (get_month_scoped, get_expense_view, get_full_view):
        view = get_view(df, state([]))
        view["amount"] = 0
    pd.testing.assert_frame_equal(df, before)


# -------------------------------------------------------------- chart figures

def test_figures_behind_each_chart(df):
    from dashboard import data

    view = data.get_expense_view(df, state())

    by_month = data.agg_monthly_trend(view).set_index(["month", "category"])["spent"].round(2)
    assert by_month.to_dict() == {
        ("2025-01", "Food & Drink"): 10.10, ("2025-02", "Food & Drink"): 20.20,
        ("2025-02", "Subscriptions"): 9.99, ("2025-03", "Food & Drink"): 5.00,
        ("2025-03", "Shopping"): 59.90}

    by_day = data.agg_daily_spend(view).set_index(["day", "category"])["spent"].round(2)
    assert by_day.to_dict() == {
        (31, "Food & Drink"): 10.10, (1, "Food & Drink"): 20.20, (14, "Subscriptions"): 9.99,
        (2, "Shopping"): 59.90, (5, "Food & Drink"): 5.00}

    merchants = data.agg_top_merchants(view)
    assert merchants["merchant"].tolist() == ["UNIQLO", "KOPITIAM", "SPOTIFY"]
    assert merchants["total"].round(2).tolist() == [59.90, 35.30, 9.99]
    assert merchants["txns"].tolist() == [1, 3, 1]
    assert data.agg_top_merchants(view, n=2)["merchant"].tolist() == ["UNIQLO", "KOPITIAM"]

    # 35.30, 59.90 and 9.99 out of 105.19.
    share = data.agg_category_share(view).set_index("category")["share_pct"]
    assert share.to_dict() == {"Food & Drink": 33.6, "Shopping": 56.9, "Subscriptions": 9.5}

    running = data.agg_cumulative_spend(view)
    assert running["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-31", "2025-02-01", "2025-02-14", "2025-03-02", "2025-03-05"]
    assert running["cumulative_spend"].round(2).tolist() == [10.10, 30.30, 40.29, 100.19, 105.19]


def test_same_day_in_two_months_is_added_up(tmp_path):
    from dashboard import data

    df = load(create_database(
        tmp_path / "two.db", "05/01/2025,KOPITIAM,1.00,,POS", "05/01/2025,KOPITIAM,2.00,,POS",
        "05/02/2025,KOPITIAM,4.00,,POS"))
    assert data.agg_daily_spend(df)[["day", "spent"]].values.tolist() == [[5, 7.00]]
    assert data.agg_cumulative_spend(df)["cumulative_spend"].tolist() == [3.00, 7.00]


def test_nothing_to_show_is_not_an_error(df):
    from dashboard import data

    empty = data.get_expense_view(df, state(["2025-01"], ["Shopping"]))
    assert empty.empty
    for figures in (data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
                    data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend):
        assert figures(empty).empty
    assert data.get_budget_variance(empty, limits()).empty


# --------------------------------------------------------------------- budgets

def limits(**by_name) -> pd.DataFrame:
    names = {"food": "Food & Drink", "shopping": "Shopping", "education": "Education"}
    return pd.DataFrame({"category": pd.Series([names[k] for k in by_name], dtype="str"),
                         "monthly_limit": pd.Series(by_name.values(), dtype="float64")})


def saved(db) -> dict[str, float]:
    from dashboard.data import load_budgets

    return load_budgets(str(db)).set_index("category")["monthly_limit"].to_dict()


def test_limits_are_saved_changed_and_cleared(db):
    from dashboard.data import save_budgets

    transactions = stored(db)
    assert saved(db) == {}
    save_budgets(str(db), limits(food=300.00, shopping=80.00))
    assert saved(db) == {"Food & Drink": 300.00, "Shopping": 80.00}
    save_budgets(str(db), limits(food=250.55, shopping=0))
    assert saved(db) == {"Food & Drink": 250.55, "Shopping": 0}
    assert stored(db) == transactions


@pytest.mark.parametrize("limit", [0.0, 0.01, 99.95, 12_345_678_901.25])
def test_limits_are_stored_exactly(db, limit):
    from dashboard.data import save_budgets

    save_budgets(str(db), limits(food=limit))
    assert saved(db) == {"Food & Drink": limit}


def test_budget_table_lists_each_category_once_and_keeps_saved_limits():
    from dashboard.data import add_missing_budget_rows

    table = add_missing_budget_rows(
        limits(food=300.00, education=20.00), ["Shopping", "Food & Drink", "Transport"])
    assert table.set_index("category")["monthly_limit"].to_dict() == {
        "Food & Drink": 300.00, "Education": 20.00, "Shopping": 0.0, "Transport": 0.0}
    assert table["category"].is_unique
    first_time = add_missing_budget_rows(limits(), ["Shopping"])
    assert first_time.values.tolist() == [["Shopping", 0.0]]


def compare(df, budgets, months=1) -> dict[str, tuple]:
    """The comparison as {category: (limit, spent, remaining, percentage used)}."""
    from dashboard.data import get_budget_variance, get_expense_view

    table = get_budget_variance(get_expense_view(df, state()), budgets, months).round(2)
    columns = ["category", "monthly_limit", "spent", "remaining", "utilisation_pct"]
    return {row[0]: tuple(row[1:]) for row in table[columns].itertuples(index=False)}


@pytest.mark.parametrize("limit, remaining", [(35.31, 0.01), (35.30, 0.00), (35.29, -0.01)],
                         ids=["just under", "exactly on", "just over"])
def test_spending_around_a_limit(df, limit, remaining):
    from dashboard.data import get_budget_variance, get_expense_view

    row = get_budget_variance(get_expense_view(df, state()), limits(food=limit)).set_index("category")
    food = row.loc["Food & Drink"]
    assert round(food["remaining"], 2) == remaining
    # Rounded finely enough to tell one cent from exactly on the limit.
    used = round(food["utilisation_pct"], 4)
    assert (used > 100) == (remaining < 0) and (used < 100) == (remaining > 0)


def test_budget_without_spending_and_spending_without_budget(df):
    found = compare(df, limits(food=100.00, education=50.00))
    assert found["Education"] == (50.00, 0.00, 50.00, 0.00)
    assert found["Food & Drink"] == (100.00, 35.30, 64.70, 35.30)
    assert found["Shopping"][:3] == (0.00, 59.90, -59.90)
    assert found["Subscriptions"][:3] == (0.00, 9.99, -9.99)
    assert set(found) == {"Education", "Food & Drink", "Shopping", "Subscriptions"}


def test_no_limit_and_no_spending_is_left_out_of_the_comparison(df):
    assert "Education" not in compare(df, limits(education=0.0))


def test_cleared_limit_counts_as_no_limit(df):
    assert compare(df, limits(food=None))["Food & Drink"][:3] == (0.00, 35.30, -35.30)


def test_limit_is_multiplied_by_the_months_shown_without_changing_the_table(df):
    budgets = limits(food=50.00)
    assert compare(df, budgets, months=3)["Food & Drink"][:3] == (150.00, 35.30, 114.70)
    assert compare(df, budgets, months=1)["Food & Drink"][:3] == (50.00, 35.30, 14.70)
    assert budgets["monthly_limit"].tolist() == [50.00]


# ------------------------------------------------------------------- first start

def test_first_start_creates_the_sample_and_later_starts_change_nothing(tmp_path):
    from core.bootstrap import ensure_database

    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13
    assert stored(db)[0][0] == "2025-01-02" and stored(db)[-1] == ("2025-01-20", "INTEREST CREDIT", 1.20)
    import_file(db, statement(*ROWS))
    before = snapshot(db)
    assert ensure_database(str(db)) is False
    assert snapshot(db) == before


def test_failed_first_start_leaves_no_half_made_database(tmp_path):
    from core.bootstrap import ensure_database

    db, bad = tmp_path / "finance.db", tmp_path / "bad.csv"
    bad.write_bytes(b"not,a,statement\n1,2,3\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=bad)
    assert not list(tmp_path.glob("finance*"))
    assert ensure_database(str(db)) is True


def test_command_line_import_builds_the_same_data(tmp_path):
    """The dashboard tells the user to run etl.py when a database has no transactions."""
    from core.bootstrap import ensure_database

    ensure_database(str(tmp_path / "app.db"))
    db = tmp_path / "cli.db"
    for options in ([], [], ["--reset"]):
        subprocess.run(
            [sys.executable, "etl.py", "--csv", str(SAMPLE_CSV), "--db", str(db), *options],
            cwd=PROJECT, env={**os.environ, "PYTHONIOENCODING": "utf-8"}, check=True, capture_output=True)
        assert stored(db) == stored(tmp_path / "app.db")
        assert load(db)["category"].tolist() == load(tmp_path / "app.db")["category"].tolist()


def test_bank_codes_are_available_from_the_start(tmp_path):
    db = create_database(tmp_path / "finance.db", "05/01/2025,SHOP,1.00,,POS")
    codes = dict(query(db, "SELECT code, description FROM TransactionCodes"))
    assert codes["AIA"] == "Bill Payment to AIA"
    assert codes["ACO"] == codes["ACOE"] == "Cashier's Order Equivalent"  # Listed as "ACO / ACOE".


def test_missing_database_gives_empty_results(tmp_path):
    from dashboard.data import load_budgets, load_category_names

    missing = tmp_path / "missing.db"
    assert load(missing).empty
    assert load_category_names(str(missing)) == []
    assert load_budgets(str(missing)).empty
    assert not missing.exists()
