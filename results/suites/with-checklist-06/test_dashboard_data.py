"""The numbers behind the dashboard: dashboard/data.py."""

import pandas as pd
import pytest
from finance_helpers import build_database, execute, import_rows, merchant_category, query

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
    load_budgets,
    load_category_names,
    save_budgets,
    update_merchant_category,
)

LEDGER = [
    ("05/01/2025", "FAIRPRICE", "100.00", "", "POS"),       # Food & Drink
    ("20/01/2025", "NETFLIX", "15.00", "", "MST"),          # Subscriptions
    ("20/01/2025", "FAIRPRICE", "50.00", "", "POS"),
    ("25/01/2025", "ATM CASH", "200.00", "", "AWL"),        # Cash Withdrawals
    ("28/01/2025", "SALARY CREDIT", "", "3,000.00", "IBG"),  # Income
    ("05/02/2025", "FAIRPRICE", "30.00", "", "POS"),
    ("06/02/2025", "GRAB", "12.50", "", ""),                # Transport
    ("07/02/2025", "JOHN TAN", "40.00", "", "ICT"),         # PayNow & FAST
    ("08/02/2025", "JOHN TAN", "", "25.00", "ICT"),         # Income
    ("09/02/2025", "UNHEARD OF", "7.50", "", ""),           # Uncategorised
    ("10/02/2025", "TOP-UP TO PAYLAH!", "60.00", "", "ITR"),  # Transfers
]


@pytest.fixture
def db(tmp_path):
    return build_database(tmp_path / "finance.db", *LEDGER)


@pytest.fixture
def df(db):
    return load_all_transactions(db)


def show(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def spent(df):
    """{category: money spent}"""
    out = agg_by_category(df)
    return dict(zip(out["category"], out["spent"]))


# ------------------------------------------------------------------- loading


def test_every_transaction_is_loaded_newest_first(df):
    assert len(df) == len(LEDGER)
    assert df["transaction_date"].is_monotonic_decreasing
    newest = df.iloc[0]
    assert newest["merchant"] == "TOP-UP TO PAYLAH!"
    assert newest["amount"] == -60
    assert newest["month"] == "2025-02"
    assert newest["day"] == 10
    assert newest["transaction_date"] == pd.Timestamp("2025-02-10")


def test_each_transaction_has_the_right_category(df):
    found = {(m, a > 0): c for m, a, c in zip(df["merchant"], df["amount"], df["category"])}
    assert found == {
        ("FAIRPRICE", False): "Food & Drink",
        ("NETFLIX", False): "Subscriptions",
        ("ATM CASH", False): "Cash Withdrawals",
        ("SALARY CREDIT", True): "Income",
        ("GRAB", False): "Transport",
        ("JOHN TAN", False): "PayNow & FAST",
        ("JOHN TAN", True): "Income",
        ("UNHEARD OF", False): "Uncategorised",
        ("TOP-UP TO PAYLAH!", False): "Transfers",
    }


@pytest.mark.parametrize("money_in_first", [True, False])
def test_paynow_with_one_person_follows_the_sign_each_time(tmp_path, money_in_first):
    rows = [("05/01/2025", "JANE LIM", "", "20", "ICT"), ("06/01/2025", "JANE LIM", "30", "", "ICT")]
    db = build_database(tmp_path / "f.db", *(rows if money_in_first else rows[::-1]))
    df = load_all_transactions(db)
    assert dict(zip(df["amount"], df["category"])) == {20: "Income", -30: "PayNow & FAST"}


def test_a_paynow_merchant_moved_by_the_user_stays_moved(db):
    update_merchant_category(db, "JOHN TAN", "Food & Drink")
    df = load_all_transactions(db)
    assert set(df[df["merchant"] == "JOHN TAN"]["category"]) == {"Food & Drink"}


def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "none.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "none.db").exists()


def test_category_names_are_complete_and_sorted(db):
    names = load_category_names(db)
    assert names == sorted(names)
    assert names == sorted(n for (n,) in query(db, "SELECT name FROM Categories"))
    assert {"Food & Drink", "Income", "Uncategorised"} <= set(names)


# ----------------------------------------------------------------- filtering


def test_month_filter(df):
    jan = get_month_scoped(df, show(["2025-01"]))
    assert set(jan["month"]) == {"2025-01"}
    assert len(jan) == 5
    assert jan["amount"].sum() == pytest.approx(3000 - 365)
    assert len(get_month_scoped(df, show(["2025-01", "2025-02"]))) == len(LEDGER)
    assert len(get_month_scoped(df, show())) == len(LEDGER)


def test_spending_leaves_out_transfers_and_income(df):
    assert spent(get_expense_view(df, show())) == {
        "Food & Drink": 180, "Subscriptions": 15, "Transport": 12.5, "Uncategorised": 7.5,
    }


def test_spending_with_transfers_switched_on(df):
    assert spent(get_expense_view(df, show(transfers=True))) == {
        "Food & Drink": 180, "Subscriptions": 15, "Transport": 12.5, "Uncategorised": 7.5,
        "Cash Withdrawals": 200, "PayNow & FAST": 40, "Transfers": 60,
    }


def test_spending_by_month_and_category(df):
    view = get_expense_view(df, show(["2025-02"], ["Food & Drink", "Transport", "Income"]))
    assert spent(view) == {"Food & Drink": 30, "Transport": 12.5}
    assert (view["amount"] < 0).all()


def test_internal_transfers_are_not_spending(db):
    update_merchant_category(db, "GRAB", "Internal Transfers")
    df = load_all_transactions(db)
    assert "Internal Transfers" not in spent(get_expense_view(df, show()))
    assert spent(get_expense_view(df, show(transfers=True)))["Internal Transfers"] == 12.5


def test_log_hides_income_until_it_is_switched_on(df):
    assert (get_full_view(df, show())["amount"] < 0).all()
    assert len(get_full_view(df, show(income=True))) == len(LEDGER)


def test_log_by_month_and_category(df):
    view = get_full_view(df, show(["2025-01"], ["Food & Drink", "Income"], income=True))
    assert sorted(view["amount"]) == [-100, -50, 3000]


def test_filtering_does_not_change_the_loaded_data(df):
    before = df.copy()
    for choose in (get_month_scoped, get_expense_view, get_full_view):
        view = choose(df, show())
        view.loc[:, "amount"] = 0
        view.loc[:, "category"] = "CHANGED"
    pd.testing.assert_frame_equal(df, before)


# -------------------------------------------------------------------- totals


@pytest.fixture
def expenses(df):
    return get_expense_view(df, show())


def test_categories_are_listed_from_most_to_least_spent(expenses):
    assert agg_by_category(expenses)["category"].tolist() == [
        "Food & Drink", "Subscriptions", "Transport", "Uncategorised",
    ]


def test_category_share_adds_up_to_the_whole(expenses):
    out = agg_category_share(expenses)
    share = dict(zip(out["category"], out["share_pct"]))
    assert share["Food & Drink"] == pytest.approx(180 / 215 * 100, abs=0.051)
    assert share["Uncategorised"] == pytest.approx(7.5 / 215 * 100, abs=0.051)
    assert sum(share.values()) == pytest.approx(100, abs=0.3)


def test_monthly_totals(expenses):
    out = agg_monthly_trend(expenses)
    assert {(m, c): s for m, c, s in zip(out["month"], out["category"], out["spent"])} == {
        ("2025-01", "Food & Drink"): 150,
        ("2025-01", "Subscriptions"): 15,
        ("2025-02", "Food & Drink"): 30,
        ("2025-02", "Transport"): 12.5,
        ("2025-02", "Uncategorised"): 7.5,
    }


def test_daily_totals_go_by_day_of_the_month(expenses):
    out = agg_daily_spend(expenses)
    assert {(d, c): s for d, c, s in zip(out["day"], out["category"], out["spent"])} == {
        (5, "Food & Drink"): 130,       # 5 January and 5 February
        (20, "Food & Drink"): 50,
        (20, "Subscriptions"): 15,
        (6, "Transport"): 12.5,
        (9, "Uncategorised"): 7.5,
    }


def test_top_merchants(expenses):
    out = agg_top_merchants(expenses)
    assert out[["merchant", "category", "total", "txns"]].values.tolist() == [
        ["FAIRPRICE", "Food & Drink", 180, 3],
        ["NETFLIX", "Subscriptions", 15, 1],
        ["GRAB", "Transport", 12.5, 1],
        ["UNHEARD OF", "Uncategorised", 7.5, 1],
    ]


def test_top_merchants_keeps_the_biggest_ones(tmp_path):
    rows = [("05/01/2025", f"SHOP {n:02d}", str(n), "", "POS") for n in range(1, 21)]
    df = load_all_transactions(build_database(tmp_path / "f.db", *rows))
    assert agg_top_merchants(df)["total"].tolist() == list(range(20, 8, -1))
    assert agg_top_merchants(df, n=3)["merchant"].tolist() == ["SHOP 20", "SHOP 19", "SHOP 18"]


def test_running_total_goes_through_time(expenses):
    out = agg_cumulative_spend(expenses)
    assert out["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-05", "2025-01-20", "2025-02-05", "2025-02-06", "2025-02-09",
    ]
    assert out["cumulative_spend"].tolist() == [100, 165, 195, 207.5, 215]


@pytest.mark.parametrize(
    "total",
    [
        agg_by_category, agg_category_share, agg_monthly_trend,
        agg_daily_spend, agg_top_merchants, agg_cumulative_spend,
    ],
)
def test_totals_of_nothing_are_empty(expenses, total):
    assert total(expenses.iloc[0:0]).empty


# ------------------------------------------------------------------- budgets


def budgets(**limits):
    return pd.DataFrame(
        {"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]}
    )


def as_dict(df):
    assert df["category"].is_unique
    return dict(zip(df["category"], df["monthly_limit"]))


def test_budgets_are_saved_and_loaded(db):
    assert load_budgets(db).empty
    save_budgets(db, budgets(Transport=120.5, Shopping=0))
    assert as_dict(load_budgets(db)) == {"Transport": 120.5, "Shopping": 0}
    save_budgets(db, budgets(Transport=80, Shopping=40))
    assert as_dict(load_budgets(db)) == {"Transport": 80, "Shopping": 40}


def test_budgets_can_be_added_to_an_older_database(db):
    execute(db, "DROP TABLE Budgets")
    assert load_budgets(db).empty
    assert list(load_budgets(db).columns) == ["category", "monthly_limit"]
    save_budgets(db, budgets(Transport=120))
    assert as_dict(load_budgets(db)) == {"Transport": 120}


def test_saving_budgets_leaves_transactions_alone(db):
    save_budgets(db, budgets(Transport=120))
    assert len(load_all_transactions(db)) == len(LEDGER)


def test_every_category_gets_a_budget_row_once():
    out = add_missing_budget_rows(budgets(Transport=120, Donations=5), ["Shopping", "Transport"])
    assert as_dict(out) == {"Transport": 120, "Donations": 5, "Shopping": 0}
    empty = add_missing_budget_rows(budgets(), ["Shopping", "Transport"])
    assert as_dict(empty) == {"Shopping": 0, "Transport": 0}


@pytest.mark.parametrize("months", [1, 2, 6])
def test_spending_is_compared_with_the_limit_times_the_months(expenses, months):
    limits = pd.DataFrame(
        {
            "category": ["Food & Drink", "Transport", "Donations", "Education"],
            "monthly_limit": [100.0, 50.0, 10.0, 0.0],
        }
    )
    out = get_budget_variance(expenses, limits, months).set_index("category")
    assert out["monthly_limit"].to_dict() == {
        "Food & Drink": 100 * months, "Transport": 50 * months, "Donations": 10 * months,
        "Subscriptions": 0, "Uncategorised": 0,
    }
    assert out["spent"].to_dict() == {
        "Food & Drink": 180, "Transport": 12.5, "Donations": 0,
        "Subscriptions": 15, "Uncategorised": 7.5,
    }
    assert out.loc["Food & Drink", "remaining"] == 100 * months - 180
    assert out.loc["Food & Drink", "utilisation_pct"] == pytest.approx(180 / months)
    # The caller's table is not multiplied as well.
    assert limits["monthly_limit"].tolist() == [100, 50, 10, 0]


def test_a_limit_left_blank_counts_as_no_limit(db, expenses):
    blank = pd.DataFrame({"category": ["Food & Drink", "Donations"], "monthly_limit": [None, None]})
    save_budgets(db, blank.astype({"monthly_limit": "float64"}))
    rows = add_missing_budget_rows(load_budgets(db), ["Transport"])
    out = get_budget_variance(expenses, rows, 2).set_index("category")
    assert out.loc["Food & Drink", ["monthly_limit", "spent"]].tolist() == [0, 180]
    assert "Donations" not in out.index


def test_money_categories_have_no_budget():
    assert set(EXCLUDE_FROM_SPEND) == {
        "Income", "Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers",
    }


# -------------------------------------------------------- changing a category


def test_a_new_category_shows_at_once_and_only_for_that_merchant(db):
    before = load_all_transactions(db)
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    after = load_all_transactions(db)
    mine = after["merchant"] == "FAIRPRICE"
    assert mine.sum() == 3
    assert set(after[mine]["category"]) == {"Shopping"}
    pd.testing.assert_frame_equal(after[~mine], before[~mine])


def test_a_new_category_applies_to_later_imports(db):
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    import_rows(db, ("01/03/2025", "FAIRPRICE", "5", "", "POS"))
    assert merchant_category(db, "FAIRPRICE") == "Shopping"


def test_a_category_that_does_not_exist_is_not_saved(db):
    update_merchant_category(db, "FAIRPRICE", "No Such Category")
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink"
    assert "No Such Category" not in load_category_names(db)


def test_merchants_with_quotes_can_be_changed(tmp_path):
    name = "L'OCCITANE \"X\"; DROP TABLE Merchants;--"
    db = build_database(
        tmp_path / "f.db",
        ("05/01/2025", name, "5", "", "POS"),
        ("06/01/2025", "OTHER", "5", "", "POS"),
    )
    update_merchant_category(db, name.upper(), "Health & Wellness")
    assert merchant_category(db, name.upper()) == "Health & Wellness"
    assert merchant_category(db, "OTHER") == "Shopping"
