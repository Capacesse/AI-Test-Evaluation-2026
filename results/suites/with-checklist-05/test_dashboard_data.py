"""dashboard/data.py: loading, filtering, adding up, budgets and category changes."""

import pandas as pd
import pytest

from finance_helpers import import_rows, make_db, query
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

ROWS = [
    # id, date, amount, merchant, category
    (1, "2025-01-05", -10.00, "KOPI", "Food & Drink"),
    (2, "2025-01-05", -5.50, "BUS", "Transport"),
    (3, "2025-01-20", -4.50, "KOPI", "Food & Drink"),
    (4, "2025-01-21", -100.00, "ATM", "Cash Withdrawals"),
    (5, "2025-01-22", -30.00, "JOHN", "PayNow & FAST"),
    (6, "2025-01-23", -20.00, "WALLET", "Transfers"),
    (7, "2025-01-24", -1.00, "SAVINGS", "Internal Transfers"),
    (8, "2025-01-25", 3000.00, "EMPLOYER", "Income"),
    (9, "2025-02-05", -20.00, "BUS", "Transport"),
    (10, "2025-02-06", 7.00, "SHOP", "Shopping"),
    (11, "2025-02-07", -60.00, "SHOP", "Shopping"),
]
TRANSFERS = {4, 5, 6, 7}
INCOME = {8, 10}
ALL = set(range(1, 12))


@pytest.fixture
def df() -> pd.DataFrame:
    frame = pd.DataFrame(ROWS, columns=["transaction_id", "transaction_date", "amount", "merchant", "category"])
    frame["transaction_date"] = pd.to_datetime(frame["transaction_date"])
    frame["description"] = frame["merchant"]
    frame["month"] = frame["transaction_date"].dt.strftime("%Y-%m")
    frame["day"] = frame["transaction_date"].dt.day
    frame["is_expense"] = frame["amount"] < 0
    return frame


def choice(months=(), categories=(), transfers=False, income=False) -> FilterState:
    return FilterState(list(months), list(categories), transfers, income)


def ids(frame) -> set[int]:
    return set(frame["transaction_id"])


# --------------------------------------------------------------------- filters

def test_month_scope(df):
    assert ids(get_month_scoped(df, choice(["2025-01"]))) == {1, 2, 3, 4, 5, 6, 7, 8}
    assert ids(get_month_scoped(df, choice(["2025-02"]))) == {9, 10, 11}
    assert ids(get_month_scoped(df, choice(["2025-01", "2025-02"]))) == ALL
    assert ids(get_month_scoped(df, choice())) == ALL


def test_the_top_row_is_not_narrowed_by_category_or_switches(df):
    assert ids(get_month_scoped(df, choice(["2025-02"], ["Transport"]))) == {9, 10, 11}


@pytest.mark.parametrize(
    "state, expected",
    [
        (choice(), ALL - TRANSFERS - INCOME),
        (choice(transfers=True), ALL - INCOME),
        (choice(["2025-01"]), {1, 2, 3}),
        (choice(["2025-02"]), {9, 11}),
        (choice(categories=["Transport"]), {2, 9}),
        (choice(["2025-02"], ["Transport"]), {9}),
        (choice(["2025-01"], ["Transport", "Food & Drink"]), {1, 2, 3}),
        (choice(categories=["Cash Withdrawals", "Transport"]), {2, 9}),
        (choice(categories=["Cash Withdrawals", "Transport"], transfers=True), {2, 4, 9}),
        (choice(["2025-03"]), set()),
    ],
)
def test_spending_view(df, state, expected):
    assert ids(get_expense_view(df, state)) == expected


@pytest.mark.parametrize("transfers", [False, True])
def test_the_spending_view_never_holds_money_in(df, transfers):
    view = get_expense_view(df, choice(transfers=transfers, income=True))
    assert (view["amount"] < 0).all()


@pytest.mark.parametrize(
    "state, expected",
    [
        (choice(income=True, transfers=True), ALL),
        (choice(transfers=True), ALL - INCOME),
        (choice(["2025-02"], income=True), {9, 10, 11}),
        (choice(["2025-02"]), {9, 11}),
        (choice(["2025-02"], ["Shopping"], income=True), {10, 11}),
        (choice(["2025-02"], ["Shopping"]), {11}),
        (choice(categories=["Income"], income=True), {8}),
    ],
)
def test_log_view(df, state, expected):
    assert ids(get_full_view(df, state)) == expected


def test_filters_leave_the_loaded_data_alone(df):
    before = df.copy(deep=True)
    for view in (get_month_scoped, get_expense_view, get_full_view):
        result = view(df, choice(["2025-01"], ["Transport"]))
        result["amount"] = 0
    pd.testing.assert_frame_equal(df, before)


# ---------------------------------------------------------------------- totals

@pytest.fixture
def spending(df):
    return get_expense_view(df, choice())


def test_spending_by_category_largest_first(spending):
    result = agg_by_category(spending)
    assert result[["category", "spent"]].values.tolist() == [
        ["Shopping", 60.0], ["Transport", 25.5], ["Food & Drink", 14.5]
    ]


def test_share_of_spending(spending):
    result = agg_category_share(spending)
    assert dict(zip(result["category"], result["share_pct"])) == {
        "Shopping": 60.0, "Transport": 25.5, "Food & Drink": 14.5
    }


def test_spending_by_month(spending):
    result = agg_monthly_trend(spending)
    assert sorted(result[["month", "category", "spent"]].values.tolist()) == [
        ["2025-01", "Food & Drink", 14.5],
        ["2025-01", "Transport", 5.5],
        ["2025-02", "Shopping", 60.0],
        ["2025-02", "Transport", 20.0],
    ]


def test_spending_by_day_of_the_month(spending):
    result = agg_daily_spend(spending)
    assert sorted(result[["day", "category", "spent"]].values.tolist()) == [
        [5, "Food & Drink", 10.0],
        [5, "Transport", 25.5],  # 5 January and 5 February
        [7, "Shopping", 60.0],
        [20, "Food & Drink", 4.5],
    ]


def test_top_merchants(spending):
    result = agg_top_merchants(spending)
    assert result[["merchant", "category", "total", "txns"]].values.tolist() == [
        ["SHOP", "Shopping", 60.0, 1], ["BUS", "Transport", 25.5, 2], ["KOPI", "Food & Drink", 14.5, 2]
    ]


def test_top_merchants_keeps_the_biggest_not_the_first():
    many = pd.DataFrame(
        {
            "merchant": [f"SHOP {n:02}" for n in range(1, 31)],
            "category": "Shopping",
            "amount": [-float(n) for n in range(1, 31)],
        }
    )
    assert agg_top_merchants(many, n=3)["merchant"].tolist() == ["SHOP 30", "SHOP 29", "SHOP 28"]
    by_default = agg_top_merchants(many)
    assert len(by_default) == 12
    assert by_default["total"].tolist() == [float(n) for n in range(30, 18, -1)]


def test_running_total_goes_by_date(spending):
    shuffled = spending.sample(frac=1, random_state=3)
    result = agg_cumulative_spend(shuffled)
    assert [d.strftime("%Y-%m-%d") for d in result["transaction_date"]] == [
        "2025-01-05", "2025-01-20", "2025-02-05", "2025-02-07"
    ]
    assert result["cumulative_spend"].tolist() == [15.5, 20.0, 40.0, 100.0]


def test_totals_of_nothing_are_empty(spending):
    nothing = spending.iloc[0:0]
    for total in (
        agg_by_category, agg_category_share, agg_monthly_trend,
        agg_daily_spend, agg_top_merchants, agg_cumulative_spend,
    ):
        assert total(nothing).empty, total.__name__


# --------------------------------------------------------------------- loading

def test_a_missing_database_gives_empty_results(tmp_path):
    missing = str(tmp_path / "nothing.db")
    assert load_all_transactions(missing).empty
    assert load_category_names(missing) == []
    assert load_budgets(missing).empty
    assert not (tmp_path / "nothing.db").exists()


def test_transactions_are_loaded_newest_first_with_their_details(tmp_path):
    db = make_db(
        tmp_path / "finance.db",
        ("2025-01-31", "FAIRPRICE", "45.30", "", "POS"),
        ("2025-03-01", "SALARY CREDIT", "", "3500", "IBG"),
        ("2025-02-28", "SPOTIFY", "9.99", "", ""),
    )
    df = load_all_transactions(db)
    columns = ["transaction_date", "month", "day", "amount", "merchant", "category", "is_expense"]
    assert [[str(v)[:10] if i == 0 else v for i, v in enumerate(row)] for row in df[columns].values.tolist()] == [
        ["2025-03-01", "2025-03", 1, 3500.0, "SALARY CREDIT", "Income", False],
        ["2025-02-28", "2025-02", 28, -9.99, "SPOTIFY", "Subscriptions", True],
        ["2025-01-31", "2025-01", 31, -45.3, "FAIRPRICE", "Food & Drink", True],
    ]
    codes = dict(zip(df["merchant"], df["code_description"]))
    assert codes["SALARY CREDIT"] == "Payments / Collections via GIRO"


@pytest.mark.parametrize("first", ["in", "out"])
def test_a_person_who_pays_and_is_paid_is_sorted_by_the_sign(tmp_path, first):
    """The category is kept with the merchant, so the order of arrival must not matter."""
    money_in = ("2025-01-05", "JOHN TAN", "", "25.00", "ICT")
    money_out = ("2025-01-06", "JOHN TAN", "40.00", "", "ICT")
    rows = [money_in, money_out] if first == "in" else [money_out, money_in]
    db = make_db(tmp_path / "finance.db", rows[0])
    import_rows(db, rows[1])
    df = load_all_transactions(db)
    assert dict(zip(df["amount"], df["category"])) == {25.0: "Income", -40.0: "PayNow & FAST"}


def test_a_category_chosen_for_a_person_is_not_overruled(tmp_path):
    db = make_db(tmp_path / "finance.db", ("2025-01-06", "JOHN TAN", "40.00", "", "ICT"))
    update_merchant_category(db, "JOHN TAN", "Education")
    assert load_all_transactions(db)["category"].tolist() == ["Education"]


def test_category_names_are_complete_and_in_order(tmp_path):
    names = load_category_names(make_db(tmp_path / "finance.db", ("2025-01-06", "KOPI", "4", "", "POS")))
    assert names == sorted(names)
    assert len(names) == len(set(names))
    assert {
        "Food & Drink", "Transport", "Subscriptions", "Health & Wellness", "Shopping", "Utilities",
        "Entertainment", "Transfers", "PayNow & FAST", "Cash Withdrawals", "Income", "Insurance",
        "Education", "Uncategorised",
    } <= set(names)


# --------------------------------------------------------------- category changes

@pytest.fixture
def two_shops(tmp_path):
    return make_db(
        tmp_path / "finance.db",
        ("2025-01-05", "O'BRIEN & SÖNS", "5.00", "", "POS"),
        ("2025-01-06", "O'BRIEN & SÖNS", "6.00", "", "POS"),
        ("2025-01-07", "BOOK SHOP", "7.00", "", "POS"),
    )


def test_changing_a_category_changes_that_merchant_only_and_at_once(two_shops):
    before = load_all_transactions(two_shops)  # also fills the cache
    assert set(before["category"]) == {"Shopping"}
    update_merchant_category(two_shops, "O'BRIEN & SÖNS", "Entertainment")
    after = load_all_transactions(two_shops)
    assert sorted(zip(after["merchant"], after["category"])) == [
        ("BOOK SHOP", "Shopping"),
        ("O'BRIEN & SÖNS", "Entertainment"),
        ("O'BRIEN & SÖNS", "Entertainment"),
    ]


def test_an_unknown_category_or_merchant_changes_nothing(two_shops):
    before = query(two_shops, "SELECT * FROM Merchants ORDER BY merchant_id")
    update_merchant_category(two_shops, "BOOK SHOP", "No Such Category")
    update_merchant_category(two_shops, "NO SUCH SHOP", "Transport")
    update_merchant_category(two_shops, "' OR '1'='1", "Transport")
    assert query(two_shops, "SELECT * FROM Merchants ORDER BY merchant_id") == before


# --------------------------------------------------------------------- budgets

def budgets(**limits) -> pd.DataFrame:
    names = {"food": "Food & Drink", "transport": "Transport", "shopping": "Shopping", "fun": "Entertainment"}
    return pd.DataFrame(
        [(names[k], v) for k, v in limits.items()], columns=["category", "monthly_limit"]
    ).astype({"category": "str", "monthly_limit": "float64"})


def as_dict(frame, value) -> dict:
    return dict(zip(frame["category"], frame[value]))


def test_budgets_are_saved_and_replaced(two_shops):
    assert load_budgets(two_shops).empty
    save_budgets(two_shops, budgets(food=300.55, transport=0))
    assert as_dict(load_budgets(two_shops), "monthly_limit") == {"Food & Drink": 300.55, "Transport": 0.0}
    save_budgets(two_shops, budgets(food=250, shopping=80))
    assert as_dict(load_budgets(two_shops), "monthly_limit") == {"Food & Drink": 250.0, "Shopping": 80.0}


def test_saving_budgets_keeps_the_transactions(two_shops):
    before = query(two_shops, "SELECT * FROM Transactions")
    save_budgets(two_shops, budgets(food=1))
    assert query(two_shops, "SELECT * FROM Transactions") == before


def test_a_database_made_before_budgets_existed_still_works(two_shops):
    import sqlite3

    conn = sqlite3.connect(two_shops)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    conn.close()
    empty = load_budgets(two_shops)
    assert empty.empty and list(empty.columns) == ["category", "monthly_limit"]
    save_budgets(two_shops, budgets(food=300))
    assert as_dict(load_budgets(two_shops), "monthly_limit") == {"Food & Drink": 300.0}


def test_each_spending_category_gets_a_budget_row_once():
    result = add_missing_budget_rows(budgets(food=300, fun=50), ["Food & Drink", "Transport"])
    assert result.values.tolist() == [["Food & Drink", 300.0], ["Entertainment", 50.0], ["Transport", 0.0]]
    first_time = add_missing_budget_rows(pd.DataFrame(columns=["category", "monthly_limit"]), ["Transport"])
    assert first_time.values.tolist() == [["Transport", 0.0]]


def test_budget_against_spending(spending):
    result = get_budget_variance(spending, budgets(food=29, transport=20, fun=40))
    table = {
        r.category: (r.monthly_limit, r.spent, r.remaining) for r in result.itertuples()
    }
    assert table == {
        "Food & Drink": (29.0, 14.5, 14.5),
        "Transport": (20.0, 25.5, -5.5),  # over the limit
        "Entertainment": (40.0, 0.0, 40.0),  # a limit, but nothing spent
        "Shopping": (0.0, 60.0, -60.0),  # spending, but no limit
    }
    used = as_dict(result, "utilisation_pct")
    assert used["Food & Drink"] == pytest.approx(50)
    assert used["Transport"] == pytest.approx(127.5)
    assert used["Entertainment"] == 0


def test_the_monthly_limit_is_multiplied_by_the_months_shown(spending):
    limits = budgets(food=29, transport=20)
    result = as_dict(get_budget_variance(spending, limits, months=2), "monthly_limit")
    assert (result["Food & Drink"], result["Transport"]) == (58.0, 40.0)
    assert limits["monthly_limit"].tolist() == [29.0, 20.0]  # the saved limits stay as they are


def test_categories_with_neither_a_limit_nor_spending_are_left_out(spending):
    assert "Entertainment" not in set(get_budget_variance(spending, budgets(fun=0))["category"])
