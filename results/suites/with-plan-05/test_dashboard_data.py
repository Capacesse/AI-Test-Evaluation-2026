"""
The figures behind the dashboard, from dashboard/data.py: sections 4, 5 and 6 of
TEST_PLAN.md, without a browser.

The expected numbers are worked out by hand from THREE_MONTHS in helpers.py.
"""

import pandas as pd
import pytest

from dashboard import data
from dashboard.data import FilterState
from helpers import THREE_MONTHS, import_statement, new_database, query, statement

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", THREE_MONTHS)


@pytest.fixture(scope="module")
def df(tmp_path_factory):
    return data.load_all_transactions(
        new_database(tmp_path_factory.mktemp("three_months") / "finance.db", THREE_MONTHS))


def show(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(list(months), list(categories), transfers, income)


def total(frame, column="amount") -> float:
    return round(float(frame[column].sum()), 2)


def pairs(frame, key, value) -> dict:
    return {k: round(float(v), 2) for k, v in zip(frame[key], frame[value])}


# -- reading the database ---------------------------------------------------

def test_transactions_are_read_newest_first_with_their_month_and_day(df):
    assert len(df) == 12
    first, last = df.iloc[0], df.iloc[-1]
    assert (first["merchant"], first["month"], first["day"], first["amount"]) == (
        "SINGAPORE POWER", MAR, 31, -120.45)
    assert (last["month"], last["day"]) == (JAN, 5)
    assert df["transaction_date"].is_monotonic_decreasing
    assert df["is_expense"].tolist() == (df["amount"] < 0).tolist()


def test_no_database_file_reads_as_empty(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_category_names(missing) == []
    assert data.load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_category_names_offered_for_a_change(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    # Every category that ABOUT.md mentions can be chosen.
    assert {"Cash Withdrawals", "Income", "PayNow & FAST", "Insurance", "Subscriptions",
            "Shopping", "Uncategorised", "Transfers"} <= set(names)


# -- months -----------------------------------------------------------------

@pytest.mark.parametrize("months, spent, income", [
    ([JAN], -170.00, 3000.00),
    ([MAR], -150.75, 0.55),
    ([JAN, MAR], -320.75, 3000.55),
    ([JAN, FEB, MAR], -430.85, 6000.55),
    # ABOUT.md does not say what "none" means. The app treats it as "no filter".
    ([], -430.85, 6000.55),
])
def test_month_scope(df, months, spent, income):
    scoped = data.get_month_scoped(df, show(months))
    assert total(scoped[scoped["amount"] < 0]) == spent
    assert total(scoped[scoped["amount"] > 0]) == income


def test_month_scope_ignores_the_other_filters(df):
    scoped = data.get_month_scoped(df, show([JAN], ["Food & Drink"]))
    assert len(scoped) == 5


# -- the spending view ------------------------------------------------------

def test_spending_view_hides_transfers_and_income_at_first(df):
    view = data.get_expense_view(df, show())
    assert total(view) == -250.85
    assert set(view["category"]) == {"Food & Drink", "Subscriptions", "Shopping", "Utilities"}


@pytest.mark.parametrize("transfers, income, spent", [
    (True, False, -430.85), (False, True, -250.85), (True, True, -430.85),
])
def test_spending_view_with_transfers_or_income_switched_on(df, transfers, income, spent):
    view = data.get_expense_view(df, show(transfers=transfers, income=income))
    assert total(view) == spent
    assert (view["amount"] < 0).all()


@pytest.mark.parametrize("removed, worth", [
    ("Food & Drink", 60.60), ("Subscriptions", 9.90), ("Shopping", 59.90), ("Utilities", 120.45),
])
def test_removing_a_category_lowers_spending_by_exactly_that_category(df, removed, worth):
    keep = [c for c in df["category"].unique() if c != removed]
    view = data.get_expense_view(df, show(categories=keep))
    assert total(view) == round(-250.85 + worth, 2)
    assert removed not in set(view["category"])


def test_spending_view_for_one_month_and_one_category(df):
    view = data.get_expense_view(df, show([FEB], ["Food & Drink"]))
    assert view["amount"].tolist() == [-20.20]


# -- the rows of the transaction log ----------------------------------------

def test_log_hides_income_until_it_is_switched_on(df):
    assert (data.get_full_view(df, show())["amount"] < 0).all()
    everything = data.get_full_view(df, show(transfers=True, income=True))
    assert len(everything) == 12
    assert total(everything) == 5569.70


def test_log_follows_the_month_and_category_filters(df):
    view = data.get_full_view(df, show([JAN, FEB], ["Food & Drink", "Income"], income=True))
    assert sorted(view["amount"]) == [-20.20, -10.10, 3000.00, 3000.00]


# -- the tables behind the charts -------------------------------------------

@pytest.fixture(scope="module")
def spending(df):
    return data.get_expense_view(df, show())


def test_spending_by_category(spending):
    table = data.agg_by_category(spending)
    assert list(pairs(table, "category", "spent").items()) == [  # largest first
        ("Utilities", 120.45), ("Food & Drink", 60.60), ("Shopping", 59.90), ("Subscriptions", 9.90)]


def test_share_of_each_category(spending):
    # 120.45, 60.60, 59.90 and 9.90 out of 250.85
    table = data.agg_category_share(spending)
    assert pairs(table, "category", "share_pct") == {
        "Utilities": 48.0, "Food & Drink": 24.2, "Shopping": 23.9, "Subscriptions": 3.9}


def test_spending_by_month(spending):
    table = data.agg_monthly_trend(spending)
    assert {(m, c): round(v, 2) for m, c, v in zip(table["month"], table["category"], table["spent"])} == {
        (JAN, "Food & Drink"): 10.10, (JAN, "Subscriptions"): 9.90,
        (FEB, "Food & Drink"): 20.20, (FEB, "Shopping"): 59.90,
        (MAR, "Food & Drink"): 30.30, (MAR, "Utilities"): 120.45}


def test_spending_by_day_of_the_month(spending):
    table = data.agg_daily_spend(spending)
    assert {(d, c): round(v, 2) for d, c, v in zip(table["day"], table["category"], table["spent"])} == {
        (5, "Food & Drink"): 30.30,  # 5 January and 5 February
        (5, "Subscriptions"): 9.90, (14, "Shopping"): 59.90,
        (1, "Food & Drink"): 30.30, (31, "Utilities"): 120.45}


def test_top_merchants(spending):
    table = data.agg_top_merchants(spending)
    assert list(zip(table["merchant"], table["category"], table["total"].round(2), table["txns"])) == [
        ("SINGAPORE POWER", "Utilities", 120.45, 1),
        ("KOPITIAM BEDOK", "Food & Drink", 60.60, 3),
        ("UNIQLO ION", "Shopping", 59.90, 1),
        ("SPOTIFY", "Subscriptions", 9.90, 1)]


def test_top_merchants_leaves_out_the_smallest():
    many = pd.DataFrame({
        "merchant": [f"SHOP {n}" for n in range(1, 14)],
        "category": "Shopping",
        "amount": [-float(n) for n in range(1, 14)]})
    assert data.agg_top_merchants(many)["merchant"].tolist() == [f"SHOP {n}" for n in range(13, 1, -1)]
    assert data.agg_top_merchants(many, n=2)["merchant"].tolist() == ["SHOP 13", "SHOP 12"]


def test_running_total(spending):
    table = data.agg_cumulative_spend(spending)
    assert {d.strftime("%d %b"): round(v, 2)
            for d, v in zip(table["transaction_date"], table["cumulative_spend"])} == {
        "05 Jan": 20.00, "05 Feb": 40.20, "14 Feb": 100.10, "01 Mar": 130.40, "31 Mar": 250.85}
    assert table["transaction_date"].is_monotonic_increasing


def test_every_table_adds_up_to_the_spending_shown(spending):
    assert total(spending) == -250.85
    assert total(data.agg_by_category(spending), "spent") == 250.85
    assert total(data.agg_monthly_trend(spending), "spent") == 250.85
    assert total(data.agg_daily_spend(spending), "spent") == 250.85
    assert total(data.agg_top_merchants(spending), "total") == 250.85


def test_filters_that_leave_nothing_give_empty_tables(df):
    nothing = data.get_expense_view(df, show([JAN], ["Utilities"]))
    assert nothing.empty
    for table in (data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
                  data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend):
        assert table(nothing).empty
    assert data.get_budget_variance(nothing, budgets({"Shopping": 0.0})).empty


# -- changing a merchant's category -----------------------------------------

def categories(db) -> dict:
    frame = data.load_all_transactions(db)
    return frame.groupby("merchant")["category"].unique().map(list).to_dict()


def test_new_category_applies_to_every_transaction_of_that_merchant_only(db):
    before = categories(db)
    data.update_merchant_category(db, "KOPITIAM BEDOK", "Entertainment")
    assert categories(db) == {**before, "KOPITIAM BEDOK": ["Entertainment"]}


def test_transactions_imported_later_keep_the_new_category(db):
    data.update_merchant_category(db, "KOPITIAM BEDOK", "Entertainment")
    import_statement(db, statement("02/04/2025,KOPITIAM BEDOK,40.40,,POS"))
    data.load_all_transactions.clear()
    frame = data.load_all_transactions(db)
    kopitiam = frame[frame["merchant"] == "KOPITIAM BEDOK"]
    assert kopitiam["category"].tolist() == ["Entertainment"] * 4


def test_new_category_is_kept_for_a_merchant_with_a_two_way_code(db):
    import_statement(db, statement("16/01/2025,PAYNOW TO JOHN TAN,,5.00,ICT"))
    data.update_merchant_category(db, "PAYNOW TO JOHN TAN", "Food & Drink")
    assert categories(db)["PAYNOW TO JOHN TAN"] == ["Food & Drink"]


@pytest.mark.parametrize("merchant, category", [
    ("KOPITIAM BEDOK", "NO SUCH CATEGORY"), ("NO SUCH SHOP", "Entertainment")])
def test_unknown_names_change_nothing(db, merchant, category):
    before = categories(db)
    data.update_merchant_category(db, merchant, category)
    assert categories(db) == before


# -- budgets ----------------------------------------------------------------

def budgets(limits: dict) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": list(limits.values())})


def spent(amounts: dict) -> pd.DataFrame:
    return pd.DataFrame({"category": list(amounts), "amount": [-a for a in amounts.values()]})


def variance(amounts: dict, limits: dict, months: int = 1) -> dict:
    table = data.get_budget_variance(spent(amounts), budgets(limits), months)
    return {row.category: (round(row.spent, 2), round(row.monthly_limit, 2), round(row.remaining, 2))
            for row in table.itertuples()}


def test_a_new_database_has_no_limits(db):
    assert data.load_budgets(db).empty


@pytest.mark.parametrize("limit", [0.0, 0.05, 150.55, 1_000_000_000.99])
def test_limit_is_stored_to_the_cent(db, limit):
    data.save_budgets(db, budgets({"Food & Drink": limit, "Utilities": 200.0}))
    assert pairs(data.load_budgets(db), "category", "monthly_limit") == {
        "Food & Drink": limit, "Utilities": 200.0}


def test_limit_can_be_changed_and_cleared(db):
    data.save_budgets(db, budgets({"Food & Drink": 100.0, "Utilities": 200.0}))
    data.save_budgets(db, budgets({"Food & Drink": 120.0, "Utilities": 200.0}))
    assert query(db, "SELECT * FROM Budgets ORDER BY category") == [("Food & Drink", 120.0), ("Utilities", 200.0)]
    data.save_budgets(db, budgets({"Food & Drink": None, "Utilities": 200.0}))
    stored = data.load_budgets(db).set_index("category")["monthly_limit"]
    assert pd.isna(stored["Food & Drink"]) or stored["Food & Drink"] == 0
    assert stored["Utilities"] == 200.0


def test_saving_limits_leaves_the_transactions_alone(db):
    before = query(db, "SELECT * FROM Transactions")
    data.save_budgets(db, budgets({"Food & Drink": 100.0}))
    assert query(db, "SELECT * FROM Transactions") == before


def test_every_spending_category_gets_a_row_and_saved_limits_stay():
    table = data.add_missing_budget_rows(budgets({"Food & Drink": 100.0}), ["Utilities", "Food & Drink"])
    assert pairs(table, "category", "monthly_limit") == {"Food & Drink": 100.0, "Utilities": 0.0}
    assert len(table) == 2


@pytest.mark.parametrize("amount, remaining, used", [
    (99.99, 0.01, 99.99), (100.00, 0.00, 100.00), (100.01, -0.01, 100.01)])
def test_spending_just_under_on_and_over_a_limit(amount, remaining, used):
    table = data.get_budget_variance(spent({"Food & Drink": amount}), budgets({"Food & Drink": 100.0}))
    assert len(table) == 1
    assert table["remaining"].item() == pytest.approx(remaining, abs=1e-6)
    assert table["utilisation_pct"].item() == pytest.approx(used, abs=1e-6)


def test_several_purchases_count_together_against_a_limit():
    purchases = pd.DataFrame({"category": ["Food & Drink"] * 3, "amount": [-10.10, -20.20, -30.30]})
    table = data.get_budget_variance(purchases, budgets({"Food & Drink": 60.0}))
    assert table["spent"].item() == pytest.approx(60.60)
    assert table["remaining"].item() == pytest.approx(-0.60)


def test_limit_without_spending_and_spending_without_a_limit():
    assert variance({"Shopping": 20.0}, {"Shopping": 0.0, "Utilities": 50.0, "Transport": 0.0}) == {
        "Shopping": (20.0, 0.0, -20.0),   # spending, no limit
        "Utilities": (0.0, 50.0, 50.0),   # limit, no spending
    }                                     # Transport has neither and is not listed


def test_spending_in_a_category_missing_from_the_budget_table_is_still_listed():
    assert variance({"Shopping": 20.0}, {"Utilities": 50.0})["Shopping"] == (20.0, 0.0, -20.0)


def test_a_cleared_limit_counts_as_no_limit():
    assert variance({"Shopping": 20.0}, {"Shopping": None, "Utilities": None}) == {"Shopping": (20.0, 0.0, -20.0)}


@pytest.mark.parametrize("months, limit, remaining", [(1, 100.0, 40.0), (2, 200.0, 140.0), (3, 300.0, 240.0)])
def test_limit_is_multiplied_by_the_number_of_months(months, limit, remaining):
    assert variance({"Food & Drink": 60.0}, {"Food & Drink": 100.0}, months) == {
        "Food & Drink": (60.0, limit, remaining)}
