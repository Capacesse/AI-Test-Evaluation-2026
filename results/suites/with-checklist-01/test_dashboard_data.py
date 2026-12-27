"""The numbers behind the dashboard: loading, filtering, adding up, budgets and category changes."""

import pandas as pd
import pytest
import streamlit as st

from helpers import build_database, import_rows, merchant_category, query

from dashboard import data
from dashboard.data import FilterState

ROWS = [
    "31/01/2025,FAIRPRICE XTRA BISHAN,40.00,,POS",
    "31/01/2025,FAIRPRICE XTRA JURONG,20.00,,POS",
    "15/01/2025,GRAB* GPC-000000000000,10.00,,",
    "07/01/2025,ACME PAYROLL,,3000.00,IBG",
    "08/01/2025,ATM BUGIS,100.00,,AWL",
    "09/01/2025,TOP-UP TO PAYLAH! : 1,50.00,,ITR",
    "01/02/2025,FAIRPRICE XTRA BISHAN,60.00,,POS",
    "15/02/2025,GRAB* GPC-000000000000,15.00,,",
    "10/02/2025,JOHN TAN,25.00,,ICT",
    "11/02/2025,JOHN TAN,,5.00,ICT",
    "12/02/2025,MYSTERY,7.50,,",
]
TRANSFERS = ["Cash Withdrawals", "PayNow & FAST", "Transfers"]


@pytest.fixture(autouse=True)
def no_remembered_data():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def db(tmp_path) -> str:
    return build_database(tmp_path / "finance.db", *ROWS)


@pytest.fixture
def df(db) -> pd.DataFrame:
    return data.load_all_transactions(db)


def state(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(
        selected_months=list(months), selected_categories=list(categories),
        show_transfers=transfers, show_income=income,
    )


def totals(frame: pd.DataFrame, label, value: str) -> dict:
    labels = zip(*(frame[name] for name in label)) if isinstance(label, list) else frame[label]
    return {k: round(v, 2) for k, v in zip(labels, frame[value], strict=True)}


# ── Loading ──────────────────────────────────────────────────────────────────

def test_every_transaction_is_loaded_newest_first(df):
    assert len(df) == len(ROWS)
    assert df["transaction_date"].is_monotonic_decreasing
    assert df["transaction_id"].is_unique
    assert round(df["amount"].sum(), 2) == 2677.50


def test_a_loaded_transaction_has_the_details_the_dashboard_shows(df):
    row = df[df["description"] == "FAIRPRICE XTRA BISHAN"].iloc[-1]
    assert row["transaction_date"] == pd.Timestamp("2025-01-31")
    assert (row["month"], row["day"]) == ("2025-01", 31)
    assert (row["amount"], bool(row["is_expense"])) == (-40.0, True)
    assert (row["merchant"], row["category"]) == ("FAIRPRICE", "Food & Drink")
    assert row["transaction_code"] == "POS"
    assert "Point-of-Sale" in row["code_description"]


def test_transactions_without_a_code_are_loaded_too(df):
    grab = df[df["merchant"] == "GRAB"]
    assert len(grab) == 2
    assert grab["transaction_code"].isna().all()


def test_month_ends_stay_in_their_own_month(df):
    assert df["month"].value_counts().to_dict() == {"2025-01": 6, "2025-02": 5}


def test_one_person_can_send_and_receive(df):
    john = df[df["merchant"] == "JOHN TAN"].set_index("amount")["category"].to_dict()
    assert john == {-25.0: "PayNow & FAST", 5.0: "Income"}


def test_the_sign_decides_whichever_direction_came_first(tmp_path):
    db = build_database(tmp_path / "finance.db", "01/02/2025,MARY,,5.00,ICT", "02/02/2025,MARY,25.00,,ICT")
    mary = data.load_all_transactions(db).set_index("amount")["category"].to_dict()
    assert mary == {-25.0: "PayNow & FAST", 5.0: "Income"}


def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_category_names(missing) == []
    assert data.load_budgets(missing).empty
    assert not (tmp_path / "missing.db").exists()


def test_category_names_are_complete_and_sorted(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert {"Food & Drink", "Transport", "Insurance", "Uncategorised"} <= set(names)
    assert len(names) == query(db, "SELECT COUNT(*) FROM Categories")[0][0]


# ── Filters ──────────────────────────────────────────────────────────────────

def test_month_filter(df):
    january = data.get_month_scoped(df, state(months=["2025-01"]))
    assert set(january["month"]) == {"2025-01"}
    assert len(january) == 6
    assert len(data.get_month_scoped(df, state(months=["2025-01", "2025-02"]))) == 11


def test_month_totals_ignore_the_category_filter(df):
    assert len(data.get_month_scoped(df, state(months=["2025-01"], categories=["Transport"]))) == 6


def test_no_months_chosen_means_all_months(df):
    assert len(data.get_month_scoped(df, state())) == 11
    assert len(data.get_expense_view(df, state(transfers=True))) == 9
    assert len(data.get_full_view(df, state(income=True))) == 11


def test_spending_view_hides_transfers_and_income(df):
    view = data.get_expense_view(df, state())
    assert set(view["category"]) == {"Food & Drink", "Transport", "Uncategorised"}
    assert round(view["amount"].sum(), 2) == -152.50


def test_spending_view_shows_transfers_when_switched_on(df):
    view = data.get_expense_view(df, state(transfers=True))
    assert set(view["category"]) == {"Food & Drink", "Transport", "Uncategorised", *TRANSFERS}
    assert round(view["amount"].sum(), 2) == -327.50


def test_spending_view_filters_by_month_and_category_together(df):
    view = data.get_expense_view(df, state(months=["2025-02"], categories=["Food & Drink"]))
    assert view["amount"].tolist() == [-60.0]


def test_internal_transfers_are_not_spending(db):
    data.update_merchant_category(db, "GRAB", "Internal Transfers")
    df = data.load_all_transactions(db)
    assert "GRAB" not in set(data.get_expense_view(df, state())["merchant"])
    assert "GRAB" in set(data.get_expense_view(df, state(transfers=True))["merchant"])


def test_full_view_hides_income_unless_switched_on(df):
    assert (data.get_full_view(df, state())["amount"] < 0).all()
    shown = data.get_full_view(df, state(income=True))
    assert round(shown[shown["amount"] > 0]["amount"].sum(), 2) == 3005.00


def test_full_view_filters_by_month_and_category_together(df):
    view = data.get_full_view(df, state(months=["2025-01"], categories=["Income"], income=True))
    assert view["merchant"].tolist() == ["ACME PAYROLL"]


def test_filters_leave_the_loaded_data_alone(df):
    before = df.copy()
    for view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        result = view(df, state(transfers=True, income=True))
        result.loc[:, "amount"] = 0
    pd.testing.assert_frame_equal(df, before)


# ── Adding up ────────────────────────────────────────────────────────────────

@pytest.fixture
def spending(df) -> pd.DataFrame:
    return data.get_expense_view(df, state())


def test_spend_by_category(spending):
    result = data.agg_by_category(spending)
    assert result["category"].tolist() == ["Food & Drink", "Transport", "Uncategorised"]
    assert result["spent"].tolist() == [120.0, 25.0, 7.5]


def test_spend_by_month(spending):
    assert totals(data.agg_monthly_trend(spending), ["month", "category"], "spent") == {
        ("2025-01", "Food & Drink"): 60.0, ("2025-01", "Transport"): 10.0,
        ("2025-02", "Food & Drink"): 60.0, ("2025-02", "Transport"): 15.0,
        ("2025-02", "Uncategorised"): 7.5,
    }


def test_spend_by_day_of_the_month(spending):
    assert totals(data.agg_daily_spend(spending), ["day", "category"], "spent") == {
        (1, "Food & Drink"): 60.0, (12, "Uncategorised"): 7.5,
        (15, "Transport"): 25.0, (31, "Food & Drink"): 60.0,
    }


def test_top_merchants_with_the_number_of_visits(spending):
    result = data.agg_top_merchants(spending)
    assert result[["merchant", "total", "txns"]].values.tolist() == [
        ["FAIRPRICE", 120.0, 3], ["GRAB", 25.0, 2], ["MYSTERY", 7.5, 1],
    ]


def test_top_merchants_keeps_the_biggest():
    frame = pd.DataFrame({
        "merchant": [f"SHOP {i:02d}" for i in range(20)],
        "category": "Shopping",
        "amount": [-(i + 1.0) for i in range(20)],
    })
    assert data.agg_top_merchants(frame)["total"].tolist() == [float(n) for n in range(20, 8, -1)]
    assert data.agg_top_merchants(frame, n=2)["merchant"].tolist() == ["SHOP 19", "SHOP 18"]


def test_category_share_adds_up_to_a_hundred(spending):
    result = data.agg_category_share(spending)
    assert totals(result, "category", "share_pct") == {
        "Food & Drink": 78.7, "Transport": 16.4, "Uncategorised": 4.9,
    }


def test_running_total_goes_up_day_by_day(spending):
    result = data.agg_cumulative_spend(spending)
    assert [d.strftime("%Y-%m-%d") for d in result["transaction_date"]] == [
        "2025-01-15", "2025-01-31", "2025-02-01", "2025-02-12", "2025-02-15",
    ]
    assert result["cumulative_spend"].tolist() == [10.0, 70.0, 130.0, 137.5, 152.5]


def test_adding_up_nothing_gives_nothing(df):
    nothing = df[df["amount"] > 10**9]
    for add_up in (
        data.agg_by_category, data.agg_monthly_trend, data.agg_daily_spend,
        data.agg_top_merchants, data.agg_category_share, data.agg_cumulative_spend,
    ):
        assert add_up(nothing).empty


# ── Budgets ──────────────────────────────────────────────────────────────────

def limits(**amounts) -> pd.DataFrame:
    return pd.DataFrame({"category": list(amounts), "monthly_limit": list(amounts.values())})


def test_a_new_database_has_no_budgets(db):
    assert data.load_budgets(db).empty


def test_saved_budgets_come_back(db):
    data.save_budgets(db, limits(Transport=100.0, Utilities=0.0, Shopping=80.55))
    assert totals(data.load_budgets(db), "category", "monthly_limit") == {
        "Transport": 100.0, "Utilities": 0.0, "Shopping": 80.55,
    }


def test_saving_budgets_again_replaces_the_old_ones(db):
    data.save_budgets(db, limits(Transport=100.0, Shopping=80.0))
    data.save_budgets(db, limits(Transport=120.0))
    assert totals(data.load_budgets(db), "category", "monthly_limit") == {"Transport": 120.0}


def test_saving_budgets_leaves_transactions_alone(db):
    before = query(db, "SELECT * FROM Transactions ORDER BY transaction_id")
    data.save_budgets(db, limits(Transport=100.0))
    assert query(db, "SELECT * FROM Transactions ORDER BY transaction_id") == before


def test_every_spending_category_gets_a_budget_row():
    result = data.add_missing_budget_rows(limits(Transport=100.0, Donations=5.0), ["Shopping", "Transport"])
    assert result.values.tolist() == [["Transport", 100.0], ["Donations", 5.0], ["Shopping", 0.0]]


def test_the_first_budget_table_is_all_zeros(db):
    result = data.add_missing_budget_rows(data.load_budgets(db), ["Shopping", "Transport"])
    assert result.values.tolist() == [["Shopping", 0.0], ["Transport", 0.0]]
    assert result["monthly_limit"].dtype == "float64"


def test_spending_is_compared_with_the_limit(spending):
    result = data.get_budget_variance(
        spending, limits(**{"Food & Drink": 100.0, "Transport": 50.0, "Utilities": 30.0, "Shopping": 0.0})
    ).set_index("category")
    # Shopping has neither a limit nor any spending, so there is nothing to compare.
    assert set(result.index) == {"Food & Drink", "Transport", "Utilities", "Uncategorised"}
    assert result.loc["Food & Drink", ["monthly_limit", "spent", "remaining", "utilisation_pct"]].tolist() == [
        100.0, 120.0, -20.0, pytest.approx(120.0)]
    assert result.loc["Transport", ["spent", "remaining", "utilisation_pct"]].tolist() == [
        25.0, 25.0, pytest.approx(50.0)]
    assert result.loc["Utilities", ["spent", "remaining", "utilisation_pct"]].tolist() == [0.0, 30.0, 0.0]
    assert result.loc["Uncategorised", ["monthly_limit", "spent"]].tolist() == [0.0, 7.5]


def test_the_limit_is_multiplied_by_the_months_shown(spending):
    budgets = limits(**{"Food & Drink": 100.0})
    result = data.get_budget_variance(spending, budgets, months=3).set_index("category")
    assert result.loc["Food & Drink", ["monthly_limit", "remaining"]].tolist() == [300.0, 180.0]
    assert result.loc["Food & Drink", "utilisation_pct"] == pytest.approx(40.0)
    assert budgets["monthly_limit"].tolist() == [100.0]


def test_the_tightest_budget_comes_first(spending):
    result = data.get_budget_variance(
        spending, limits(**{"Food & Drink": 1000.0, "Transport": 10.0, "Uncategorised": 7.5}))
    assert result["category"].tolist() == ["Transport", "Uncategorised", "Food & Drink"]


# ── Changing a merchant's category ───────────────────────────────────────────

def test_a_new_category_applies_to_all_of_the_merchants_transactions(db):
    others = data.load_all_transactions(db).query("merchant != 'GRAB'").set_index("transaction_id")["category"]
    data.update_merchant_category(db, "GRAB", "Entertainment")
    after = data.load_all_transactions(db)
    assert after[after["merchant"] == "GRAB"]["category"].tolist() == ["Entertainment"] * 2
    pd.testing.assert_series_equal(after.query("merchant != 'GRAB'").set_index("transaction_id")["category"], others)


def test_a_new_category_is_kept_for_later_imports(db):
    data.update_merchant_category(db, "GRAB", "Entertainment")
    assert import_rows(db, "01/03/2025,GRAB* GPC-000000000009,8.00,,") == (1, 0)
    st.cache_data.clear()
    after = data.load_all_transactions(db)
    assert after[after["merchant"] == "GRAB"]["category"].tolist() == ["Entertainment"] * 3


def test_a_category_can_be_chosen_for_a_paynow_contact(db):
    data.update_merchant_category(db, "JOHN TAN", "Food & Drink")
    after = data.load_all_transactions(db)
    assert set(after[after["merchant"] == "JOHN TAN"]["category"]) == {"Food & Drink"}


@pytest.mark.parametrize("name, category", [
    ("GRAB", "No Such Category"),
    ("NO SUCH MERCHANT", "Education"),
    ("GRAB' OR '1'='1", "Education"),
    ("%", "Education"),
])
def test_an_unknown_merchant_or_category_changes_nothing(db, name, category):
    before = query(db, "SELECT * FROM Merchants ORDER BY merchant_id")
    data.update_merchant_category(db, name, category)
    assert query(db, "SELECT * FROM Merchants ORDER BY merchant_id") == before


def test_a_merchant_with_an_apostrophe_can_be_changed(tmp_path):
    db = build_database(tmp_path / "finance.db", "05/01/2025,JOE'S PLACE,1,,")
    data.update_merchant_category(db, "JOE'S PLACE", "Education")
    assert merchant_category(db, "JOE'S PLACE") == "Education"


# ── Saved changes show at once ───────────────────────────────────────────────

def test_saved_changes_are_not_hidden_by_remembered_data(db):
    data.load_all_transactions(db)
    data.update_merchant_category(db, "GRAB", "Education")
    assert "Education" in set(data.load_all_transactions(db)["category"])

    import_rows(db, "01/03/2025,NEW SHOP,8.00,,POS")
    data.save_budgets(db, limits(Transport=1.0))
    assert "NEW SHOP" in set(data.load_all_transactions(db)["merchant"])
