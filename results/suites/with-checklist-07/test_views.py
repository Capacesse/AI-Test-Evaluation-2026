"""The figures behind the page: filters and totals in dashboard/data.py."""

import pandas as pd
import pytest

from helpers import TWO_MONTHS, build_database

from dashboard.data import (
    EXCLUDE_FROM_SPEND,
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
)


@pytest.fixture(scope="module")
def everything(tmp_path_factory):
    db = build_database(tmp_path_factory.mktemp("views") / "finance.db", *TWO_MONTHS)
    return load_all_transactions(str(db))


def state(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(list(months), list(categories), transfers, income)


def amounts(df) -> list[float]:
    return sorted(df["amount"])


# --- filters ----------------------------------------------------------------

def test_spending_hides_income_and_transfers(everything):
    assert amounts(get_expense_view(everything, state())) == [-60, -40, -20, -15, -7.5]


def test_transfers_can_be_switched_on(everything):
    view = get_expense_view(everything, state(transfers=True))
    assert amounts(view) == [-300, -100, -60, -40, -20, -15, -7.5]
    assert (view["amount"] < 0).all(), "money coming in is never spending"


def test_every_kind_of_transfer_is_hidden_from_spending():
    kinds = ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"]
    df = pd.DataFrame({"category": kinds + ["Shopping"], "amount": [-1.0] * 5, "month": ["2025-01"] * 5})
    assert list(get_expense_view(df, state())["category"]) == ["Shopping"]
    assert len(get_expense_view(df, state(transfers=True))) == 5
    assert set(kinds + ["Income"]) == set(EXCLUDE_FROM_SPEND), "none of these gets a budget row"


def test_months_and_categories_filter_spending(everything):
    assert amounts(get_expense_view(everything, state(["2025-04"]))) == [-60, -7.5]
    assert amounts(get_expense_view(everything, state(categories=["Food & Drink"]))) == [-60, -40, -15]
    assert amounts(get_expense_view(everything, state(["2025-03"], ["Food & Drink"]))) == [-40, -15]
    assert get_expense_view(everything, state(["2025-03"], ["Uncategorised"])).empty


def test_the_log_shows_income_only_when_switched_on(everything):
    assert (get_full_view(everything, state())["amount"] < 0).all()
    assert len(get_full_view(everything, state(income=True))) == len(TWO_MONTHS)
    assert amounts(get_full_view(everything, state(["2025-04"], ["Income"], income=True))) == [25]


def test_the_month_scope_keeps_income_and_transfers(everything):
    assert amounts(get_month_scoped(everything, state(["2025-04"]))) == [-100, -60, -7.5, 25]
    assert len(get_month_scoped(everything, state())) == len(TWO_MONTHS)


def test_filters_do_not_change_the_loaded_data(everything):
    before = everything.copy()
    for view in (get_month_scoped, get_expense_view, get_full_view):
        view(everything, state(["2025-03"], ["Shopping"], True, True))
    pd.testing.assert_frame_equal(everything, before)


# --- totals -----------------------------------------------------------------

@pytest.fixture
def spending(everything):
    return get_expense_view(everything, state())


def test_spending_by_category_is_largest_first(spending):
    assert list(agg_by_category(spending).itertuples(index=False, name=None)) == [
        ("Food & Drink", 115.0), ("Subscriptions", 20.0), ("Uncategorised", 7.5),
    ]


def test_category_shares(spending):
    shares = agg_category_share(spending).set_index("category")["share_pct"]
    assert shares.to_dict() == {"Food & Drink": 80.7, "Subscriptions": 14.0, "Uncategorised": 5.3}


def test_spending_by_month(spending):
    found = agg_monthly_trend(spending).set_index(["month", "category"])["spent"].to_dict()
    assert found == {("2025-03", "Food & Drink"): 55.0, ("2025-03", "Subscriptions"): 20.0,
                     ("2025-04", "Food & Drink"): 60.0, ("2025-04", "Uncategorised"): 7.5}


def test_spending_by_day_of_the_month(spending):
    found = agg_daily_spend(spending).set_index(["day", "category"])["spent"].to_dict()
    assert found == {(10, "Food & Drink"): 55.0, (12, "Subscriptions"): 20.0,
                     (2, "Food & Drink"): 60.0, (5, "Uncategorised"): 7.5}


def test_top_merchants_are_the_largest_of_all():
    # The largest come last, so taking the first rows before sorting would miss them.
    df = pd.DataFrame({"merchant": [f"SHOP {i:02d}" for i in range(1, 21)] + ["SHOP 20"],
                       "category": "Shopping", "amount": [-float(i) for i in range(1, 21)] + [-5.0]})
    top = agg_top_merchants(df)
    assert list(top["merchant"]) == [f"SHOP {i:02d}" for i in range(20, 8, -1)]
    assert (top.iloc[0]["total"], top.iloc[0]["txns"]) == (25.0, 2)
    assert list(agg_top_merchants(df, 3)["total"]) == [25.0, 19.0, 18.0]


def test_the_running_total_adds_up_in_date_order(spending):
    total = agg_cumulative_spend(spending.sample(frac=1, random_state=1))
    assert list(total["transaction_date"].dt.strftime("%Y-%m-%d")) == [
        "2025-03-10", "2025-03-12", "2025-04-02", "2025-04-05"]
    assert list(total["cumulative_spend"]) == [55.0, 75.0, 135.0, 142.5]


# --- budgets ----------------------------------------------------------------

def budgets(**limits) -> pd.DataFrame:
    return pd.DataFrame({"category": [k.replace("_", " & ") for k in limits],
                         "monthly_limit": [float(v) for v in limits.values()]})


@pytest.mark.parametrize("months, limit", [(1, 100.0), (2, 200.0), (12, 1200.0)])
def test_a_budget_is_multiplied_by_the_months_shown(spending, months, limit):
    row = get_budget_variance(spending, budgets(Food_Drink=100), months).set_index("category").loc["Food & Drink"]
    assert (row["monthly_limit"], row["spent"], row["remaining"]) == (limit, 115.0, limit - 115.0)
    assert row["utilisation_pct"] == pytest.approx(115.0 / limit * 100)


def test_budgets_without_spending_and_spending_without_a_budget_both_show(spending):
    out = get_budget_variance(spending, budgets(Transport=50, Education=0)).set_index("category")
    assert (out.loc["Transport", "spent"], out.loc["Transport", "remaining"]) == (0, 50)
    assert (out.loc["Food & Drink", "monthly_limit"], out.loc["Food & Drink", "spent"]) == (0, 115)
    assert "Education" not in out.index, "no limit and no spending: nothing to show"


def test_comparing_does_not_change_the_budgets(spending):
    mine = budgets(Food_Drink=100)
    get_budget_variance(spending, mine, 3)
    assert list(mine["monthly_limit"]) == [100.0]


def test_every_category_has_one_budget_row():
    out = add_missing_budget_rows(budgets(Transport=50, Education=10), ["Transport", "Shopping"])
    assert dict(out.itertuples(index=False)) == {"Transport": 50, "Education": 10, "Shopping": 0}
    assert len(out) == 3


# --- nothing to show --------------------------------------------------------

def test_no_spending_gives_empty_figures_not_errors(everything):
    nothing = get_expense_view(everything, state(["1999-01"]))
    assert nothing.empty
    for figure in (agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
                   agg_top_merchants, agg_cumulative_spend):
        assert len(figure(nothing)) == 0, figure.__name__
    out = get_budget_variance(nothing, budgets(Transport=50))
    assert out[["category", "spent", "remaining"]].values.tolist() == [["Transport", 0, 50]]
