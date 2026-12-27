"""What dashboard/data.py hands to the page: filters, totals, budgets and category changes."""

import sqlite3

import pandas as pd
import pytest
import streamlit as st
from support import BOOK, import_statement, merchant_categories, new_database, statement, stored

from dashboard import data
from dashboard.data import FilterState


@pytest.fixture(autouse=True)
def fresh_cache():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture
def db(tmp_path):
    return new_database(tmp_path / "finance.db", statement(*BOOK))


@pytest.fixture
def everything(db):
    return data.load_all_transactions(db)


def state(months=(), categories=(), transfers=False, income=False):
    return FilterState(list(months), list(categories), transfers, income)


def shown(df) -> list[tuple]:
    return sorted(zip(df["merchant"], df["amount"]))


def as_dict(df, keys, value) -> dict:
    return df.set_index(keys)[value].to_dict()


SPENDING = [("FAIRPRICE", -60.0), ("FAIRPRICE", -40.0), ("GRAB", -10.0), ("SPOTIFY", -9.9), ("ZORGBLATT", -7.1)]
MOVED = [("ATM WITHDRAWAL", -100.0), ("PAYNOW TO JOHN", -25.0), ("TOP-UP TO PAYLAH!", -30.0)]
RECEIVED = [("PAYNOW FROM MARY", 15.0), ("SALARY CREDIT", 3000.0)]


# Loading

def test_all_transactions_are_loaded_newest_first(everything):
    assert shown(everything) == sorted(SPENDING + MOVED + RECEIVED)
    dates = everything["transaction_date"].tolist()
    assert dates == sorted(dates, reverse=True)
    newest = everything.iloc[0]
    assert (newest["merchant"], newest["category"], newest["month"], newest["day"]) == (
        "ZORGBLATT", "Uncategorised", "2025-03", 5,
    )


def test_each_transaction_has_its_code_and_what_the_code_means(everything):
    salary = everything[everything["merchant"] == "SALARY CREDIT"].iloc[0]
    assert salary["transaction_code"] == "IBG"
    assert "GIRO" in salary["code_description"]
    assert everything[everything["merchant"] == "ZORGBLATT"]["transaction_code"].isna().all()


def test_a_missing_database_gives_empty_tables(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert data.load_all_transactions(missing).empty
    assert data.load_budgets(missing).empty
    assert data.load_category_names(missing) == []
    assert not (tmp_path / "missing.db").exists()


@pytest.mark.parametrize("first, second", [("", "20.00"), ("20.00", "")], ids=["received first", "paid first"])
def test_one_person_paying_both_ways_is_income_and_paynow(tmp_path, first, second):
    db = new_database(tmp_path / "finance.db", statement(
        ("05/01/2025", "PAYNOW JOHN", second, first, "ICT"), ("06/01/2025", "PAYNOW JOHN", first, second, "ICT"),
    ))
    df = data.load_all_transactions(db)
    assert as_dict(df, "amount", "category") == {20.0: "Income", -20.0: "PayNow & FAST"}


def test_a_category_chosen_for_a_two_way_merchant_is_respected(db):
    data.update_merchant_category(db, "PAYNOW TO JOHN", "Education")
    df = data.load_all_transactions(db)
    assert as_dict(df, "merchant", "category")["PAYNOW TO JOHN"] == "Education"


def test_the_category_names_are_sorted_and_complete(db):
    names = data.load_category_names(db)
    assert names == sorted(names)
    assert {"Food & Drink", "Transport", "Income", "Uncategorised", "Donations"} <= set(names)


# Filters

def test_spending_hides_transfers_and_income(everything):
    assert shown(data.get_expense_view(everything, state())) == sorted(SPENDING)


def test_spending_can_include_transfers_but_never_income(everything):
    assert shown(data.get_expense_view(everything, state(transfers=True))) == sorted(SPENDING + MOVED)
    assert shown(data.get_expense_view(everything, state(income=True))) == sorted(SPENDING)


def test_spending_is_filtered_by_month_and_category(everything):
    january = data.get_expense_view(everything, state(months=["2025-01"]))
    assert shown(january) == [("FAIRPRICE", -40.0), ("GRAB", -10.0)]
    two = data.get_expense_view(everything, state(months=["2025-02", "2025-03"], categories=["Food & Drink", "Uncategorised"]))
    assert shown(two) == [("FAIRPRICE", -60.0), ("ZORGBLATT", -7.1)]


def test_the_log_hides_income_unless_it_is_switched_on(everything):
    assert shown(data.get_full_view(everything, state())) == sorted(SPENDING + MOVED)
    assert shown(data.get_full_view(everything, state(income=True))) == sorted(SPENDING + MOVED + RECEIVED)


def test_the_log_is_filtered_by_month_and_category(everything):
    february = data.get_full_view(everything, state(months=["2025-02"], income=True))
    assert shown(february) == [("FAIRPRICE", -60.0), ("PAYNOW FROM MARY", 15.0), ("SPOTIFY", -9.9)]
    food = data.get_full_view(everything, state(categories=["Food & Drink"], income=True))
    assert shown(food) == [("FAIRPRICE", -60.0), ("FAIRPRICE", -40.0)]


def test_the_month_scope_keeps_every_kind_of_transaction(everything):
    january = data.get_month_scoped(everything, state(months=["2025-01"], categories=["Transport"]))
    assert january["amount"].sum() == pytest.approx(3000 - 40 - 10 - 25 - 100 - 30)
    assert len(data.get_month_scoped(everything, state())) == len(BOOK)


# Totals

@pytest.fixture
def spending(everything):
    return data.get_expense_view(everything, state())


def test_spending_by_category_is_positive_and_largest_first(spending):
    result = data.agg_by_category(spending)
    assert list(zip(result["category"], result["spent"].round(2))) == [
        ("Food & Drink", 100.0), ("Transport", 10.0), ("Subscriptions", 9.9), ("Uncategorised", 7.1),
    ]


def test_the_shares_are_percentages_of_all_spending(spending):
    shares = as_dict(data.agg_category_share(spending), "category", "share_pct")
    assert shares == pytest.approx({"Food & Drink": 78.7, "Transport": 7.9, "Subscriptions": 7.8, "Uncategorised": 5.6})


def test_spending_by_month_and_by_day(spending):
    assert as_dict(data.agg_monthly_trend(spending), ["month", "category"], "spent") == pytest.approx({
        ("2025-01", "Food & Drink"): 40.0, ("2025-01", "Transport"): 10.0, ("2025-02", "Food & Drink"): 60.0,
        ("2025-02", "Subscriptions"): 9.9, ("2025-03", "Uncategorised"): 7.1,
    })
    assert as_dict(data.agg_daily_spend(spending), ["day", "category"], "spent") == pytest.approx({
        (5, "Food & Drink"): 100.0, (5, "Transport"): 10.0, (5, "Uncategorised"): 7.1, (10, "Subscriptions"): 9.9,
    })


def test_the_top_merchants(spending):
    result = data.agg_top_merchants(spending)
    assert list(zip(result["merchant"], result["total"].round(2), result["txns"])) == [
        ("FAIRPRICE", 100.0, 2), ("GRAB", 10.0, 1), ("SPOTIFY", 9.9, 1), ("ZORGBLATT", 7.1, 1),
    ]
    assert data.agg_top_merchants(spending, n=2)["merchant"].tolist() == ["FAIRPRICE", "GRAB"]


def test_equal_purchases_are_each_counted(tmp_path):
    ride = ("05/01/2025", "BUS RIDE", "1.20", "", "POS")
    df = data.load_all_transactions(new_database(tmp_path / "rides.db", statement(ride, ride, ride)))
    result = data.agg_top_merchants(df)
    assert list(zip(result["merchant"], result["total"].round(2), result["txns"])) == [("BUS RIDE", 3.6, 3)]


def test_the_running_total_adds_up_in_date_order(spending):
    result = data.agg_cumulative_spend(spending)
    assert [str(d)[:10] for d in result["transaction_date"]] == ["2025-01-05", "2025-02-05", "2025-02-10", "2025-03-05"]
    assert result["cumulative_spend"].tolist() == pytest.approx([50.0, 110.0, 119.9, 127.0])


def test_no_spending_gives_empty_totals_and_no_errors(everything):
    nothing = data.get_expense_view(everything, state(months=["2025-01"], categories=["Income"]))
    assert nothing.empty
    for total in (
        data.agg_by_category, data.agg_category_share, data.agg_monthly_trend,
        data.agg_daily_spend, data.agg_top_merchants, data.agg_cumulative_spend,
    ):
        assert total(nothing).empty


# Budgets

def budgets(db) -> dict:
    return as_dict(data.load_budgets(db), "category", "monthly_limit")


def table(limits: dict) -> pd.DataFrame:
    return pd.DataFrame({"category": list(limits), "monthly_limit": [float(v) for v in limits.values()]})


def test_a_saved_budget_is_there_when_loaded_again(db):
    data.save_budgets(db, table({"Food & Drink": 300, "Transport": 80.5}))
    assert budgets(db) == {"Food & Drink": 300.0, "Transport": 80.5}
    data.save_budgets(db, table({"Food & Drink": 250, "Transport": 80.5}))
    assert budgets(db) == {"Food & Drink": 250.0, "Transport": 80.5}


def test_saving_budgets_touches_nothing_else(db):
    before = stored(db)
    data.save_budgets(db, table({"Food & Drink": 300}))
    assert stored(db) == before
    assert import_statement(db, statement(*BOOK)) == (0, len(BOOK))
    assert budgets(db) == {"Food & Drink": 300.0}


def test_categories_without_a_budget_are_listed_with_no_limit(db):
    data.save_budgets(db, table({"Transport": 80}))
    rows = data.add_missing_budget_rows(data.load_budgets(db), ["Food & Drink", "Transport", "Shopping"])
    assert as_dict(rows, "category", "monthly_limit") == {"Transport": 80.0, "Food & Drink": 0.0, "Shopping": 0.0}
    assert len(rows) == 3


def test_a_database_from_before_budgets_existed_still_opens(db):
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    assert data.load_budgets(db).empty
    rows = data.add_missing_budget_rows(data.load_budgets(db), ["Transport"])
    assert as_dict(rows, "category", "monthly_limit") == {"Transport": 0.0}
    data.save_budgets(db, rows)
    assert budgets(db) == {"Transport": 0.0}


def test_spending_is_compared_with_the_budget(spending):
    limits = table({"Food & Drink": 80, "Transport": 40, "Shopping": 20, "Education": 0})
    result = data.get_budget_variance(spending, limits).set_index("category")
    assert result["spent"].to_dict() == pytest.approx(
        {"Food & Drink": 100.0, "Transport": 10.0, "Subscriptions": 9.9, "Uncategorised": 7.1, "Shopping": 0.0}
    )
    assert result["monthly_limit"].to_dict() == pytest.approx(
        {"Food & Drink": 80.0, "Transport": 40.0, "Subscriptions": 0.0, "Uncategorised": 0.0, "Shopping": 20.0}
    )
    assert result["remaining"].to_dict() == pytest.approx(
        {"Food & Drink": -20.0, "Transport": 30.0, "Subscriptions": -9.9, "Uncategorised": -7.1, "Shopping": 20.0}
    )
    assert result.loc["Food & Drink", "utilisation_pct"] == pytest.approx(125.0)
    assert result.loc["Transport", "utilisation_pct"] == pytest.approx(25.0)


def test_the_budget_grows_with_the_number_of_months(spending):
    limits = table({"Food & Drink": 80, "Transport": 40})
    result = data.get_budget_variance(spending, limits, 3).set_index("category")
    assert result.loc["Food & Drink", "monthly_limit"] == pytest.approx(240.0)
    assert result.loc["Food & Drink", "remaining"] == pytest.approx(140.0)
    assert limits["monthly_limit"].tolist() == [80.0, 40.0]


# Changing a merchant's category

def test_a_new_category_applies_to_all_of_one_merchant_and_shows_at_once(db):
    assert as_dict(data.load_all_transactions(db), "merchant", "category")["GRAB"] == "Transport"
    before = merchant_categories(db)
    data.update_merchant_category(db, "FAIRPRICE", "Shopping")
    df = data.load_all_transactions(db)
    assert df[df["merchant"] == "FAIRPRICE"]["category"].tolist() == ["Shopping", "Shopping"]
    assert merchant_categories(db) == {**before, "FAIRPRICE": "Shopping"}


def test_a_merchant_with_a_similar_name_is_not_changed(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        ("05/01/2025", "GRAB", "1.00", "", "POS"), ("06/01/2025", "GRAB*FOOD", "2.00", "", "POS"),
    ))
    data.update_merchant_category(db, "GRAB", "Education")
    assert merchant_categories(db) == {"GRAB": "Education", "GRAB FOOD": "Food & Drink"}


def test_a_merchant_with_an_apostrophe_can_be_changed(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        ("05/01/2025", "O'BRIEN CAFÉ", "1.00", "", "POS"), ("06/01/2025", "X' OR '1'='1", "2.00", "", "POS"),
    ))
    data.update_merchant_category(db, "O'BRIEN CAFÉ", "Donations")
    assert merchant_categories(db) == {"O'BRIEN CAFÉ": "Donations", "X' OR '1'='1": "Shopping"}
    data.update_merchant_category(db, "X' OR '1'='1", "Education")
    assert merchant_categories(db) == {"O'BRIEN CAFÉ": "Donations", "X' OR '1'='1": "Education"}


def test_a_category_that_does_not_exist_changes_nothing(db):
    before = merchant_categories(db), data.load_category_names(db)
    data.update_merchant_category(db, "GRAB", "No such category")
    assert (merchant_categories(db), data.load_category_names(db)) == before
