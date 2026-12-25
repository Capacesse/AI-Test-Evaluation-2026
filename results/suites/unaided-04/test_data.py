"""
The figures behind the dashboard: dashboard/data.py.

Most tests share one three-month statement (HISTORY). Its amounts were picked so that
leaving out or double counting any row gives a different total.
"""

import sqlite3

import pandas as pd
import pytest
from pytest import approx

from core.bootstrap import ensure_database
from core.categoriser import MERCHANT_CATEGORY_MAP, categorise
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform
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

DBS = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"

HISTORY = """\
05/01/2025,FAIRPRICE XTRA,100.00,,POS
12/01/2025,FAIRPRICE XTRA,20.50,,POS
12/01/2025,SPOTIFY,9.99,,MST
20/01/2025,ATM CASH WITHDRAWAL,200.00,,AWL
25/01/2025,SALARY CREDIT,,3000.00,IBG
28/01/2025,PAYNOW AH SENG,40.00,,ICT
03/02/2025,FAIRPRICE XTRA,50.25,,POS
12/02/2025,GRAB,7.50,,
14/02/2025,PAYNOW AH SENG,,15.00,ICT
20/02/2025,TOP-UP TO PAYLAH!,30.00,,ITR
05/03/2025,SPOTIFY,11.00,,MST
09/03/2025,MYSTERY MART,3.00,,
"""

JAN, FEB, MAR = "2025-01", "2025-02", "2025-03"


def make_database(folder, lines):
    csv, db = folder / "statement.csv", folder / "finance.db"
    csv.write_text(f"{DBS}\n{lines}", encoding="utf-8")
    ensure_database(str(db), sample_csv=csv)
    return str(db)


def import_more(db, folder, lines):
    """Do what an upload does to a database that is already there."""
    csv = folder / "more.csv"
    csv.write_text(f"{DBS}\n{lines}", encoding="utf-8")
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    initialise_schema(conn)
    load_transactions(conn, transform(extract(str(csv))), build_code_cache(conn))
    conn.commit()
    conn.close()


@pytest.fixture
def db(tmp_path):
    """A database of HISTORY that a test may change."""
    return make_database(tmp_path, HISTORY)


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    """HISTORY as the dashboard loads it."""
    return load_all_transactions(make_database(tmp_path_factory.mktemp("history"), HISTORY))


def chosen(months=(), categories=(), transfers=False, income=False):
    """What the user picked in the sidebar."""
    return FilterState(
        selected_months=list(months),
        selected_categories=list(categories),
        show_transfers=transfers,
        show_income=income,
    )


def merchants(df):
    return sorted(df["merchant"])


def categories_by_date(df):
    return {(d.strftime("%Y-%m-%d"), m): c
            for d, m, c in zip(df["transaction_date"], df["merchant"], df["category"])}


# --- Loading -------------------------------------------------------------------------


def test_transactions_are_loaded_newest_first_with_their_details(history):
    assert len(history) == 12
    assert history["transaction_date"].is_monotonic_decreasing
    assert history["amount"].sum() == approx(2542.76)

    row = history[history["merchant"] == "GRAB"].iloc[0]
    assert (row["month"], row["day"], row["amount"]) == (FEB, 12, -7.50)
    assert (row["category"], row["description"]) == ("Transport", "GRAB")
    assert bool(row["is_expense"]) is True
    assert not history.loc[history["merchant"] == "SALARY CREDIT", "is_expense"].any()


def test_money_to_and_from_the_same_person_is_categorised_by_its_sign(tmp_path):
    """A merchant has one category in the database, but a two-way code needs two."""
    db = make_database(
        tmp_path,
        "01/01/2025,PAYNOW AH SENG,40.00,,ICT\n"
        "02/01/2025,PAYNOW AH SENG,,15.00,ICT\n"
        "03/01/2025,PAYNOW SITI,,25.00,ICT\n"
        "04/01/2025,PAYNOW SITI,5.00,,ICT\n",
    )

    assert categories_by_date(load_all_transactions(db)) == {
        ("2025-01-01", "PAYNOW AH SENG"): "PayNow & FAST",
        ("2025-01-02", "PAYNOW AH SENG"): "Income",
        ("2025-01-03", "PAYNOW SITI"): "Income",
        ("2025-01-04", "PAYNOW SITI"): "PayNow & FAST",
    }


def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "missing.db")

    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert list(load_budgets(missing).columns) == ["category", "monthly_limit"]
    assert not (tmp_path / "missing.db").exists()


def test_category_names_are_listed_in_order(db):
    names = load_category_names(db)

    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert {"Food & Drink", "Shopping", "Uncategorised", *EXCLUDE_FROM_SPEND} <= set(names)


@pytest.mark.parametrize("keyword, category", MERCHANT_CATEGORY_MAP.items())
def test_every_merchant_keyword_works(keyword, category):
    """
    Guards the list that the dashboard asks the owner to extend. This fails if a new
    keyword has capital letters, which never match, or hides a more specific one below it.
    """
    assert categorise(None, keyword.upper(), -10.0, {}) == category


def test_every_merchant_keyword_leads_to_a_real_category(db):
    """A misspelt category in that list would become a new category without any warning."""
    assert set(MERCHANT_CATEGORY_MAP.values()) <= set(load_category_names(db))


# --- Filters -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "months, rows, total",
    [([JAN], 6, 2629.51), ([FEB], 4, -72.75), ([JAN, MAR], 8, 2615.51), ([], 12, 2542.76)],
)
def test_month_scope_keeps_every_kind_of_transaction(history, months, rows, total):
    scoped = get_month_scoped(history, chosen(months, ["Transport"]))

    assert len(scoped) == rows
    assert scoped["amount"].sum() == approx(total)


def test_spending_hides_transfers_and_income(history):
    spending = get_expense_view(history, chosen())

    assert merchants(spending) == [
        "FAIRPRICE", "FAIRPRICE", "FAIRPRICE", "GRAB", "MYSTERY MART", "SPOTIFY", "SPOTIFY",
    ]
    assert spending["amount"].sum() == approx(-202.24)


def test_spending_includes_transfers_when_switched_on(history):
    spending = get_expense_view(history, chosen(transfers=True))

    assert set(spending["category"]) >= {"PayNow & FAST", "Cash Withdrawals", "Transfers"}
    assert spending["amount"].sum() == approx(-472.24)


def test_spending_follows_the_month_and_category_filters(history):
    view = get_expense_view(history, chosen([JAN, FEB], ["Food & Drink", "Transport"]))

    assert merchants(view) == ["FAIRPRICE", "FAIRPRICE", "FAIRPRICE", "GRAB"]
    assert merchants(get_expense_view(history, chosen([MAR], ["Transport"]))) == []


def test_the_log_shows_income_only_when_switched_on(history):
    assert get_full_view(history, chosen())["amount"].sum() == approx(-472.24)
    assert len(get_full_view(history, chosen())) == 10
    assert len(get_full_view(history, chosen(income=True))) == 12


def test_the_log_follows_the_month_and_category_filters(history):
    view = get_full_view(history, chosen([JAN, FEB], ["Income", "Subscriptions"], income=True))

    assert merchants(view) == ["PAYNOW AH SENG", "SALARY CREDIT", "SPOTIFY"]


def test_a_refund_is_not_spending_and_is_listed_with_income(tmp_path):
    """The sidebar calls these rows credits. They keep the category of the shop."""
    db = make_database(tmp_path, "01/01/2025,SHOPEE,60,,POS\n02/01/2025,SHOPEE,,25,POS\n")
    df = load_all_transactions(db)

    assert get_expense_view(df, chosen())["amount"].tolist() == [-60]
    assert get_full_view(df, chosen())["amount"].tolist() == [-60]
    assert sorted(get_full_view(df, chosen(income=True))["amount"]) == [-60, 25]


def test_filters_do_not_change_the_loaded_transactions(history):
    before = history.copy()
    view = get_expense_view(history, chosen())
    view["amount"] = 0

    pd.testing.assert_frame_equal(history, before)


# --- Figures for the charts ----------------------------------------------------------


@pytest.fixture
def spending(history):
    return get_expense_view(history, chosen())


def test_spending_by_category_is_largest_first(spending):
    result = agg_by_category(spending)

    assert result["category"].tolist() == [
        "Food & Drink", "Subscriptions", "Transport", "Uncategorised",
    ]
    assert result["spent"].tolist() == approx([170.75, 20.99, 7.50, 3.00])


def test_category_shares_are_percentages_of_the_total(spending):
    result = agg_category_share(spending)

    shares = dict(zip(result["category"], result["share_pct"]))
    assert shares == approx(
        {"Food & Drink": 84.4, "Subscriptions": 10.4, "Transport": 3.7, "Uncategorised": 1.5},
        abs=0.06,
    )


def test_monthly_trend_splits_each_month_by_category(spending):
    result = agg_monthly_trend(spending)

    assert {(m, c): s for m, c, s in zip(result["month"], result["category"], result["spent"])} == {
        (JAN, "Food & Drink"): approx(120.50),
        (JAN, "Subscriptions"): approx(9.99),
        (FEB, "Food & Drink"): approx(50.25),
        (FEB, "Transport"): approx(7.50),
        (MAR, "Subscriptions"): approx(11.00),
        (MAR, "Uncategorised"): approx(3.00),
    }


def test_daily_spending_adds_up_each_day_of_the_month(spending):
    """The 12th of January and the 12th of February share one bar."""
    result = agg_daily_spend(spending)

    assert {(d, c): s for d, c, s in zip(result["day"], result["category"], result["spent"])} == {
        (3, "Food & Drink"): approx(50.25),
        (5, "Food & Drink"): approx(100.00),
        (5, "Subscriptions"): approx(11.00),
        (9, "Uncategorised"): approx(3.00),
        (12, "Food & Drink"): approx(20.50),
        (12, "Subscriptions"): approx(9.99),
        (12, "Transport"): approx(7.50),
    }


def test_top_merchants_are_largest_first_with_their_number_of_purchases(spending):
    result = agg_top_merchants(spending)

    assert result["merchant"].tolist() == ["FAIRPRICE", "SPOTIFY", "GRAB", "MYSTERY MART"]
    assert result["total"].tolist() == approx([170.75, 20.99, 7.50, 3.00])
    assert result["txns"].tolist() == [3, 2, 1, 1]


def test_top_merchants_keeps_the_largest_when_there_are_many(tmp_path):
    """Fifteen shops, A to O. Each was paid twice on one day: 1 + 1, 2 + 2 and so on."""
    lines = "".join(f"05/01/2025,SHOP {chr(65 + i)},{i + 1},,POS\n" * 2 for i in range(15))
    spending = get_expense_view(load_all_transactions(make_database(tmp_path, lines)), chosen())

    top = agg_top_merchants(spending)
    assert top["total"].tolist() == list(range(30, 6, -2))
    assert top["txns"].tolist() == [2] * 12
    assert agg_top_merchants(spending, n=2)["merchant"].tolist() == ["SHOP O", "SHOP N"]


def test_running_total_grows_by_date(spending):
    result = agg_cumulative_spend(spending)

    assert result["transaction_date"].dt.strftime("%Y-%m-%d").tolist() == [
        "2025-01-05", "2025-01-12", "2025-02-03", "2025-02-12", "2025-03-05", "2025-03-09",
    ]
    assert result["cumulative_spend"].tolist() == approx(
        [100.00, 130.49, 180.74, 188.24, 199.24, 202.24]
    )


@pytest.mark.parametrize(
    "figures",
    [agg_by_category, agg_category_share, agg_monthly_trend, agg_daily_spend,
     agg_top_merchants, agg_cumulative_spend],
)
def test_no_spending_gives_no_figures(history, figures):
    """This happens when the user picks only the Income category."""
    nothing = get_expense_view(history, chosen(categories=["Income"]))

    assert figures(nothing).empty


# --- Budgets -------------------------------------------------------------------------


def budgets(limits):
    return pd.DataFrame({"category": list(limits), "monthly_limit": list(limits.values())}).astype(
        {"category": "str", "monthly_limit": "float64"}
    )


def as_limits(df):
    assert df["category"].is_unique
    return dict(zip(df["category"], df["monthly_limit"]))


def test_a_new_database_has_no_budgets(db):
    assert load_budgets(db).empty


def test_saved_budgets_are_loaded_again(db):
    save_budgets(db, budgets({"Food & Drink": 300.50, "Transport": 0}))

    assert as_limits(load_budgets(db)) == {"Food & Drink": 300.50, "Transport": 0}


def test_saving_budgets_again_replaces_the_old_ones(db):
    save_budgets(db, budgets({"Food & Drink": 300, "Transport": 80}))
    save_budgets(db, budgets({"Food & Drink": 250}))

    assert as_limits(load_budgets(db)) == {"Food & Drink": 250}


def test_an_upload_keeps_the_budgets(db, tmp_path):
    save_budgets(db, budgets({"Food & Drink": 300}))
    import_more(db, tmp_path, "01/04/2025,CAFE,5,,POS\n")

    assert as_limits(load_budgets(db)) == {"Food & Drink": 300}
    assert len(load_all_transactions(db)) == 13


def test_a_database_without_a_budget_table_has_no_budgets(tmp_path):
    path = tmp_path / "old.db"
    sqlite3.connect(path).close()

    assert load_budgets(str(path)).empty


def test_categories_without_a_budget_get_a_row_with_no_limit(tmp_path):
    result = add_missing_budget_rows(
        budgets({"Food & Drink": 300}), ["Transport", "Food & Drink", "Shopping"]
    )

    assert as_limits(result) == {"Food & Drink": 300, "Transport": 0, "Shopping": 0}
    no_budgets = load_budgets(str(tmp_path / "missing.db"))
    assert as_limits(add_missing_budget_rows(no_budgets, ["Transport"])) == {"Transport": 0}


@pytest.mark.parametrize("months", [1, 2])
def test_spending_is_compared_with_the_limit_for_the_months_shown(spending, months):
    limits = budgets({"Food & Drink": 100, "Transport": 50, "Utilities": 80, "Shopping": 0})

    result = get_budget_variance(spending, limits, months).set_index("category")

    assert result["monthly_limit"].to_dict() == {
        "Food & Drink": 100 * months, "Transport": 50 * months, "Utilities": 80 * months,
        "Subscriptions": 0, "Uncategorised": 0,
    }, "every category with a limit or with spending is compared, and no other"
    assert result["spent"].to_dict() == approx({
        "Food & Drink": 170.75, "Transport": 7.50, "Utilities": 0,
        "Subscriptions": 20.99, "Uncategorised": 3.00,
    })
    assert result.loc["Food & Drink", "remaining"] == approx(100 * months - 170.75)
    assert result.loc["Food & Drink", "utilisation_pct"] == approx(170.75 / months)
    assert limits["monthly_limit"].tolist() == [100, 50, 80, 0], "the saved limits do not change"


def test_the_most_used_budget_comes_first(spending):
    limits = budgets({"Utilities": 80, "Transport": 50, "Food & Drink": 100,
                      "Subscriptions": 100, "Uncategorised": 100})

    result = get_budget_variance(spending, limits)

    assert result["category"].tolist() == [
        "Food & Drink", "Subscriptions", "Transport", "Uncategorised", "Utilities",
    ]


# --- Changing a merchant's category --------------------------------------------------


def test_a_new_category_applies_to_all_of_a_merchants_transactions_at_once(db):
    before = categories_by_date(load_all_transactions(db))

    update_merchant_category(db, "FAIRPRICE", "Shopping")

    # The dashboard caches what it loads, so this also checks that it sees the change.
    after = categories_by_date(load_all_transactions(db))
    changed = {key: category for key, category in after.items() if before[key] != category}
    assert changed == {
        ("2025-01-05", "FAIRPRICE"): "Shopping",
        ("2025-01-12", "FAIRPRICE"): "Shopping",
        ("2025-02-03", "FAIRPRICE"): "Shopping",
    }


def test_a_new_category_is_kept_for_later_statements(db, tmp_path):
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    import_more(db, tmp_path, "01/04/2025,FAIRPRICE XTRA,5,,POS\n")

    assert categories_by_date(load_all_transactions(db))["2025-04-01", "FAIRPRICE"] == "Shopping"


def test_a_new_category_also_replaces_the_one_from_a_two_way_code(db):
    update_merchant_category(db, "PAYNOW AH SENG", "Food & Drink")

    categories = categories_by_date(load_all_transactions(db))
    assert categories["2025-01-28", "PAYNOW AH SENG"] == "Food & Drink"
    assert categories["2025-02-14", "PAYNOW AH SENG"] == "Food & Drink"


def test_a_merchant_with_an_apostrophe_can_be_changed(tmp_path):
    db = make_database(tmp_path, "01/01/2025,MCDONALDS BISHAN,8,,POS\n01/01/2025,GRAB,9,,\n")

    update_merchant_category(db, "MCDONALD'S", "Entertainment")

    assert categories_by_date(load_all_transactions(db)) == {
        ("2025-01-01", "MCDONALD'S"): "Entertainment", ("2025-01-01", "GRAB"): "Transport",
    }


def test_a_category_that_does_not_exist_changes_nothing(db):
    before = categories_by_date(load_all_transactions(db))

    update_merchant_category(db, "GRAB", "No Such Category")

    assert categories_by_date(load_all_transactions(db)) == before
