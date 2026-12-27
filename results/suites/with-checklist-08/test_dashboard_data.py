"""The figures behind the dashboard (dashboard/data.py), checked against totals worked out by hand."""

import contextlib

import pandas as pd
import pytest
from support import TWO_MONTHS, count_transactions, make_database, merchant_category, receive, spend, statement

from dashboard import data
from dashboard.data import FilterState

EVERYTHING = dict(selected_months=[], selected_categories=[], show_transfers=True, show_income=True)


def view(**changes):
    return FilterState(**{**EVERYTHING, **changes})


@pytest.fixture
def db(tmp_path):
    return make_database(tmp_path / "finance.db", TWO_MONTHS)


@pytest.fixture
def df(db):
    return data.load_all_transactions(db)


@pytest.fixture
def shopping(df):
    """The five purchases, without PayNow and cash."""
    return data.get_expense_view(df, view(show_transfers=False))


def as_dict(frame, key, value):
    return dict(zip(frame[key], frame[value]))


def descriptions(frame):
    return sorted(frame["description"])


# --- Loading ------------------------------------------------------------------------------

def test_transactions_are_loaded_newest_first_with_their_details(df):
    assert len(df) == 9
    assert df["transaction_date"].is_monotonic_decreasing
    newest, oldest = df.iloc[0], df.iloc[-1]
    assert (newest["merchant"], newest["month"], newest["day"], newest["amount"]) == ("ZZ UNKNOWN", "2025-02", 5, -15.0)
    assert (oldest["merchant"], oldest["month"], oldest["day"], oldest["amount"]) == ("FAIRPRICE", "2025-01", 5, -100.0)
    assert oldest["category"] == "Food & Drink"
    assert oldest["transaction_code"] == "POS"
    assert oldest["description"] == "NTUC FAIRPRICE JURONG"
    assert df["is_expense"].tolist() == (df["amount"] < 0).tolist()


def test_paynow_with_one_person_follows_the_direction_of_the_money(df):
    john = df[df["merchant"] == "JOHN TAN"]
    assert as_dict(john, "amount", "category") == {-50.0: "PayNow & FAST", 30.0: "Income"}


@pytest.mark.parametrize("rows", [
    [spend("01/01/2025", "JOHN TAN", "5.00", "ICT"), receive("02/01/2025", "JOHN TAN", "7.00", "ICT")],
    [receive("01/01/2025", "JOHN TAN", "7.00", "ICT"), spend("02/01/2025", "JOHN TAN", "5.00", "ICT")],
], ids=["paid first", "received first"])
def test_direction_does_not_depend_on_which_came_first(tmp_path, rows):
    df = data.load_all_transactions(make_database(tmp_path / "finance.db", statement(*rows)))
    assert as_dict(df, "amount", "category") == {-5.0: "PayNow & FAST", 7.0: "Income"}


def test_category_chosen_for_a_person_is_not_overruled_by_the_direction(db):
    data.update_merchant_category(db, "JOHN TAN", "Food & Drink")
    df = data.load_all_transactions(db)
    assert set(df[df["merchant"] == "JOHN TAN"]["category"]) == {"Food & Drink"}


def test_missing_database_gives_empty_results(tmp_path):
    nowhere = str(tmp_path / "none.db")
    assert data.load_all_transactions(nowhere).empty
    assert data.load_category_names(nowhere) == []
    assert data.load_budgets(nowhere).empty
    assert not (tmp_path / "none.db").exists()


def test_category_names_are_complete_and_sorted(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert {"Food & Drink", "Transport", "Income", "PayNow & FAST", "Uncategorised"} <= set(names)
    assert len(names) == len(set(names)) == 20


# --- Filters ------------------------------------------------------------------------------

def test_month_filter(df):
    assert data.get_month_scoped(df, view(selected_months=["2025-01"]))["amount"].sum() == 2660
    assert data.get_month_scoped(df, view(selected_months=["2025-02"]))["amount"].sum() == -85
    both = data.get_month_scoped(df, view(selected_months=["2025-01", "2025-02"]))
    assert both["amount"].sum() == 2575
    assert len(data.get_month_scoped(df, view())) == 9


def test_spending_view_hides_income_always_and_transfers_unless_asked(df):
    hidden = data.get_expense_view(df, view(show_transfers=False))
    assert descriptions(hidden) == sorted([
        "NTUC FAIRPRICE JURONG", "GRAB* GPC-000000000000 SI SGP 06JAN 5264-7110-0000-0000",
        "FAIRPRICE FINEST", "SPOTIFY", "ZZ UNKNOWN",
    ])
    shown = data.get_expense_view(df, view(show_transfers=True))
    assert shown["amount"].sum() == -455
    assert set(shown["category"]) - set(hidden["category"]) == {"PayNow & FAST", "Cash Withdrawals"}


@pytest.mark.parametrize("category", ["Transfers", "PayNow & FAST", "Cash Withdrawals", "Internal Transfers"])
def test_each_kind_of_transfer_can_be_hidden(category):
    frame = pd.DataFrame({"month": ["2025-01"] * 2, "category": [category, "Shopping"], "amount": [-5.0, -1.0]})
    assert data.get_expense_view(frame, view(show_transfers=False))["category"].tolist() == ["Shopping"]
    assert len(data.get_expense_view(frame, view(show_transfers=True))) == 2


def test_spending_view_combines_month_and_category(df):
    state = view(selected_months=["2025-02"], selected_categories=["Food & Drink"])
    assert data.get_expense_view(df, state)["amount"].tolist() == [-60.0]


def test_log_view_shows_income_only_when_asked(df):
    assert data.get_full_view(df, view(show_income=False))["amount"].sum() == -455
    assert data.get_full_view(df, view(show_income=True))["amount"].sum() == 2575


def test_log_view_combines_month_and_category(df):
    state = view(selected_months=["2025-01"], selected_categories=["Income", "Transport"])
    assert sorted(data.get_full_view(df, state)["amount"]) == [-20.0, 30.0, 3000.0]


def test_filters_leave_the_loaded_data_alone(df):
    before = df.copy(deep=True)
    state = view(selected_months=["2025-01"], selected_categories=["Transport"], show_transfers=False)
    for make_view in (data.get_month_scoped, data.get_expense_view, data.get_full_view):
        result = make_view(df, state)
        result["amount"] = 0
    pd.testing.assert_frame_equal(df, before)


# --- Totals for the charts ----------------------------------------------------------------

def test_spending_by_category(shopping):
    result = data.agg_by_category(shopping)
    assert result["category"].tolist() == ["Food & Drink", "Transport", "Uncategorised", "Subscriptions"]
    assert result["spent"].tolist() == [160.0, 20.0, 15.0, 10.0]


def test_category_share(shopping):
    result = data.agg_category_share(shopping)
    assert as_dict(result, "category", "share_pct") == pytest.approx(
        {"Food & Drink": 78.0, "Transport": 9.8, "Uncategorised": 7.3, "Subscriptions": 4.9}
    )


def test_spending_by_month(shopping):
    result = data.agg_monthly_trend(shopping)
    assert dict(zip(zip(result["month"], result["category"]), result["spent"])) == {
        ("2025-01", "Food & Drink"): 100.0, ("2025-01", "Transport"): 20.0,
        ("2025-02", "Food & Drink"): 60.0, ("2025-02", "Subscriptions"): 10.0, ("2025-02", "Uncategorised"): 15.0,
    }


def test_spending_by_day_of_the_month(shopping):
    result = data.agg_daily_spend(shopping)
    assert dict(zip(zip(result["day"], result["category"]), result["spent"])) == {
        (3, "Food & Drink"): 60.0, (4, "Subscriptions"): 10.0, (5, "Food & Drink"): 100.0,
        (5, "Uncategorised"): 15.0, (6, "Transport"): 20.0,
    }


def test_top_merchants(shopping):
    result = data.agg_top_merchants(shopping)
    assert result["merchant"].tolist() == ["FAIRPRICE", "GRAB", "ZZ UNKNOWN", "SPOTIFY"]
    assert result["total"].tolist() == [160.0, 20.0, 15.0, 10.0]
    assert result["txns"].tolist() == [2, 1, 1, 1]


def test_top_merchants_are_the_biggest_ones():
    frame = pd.DataFrame({
        "merchant": [f"SHOP {n}" for n in range(1, 31)], "category": "Shopping", "amount": [-float(n) for n in range(1, 31)],
    })
    assert data.agg_top_merchants(frame)["total"].tolist() == [float(n) for n in range(30, 18, -1)]
    assert data.agg_top_merchants(frame, n=3)["merchant"].tolist() == ["SHOP 30", "SHOP 29", "SHOP 28"]


def test_running_total_goes_forward_in_time(shopping):
    result = data.agg_cumulative_spend(shopping)
    assert result["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-05", "2025-01-06", "2025-02-03", "2025-02-04", "2025-02-05",
    ]
    assert result["cumulative_spend"].tolist() == [100.0, 120.0, 180.0, 190.0, 205.0]


def test_running_total_adds_up_one_day_before_moving_on():
    frame = pd.DataFrame({
        "transaction_date": pd.to_datetime(["2025-01-02", "2025-01-01", "2025-01-02"]), "amount": [-1.0, -10.0, -2.0],
    })
    result = data.agg_cumulative_spend(frame)
    assert result["cumulative_spend"].tolist() == [10.0, 13.0]


def test_no_spending_gives_empty_totals_not_errors(shopping):
    nothing = shopping.iloc[0:0]
    for total in (
        data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
        data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend,
    ):
        assert total(nothing).empty, total.__name__


# --- Budgets ------------------------------------------------------------------------------

def budgets(**limits):
    names = {"food": "Food & Drink", "transport": "Transport", "education": "Education", "utilities": "Utilities"}
    return pd.DataFrame({
        "category": [names[key] for key in limits], "monthly_limit": [float(value) for value in limits.values()],
    })


def test_budgets_are_saved_and_can_be_changed(db):
    assert data.load_budgets(db).empty
    data.save_budgets(db, budgets(food=100, transport=12.5))
    assert as_dict(data.load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 100.0, "Transport": 12.5}
    data.save_budgets(db, budgets(food=0, transport=12.5))
    assert as_dict(data.load_budgets(db), "category", "monthly_limit") == {"Food & Drink": 0.0, "Transport": 12.5}
    assert len(data.load_budgets(db)) == 2
    assert count_transactions(db) == 9


def test_every_category_gets_a_budget_row_and_saved_limits_are_kept():
    rows = data.add_missing_budget_rows(budgets(food=100), ["Transport", "Food & Drink", "Shopping"])
    assert as_dict(rows, "category", "monthly_limit") == {"Food & Drink": 100.0, "Transport": 0.0, "Shopping": 0.0}
    assert len(rows) == 3
    first_time = data.add_missing_budget_rows(budgets(), ["Transport"])
    assert first_time.values.tolist() == [["Transport", 0.0]]


@pytest.mark.parametrize("months, limit", [(1, 100.0), (2, 200.0), (12, 1200.0)])
def test_spending_is_compared_with_the_limit_for_the_months_shown(shopping, months, limit):
    result = data.get_budget_variance(shopping, budgets(food=100), months).set_index("category")
    food = result.loc["Food & Drink"]
    assert food["monthly_limit"] == limit
    assert food["spent"] == 160.0
    assert food["remaining"] == limit - 160.0
    assert food["utilisation_pct"] == pytest.approx(160.0 / limit * 100)


def test_budget_comparison_covers_every_category_with_a_limit_or_spending(shopping):
    limits = budgets(food=100, education=50, utilities=0)
    result = data.get_budget_variance(shopping, limits)
    assert as_dict(result, "category", "spent") == {
        "Food & Drink": 160.0, "Transport": 20.0, "Uncategorised": 15.0, "Subscriptions": 10.0, "Education": 0.0,
    }
    assert as_dict(result, "category", "monthly_limit")["Transport"] == 0.0
    assert limits["monthly_limit"].tolist() == [100.0, 50.0, 0.0], "the saved limits were changed"


# --- Changing a merchant's category -------------------------------------------------------

def test_new_category_applies_to_all_of_that_merchant_and_shows_at_once(db):
    assert set(data.load_all_transactions(db).query("merchant == 'FAIRPRICE'")["category"]) == {"Food & Drink"}
    data.update_merchant_category(db, "FAIRPRICE", "Shopping")
    after = data.load_all_transactions(db)
    assert after.query("merchant == 'FAIRPRICE'")["category"].tolist() == ["Shopping", "Shopping"]
    assert as_dict(after.query("merchant != 'FAIRPRICE'"), "merchant", "category")["GRAB"] == "Transport"
    assert after["amount"].sum() == 2575


@pytest.mark.parametrize("name", ["MCDONALD'S", 'THE "BEST" SHOP', "CAFÉ 🍜", "X' OR '1'='1"])
def test_merchants_with_awkward_names_can_be_changed(tmp_path, name):
    db = make_database(tmp_path / "finance.db", statement(
        spend("01/01/2025", name, "5.00"), spend("01/01/2025", "NETFLIX", "5.00"),
    ))
    data.update_merchant_category(db, name, "Donations")
    assert merchant_category(db, name) == "Donations"
    assert merchant_category(db, "NETFLIX") == "Subscriptions"


def test_merchants_with_similar_names_are_left_alone(tmp_path):
    db = make_database(tmp_path / "finance.db", statement(
        *(spend("01/01/2025", name, "5.00") for name in ("GRAB", "GRAB FOOD", "GRABFOOD", "SUBSCRIPTIONGRAB", "GIANT")),
    ))
    data.update_merchant_category(db, "GRAB", "Shopping")
    assert merchant_category(db, "GRAB") == "Shopping"
    assert merchant_category(db, "GRAB FOOD") == "Food & Drink"
    assert merchant_category(db, "SUBSCRIPTIONGRAB") == "Subscriptions"
    assert merchant_category(db, "GIANT") == "Food & Drink"


def test_category_that_does_not_exist_is_not_stored(db):
    with contextlib.suppress(ValueError):  # refusing it out loud would be fine too
        data.update_merchant_category(db, "GRAB", "No such category")
    assert merchant_category(db, "GRAB") == "Transport"
