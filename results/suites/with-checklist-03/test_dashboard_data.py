"""The numbers behind the dashboard: dashboard/data.py."""

import pandas as pd
import pytest
from support import ROWS, connect, import_rows, make_db, merchant_category, query

from dashboard import data
from dashboard.data import FilterState

TRANSFERS = {"PayNow & FAST", "Cash Withdrawals"}


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "finance.db")


@pytest.fixture(scope="module")
def df(tmp_path_factory):
    """All transactions in support.ROWS. Tests must not change it."""
    return data.load_all_transactions(make_db(tmp_path_factory.mktemp("data") / "finance.db"))


def state(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def spending(df, **filters):
    return data.get_expense_view(df, state(**filters))


def as_dict(frame, key, value):
    return {k: round(v, 2) for k, v in zip(frame[key], frame[value])}


# ── loading ─────────────────────────────────────────────────────────────────

def test_every_transaction_is_loaded_newest_first(df):
    assert len(df) == len(ROWS)
    dates = df["transaction_date"].dt.strftime("%Y-%m-%d").tolist()
    assert dates == sorted(dates, reverse=True)
    assert dates[0] == "2025-03-11" and dates[-1] == "2025-01-05"


def test_each_row_has_its_merchant_category_month_and_day(df):
    grab = df[df["merchant"] == "GRAB"].iloc[0]
    assert grab["amount"] == -12.25
    assert grab["category"] == "Transport"
    assert grab["month"] == "2025-02"
    assert grab["day"] == 6
    assert grab["description"].startswith("GRAB* GPC-")
    shop = df[df["merchant"] == "ZZYZX TRADING"].iloc[0]
    assert shop["transaction_code"] == "POS"
    assert shop["code_description"].startswith("Point-of-Sale")


def test_one_merchant_in_both_directions_is_split_by_sign(df):
    """Money from Alex is income, and money to Alex is a payment, whichever came first."""
    alex = df[df["merchant"] == "PAYNOW TRANSFER ALEX"]
    assert dict(zip(alex["amount"], alex["category"])) == {-30.0: "PayNow & FAST", 45.0: "Income"}


def test_the_split_by_sign_also_works_when_the_income_came_first(tmp_path):
    db = make_db(
        tmp_path / "finance.db",
        ("01/01/2025", "ALEX", "", "45", "ICT"), ("02/01/2025", "ALEX", "30", "", "ICT"),
    )
    loaded = data.load_all_transactions(db)
    assert dict(zip(loaded["amount"], loaded["category"])) == {
        45.0: "Income", -30.0: "PayNow & FAST"
    }


def test_a_chosen_category_beats_the_split_by_sign(db):
    data.update_merchant_category(db, "PAYNOW TRANSFER ALEX", "Education")
    loaded = data.load_all_transactions(db)
    alex = loaded[loaded["merchant"] == "PAYNOW TRANSFER ALEX"]
    assert set(alex["category"]) == {"Education"}


def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "nothing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_category_names(missing) == []
    assert data.load_budgets(missing).empty
    assert not (tmp_path / "nothing.db").exists(), "looking must not create a file"


def test_category_names_are_complete_and_sorted(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert set(names) == {n for (n,) in query(db, "SELECT name FROM Categories")}
    assert {"Food & Drink", "Insurance", "Income", "Uncategorised"} <= set(names)


# ── filters ─────────────────────────────────────────────────────────────────

def test_month_filter_keeps_only_the_chosen_months(df):
    assert len(data.get_month_scoped(df, state(months=["2025-01"]))) == 4
    assert len(data.get_month_scoped(df, state(months=["2025-01", "2025-03"]))) == 6
    assert len(data.get_month_scoped(df, state())) == len(ROWS), "no month chosen means all"


def test_spending_hides_income_transfers_and_cash(df):
    view = spending(df)
    assert (view["amount"] < 0).all()
    assert not set(view["category"]) & (TRANSFERS | {"Income"})
    assert view["amount"].sum() == pytest.approx(-234.75)


def test_spending_can_include_transfers_but_never_income(df):
    view = spending(df, transfers=True, income=True)
    assert TRANSFERS <= set(view["category"])
    assert (view["amount"] < 0).all()
    assert view["amount"].sum() == pytest.approx(-464.75)


@pytest.mark.parametrize(
    "category", ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"]
)
def test_every_kind_of_transfer_is_hidden_from_spending(df, category):
    moved = df.assign(category=category)
    assert spending(moved).empty
    assert len(spending(moved, transfers=True)) == 8


def test_spending_filters_by_month_and_category_together(df):
    view = spending(df, months=["2025-01"], categories=["Food & Drink"])
    assert view["amount"].tolist() == [-40.0]
    view = spending(df, categories=["Food & Drink", "Transport"])
    assert sorted(view["amount"]) == [-60.0, -40.0, -12.25]


def test_the_log_view_shows_income_only_when_asked(df):
    assert len(data.get_full_view(df, state())) == 8
    assert (data.get_full_view(df, state())["amount"] < 0).all()
    assert len(data.get_full_view(df, state(income=True))) == len(ROWS)


def test_the_log_view_filters_by_month_and_category(df):
    view = data.get_full_view(df, state(months=["2025-02"], categories=["Income"], income=True))
    assert sorted(view["amount"]) == [45.0, 3100.0]


def test_filters_do_not_change_the_data_they_are_given(df):
    before = df.copy(deep=True)
    for view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        result = view(df, state())
        result["amount"] = 0
    pd.testing.assert_frame_equal(df, before)


# ── totals for the charts ───────────────────────────────────────────────────

def test_spending_by_category_is_positive_and_largest_first(df):
    result = data.agg_by_category(spending(df))
    assert list(zip(result["category"], result["spent"].round(2))) == [
        ("Food & Drink", 100.0), ("Shopping", 99.0), ("Subscriptions", 15.5),
        ("Transport", 12.25), ("Uncategorised", 8.0),
    ]


def test_category_shares_are_percentages_of_the_total(df):
    result = data.agg_category_share(spending(df))
    assert as_dict(result, "category", "share_pct") == {
        "Food & Drink": 42.6, "Shopping": 42.2, "Subscriptions": 6.6,
        "Transport": 5.2, "Uncategorised": 3.4,
    }


def test_monthly_spending_by_category(df):
    result = data.agg_monthly_trend(spending(df))
    found = {(m, c): round(s, 2) for m, c, s in result[["month", "category", "spent"]].values}
    assert found == {
        ("2025-01", "Food & Drink"): 40.0, ("2025-01", "Subscriptions"): 15.5,
        ("2025-02", "Food & Drink"): 60.0, ("2025-02", "Transport"): 12.25,
        ("2025-03", "Shopping"): 99.0, ("2025-03", "Uncategorised"): 8.0,
    }


def test_daily_spending_by_category(df):
    result = data.agg_daily_spend(spending(df))
    found = {(d, c): round(s, 2) for d, c, s in result[["day", "category", "spent"]].values}
    assert found == {
        (5, "Food & Drink"): 100.0, (5, "Subscriptions"): 15.5, (6, "Transport"): 12.25,
        (10, "Shopping"): 99.0, (11, "Uncategorised"): 8.0,
    }


def test_top_merchants_with_totals_and_counts(df):
    result = data.agg_top_merchants(spending(df))
    assert list(zip(result["merchant"], result["total"].round(2), result["txns"])) == [
        ("FAIRPRICE", 100.0, 2), ("ZZYZX TRADING", 99.0, 1), ("NETFLIX.COM", 15.5, 1),
        ("GRAB", 12.25, 1), ("MYSTERY PAYEE", 8.0, 1),
    ]


def test_top_merchants_are_the_largest_of_a_long_list(tmp_path):
    """The biggest spenders come last in the file and in the alphabet."""
    rows = [("05/01/2025", f"SHOP {i:02d}", str(i), "", "POS") for i in range(1, 31)]
    loaded = data.load_all_transactions(make_db(tmp_path / "finance.db", *rows))
    names = data.agg_top_merchants(spending(loaded))["merchant"].tolist()
    assert names == [f"SHOP {i:02d}" for i in range(30, 18, -1)]
    assert data.agg_top_merchants(spending(loaded), n=3)["merchant"].tolist() == names[:3]


def test_running_total_adds_up_in_date_order(df):
    result = data.agg_cumulative_spend(spending(df))
    dates = result["transaction_date"].dt.strftime("%Y-%m-%d")
    assert list(zip(dates, result["cumulative_spend"].round(2))) == [
        ("2025-01-05", 55.5), ("2025-02-05", 115.5), ("2025-02-06", 127.75),
        ("2025-03-10", 226.75), ("2025-03-11", 234.75),
    ]


def test_every_total_copes_with_no_spending(df):
    nothing = spending(df, months=["1999-01"])
    assert nothing.empty
    for total in (
        data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
        data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend,
    ):
        assert total(nothing).empty


# ── budgets ─────────────────────────────────────────────────────────────────

def budgets(**limits):
    names = {"food": "Food & Drink", "transport": "Transport", "education": "Education"}
    return pd.DataFrame(
        {"category": [names[k] for k in limits], "monthly_limit": [float(v) for v in limits.values()]}
    )


def test_saved_budgets_are_read_back_and_replace_the_old_ones(db):
    data.save_budgets(db, budgets(food=300.55, transport=80))
    assert as_dict(data.load_budgets(db), "category", "monthly_limit") == {
        "Food & Drink": 300.55, "Transport": 80.0
    }
    data.save_budgets(db, budgets(food=250, transport=80))
    assert as_dict(data.load_budgets(db), "category", "monthly_limit") == {
        "Food & Drink": 250.0, "Transport": 80.0
    }
    assert len(query(db, "SELECT * FROM Transactions")) == len(ROWS)


def test_a_database_from_before_budgets_existed_still_works(db):
    conn = connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    assert data.load_budgets(db).empty
    assert list(data.load_budgets(db).columns) == ["category", "monthly_limit"]
    data.save_budgets(db, budgets(food=10))
    assert as_dict(data.load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 10.0}


def test_categories_without_a_budget_are_listed_with_zero():
    result = data.add_missing_budget_rows(budgets(food=300), ["Transport", "Food & Drink"])
    assert result.values.tolist() == [["Food & Drink", 300.0], ["Transport", 0.0]]
    empty = pd.DataFrame(columns=["category", "monthly_limit"])
    assert data.add_missing_budget_rows(empty, ["Transport"]).values.tolist() == [["Transport", 0.0]]


def test_spending_is_compared_with_the_limit_for_the_months_shown(df):
    result = data.get_budget_variance(
        spending(df), budgets(food=50, transport=5, education=20), 3
    ).set_index("category")
    assert result.loc["Food & Drink", ["monthly_limit", "spent", "remaining"]].tolist() == [150, 100, 50]
    assert result.loc["Food & Drink", "utilisation_pct"] == pytest.approx(100 / 150 * 100)
    # over the limit
    assert result.loc["Transport", ["monthly_limit", "spent", "remaining"]].tolist() == [15, 12.25, 2.75]
    # a limit without spending, and spending without a limit
    assert result.loc["Education", ["monthly_limit", "spent"]].tolist() == [60, 0]
    assert result.loc["Shopping", ["monthly_limit", "spent"]].tolist() == [0, 99]


def test_the_limit_counts_once_for_one_month(df):
    result = data.get_budget_variance(spending(df, months=["2025-01"]), budgets(food=30))
    row = result.set_index("category").loc["Food & Drink"]
    assert row[["monthly_limit", "spent", "remaining"]].tolist() == [30, 40, -10]


def test_categories_with_neither_limit_nor_spending_are_not_compared(df):
    result = data.get_budget_variance(spending(df), budgets(food=30, education=0))
    assert "Education" not in set(result["category"])


def test_comparing_does_not_change_the_saved_limits(df):
    limits = budgets(food=50)
    data.get_budget_variance(spending(df), limits, 3)
    assert limits["monthly_limit"].tolist() == [50.0]


# ── changing a category ─────────────────────────────────────────────────────

def test_changing_a_category_moves_all_of_that_merchants_transactions(db):
    import_rows(db, ("05/04/2025", "FAIR ISLE", "5", "", ""), ("05/04/2025", "THE FAIRPRICE_", "5", "", ""))
    others = data.load_all_transactions(db)
    data.update_merchant_category(db, "FAIRPRICE", "Shopping")

    loaded = data.load_all_transactions(db)
    assert loaded.loc[loaded["merchant"] == "FAIRPRICE", "category"].tolist() == ["Shopping"] * 2
    rest = loaded["merchant"] != "FAIRPRICE"
    assert loaded.loc[rest, "category"].tolist() == others.loc[rest, "category"].tolist()
    assert loaded["amount"].tolist() == others["amount"].tolist()


def test_a_merchant_with_an_apostrophe_can_be_changed(db):
    import_rows(db, ("05/04/2025", "O'BRIEN'S CAFÉ", "5", "", "POS"))
    data.update_merchant_category(db, "O'BRIEN'S CAFÉ", "Education")
    assert merchant_category(db, "O'BRIEN'S CAFÉ") == "Education"


def test_an_unknown_category_changes_nothing(db):
    data.update_merchant_category(db, "FAIRPRICE", "No Such Category")
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink"
    assert ("No Such Category",) not in query(db, "SELECT name FROM Categories")


def test_saving_shows_up_at_once_although_results_are_cached(db):
    """Loaded data is kept in memory for a while. A save must clear it."""
    data.load_all_transactions(db)
    import_rows(db, ("05/04/2025", "NEW SHOP", "5", "", "POS"))
    data.save_budgets(db, budgets(food=1))
    assert "NEW SHOP" in set(data.load_all_transactions(db)["merchant"])

    data.update_merchant_category(db, "NEW SHOP", "Education")
    loaded = data.load_all_transactions(db)
    assert loaded.loc[loaded["merchant"] == "NEW SHOP", "category"].tolist() == ["Education"]
