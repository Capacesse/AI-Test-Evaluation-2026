"""Saving and loading: core/loader.py, core/bootstrap.py and the database half of dashboard/data.py."""

import io
import os
import shutil
import sqlite3
import subprocess
import sys
import threading

import pandas as pd
import pytest

from helpers import PROJECT, TWO_MONTHS, build_database, execute, import_statement, query, statement

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform
from dashboard.data import (
    load_all_transactions,
    load_budgets,
    load_category_names,
    save_budgets,
    update_merchant_category,
)


@pytest.fixture
def db(tmp_path):
    return str(build_database(tmp_path / "finance.db", *TWO_MONTHS))


def fresh(db) -> pd.DataFrame:
    """What a page opened now would load."""
    load_all_transactions.clear()
    return load_all_transactions(db)


def count(db) -> int:
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


def categories(df: pd.DataFrame, merchant: str) -> list[str]:
    return list(df[df["merchant"] == merchant].sort_values("transaction_date")["category"])


# --- the first run ----------------------------------------------------------

def test_the_first_run_creates_the_sample_database(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    df = fresh(str(db))
    found = {(d.strftime("%Y-%m-%d"), a, m, c)
             for d, a, m, c in df[["transaction_date", "amount", "merchant", "category"]].itertuples(index=False)}
    assert len(df) == 13
    assert found >= {
        ("2025-01-02", -45.30, "FAIRPRICE", "Food & Drink"),
        ("2025-01-05", -18.50, "GRAB", "Transport"),
        ("2025-01-07", 3500.00, "SALARY CREDIT JAN 2025", "Income"),
        ("2025-01-08", -23.10, "WATSONS", "Health & Wellness"),
        ("2025-01-09", -15.98, "NETFLIX.COM", "Subscriptions"),
        ("2025-01-10", -200.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-01-11", -3.98, "YOUTUBE PREMIUM", "Subscriptions"),
        ("2025-01-12", -145.00, "SINGAPORE POWER SERVICES", "Utilities"),
        ("2025-01-15", -22.40, "FOOD PANDA", "Food & Drink"),
        ("2025-01-20", 1.20, "INTEREST CREDIT", "Income"),
    }
    assert df[df["description"].str.contains("PAYLAH")]["category"].tolist() == ["Transfers"]


def test_an_existing_database_is_never_replaced_by_the_sample(db):
    assert ensure_database(db) is False
    assert count(db) == len(TWO_MONTHS)


def test_a_failed_first_run_leaves_nothing_half_made(tmp_path):
    db, bad = tmp_path / "finance.db", tmp_path / "bad.csv"
    bad.write_text("not,a,statement\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=bad)
    assert not db.exists(), "a half-made database would be used as if it were complete"
    assert ensure_database(str(db)) is True, "the next start works"
    assert count(db) == 13


def test_two_people_opening_the_app_first_get_one_complete_database(tmp_path):
    db, results, seen = tmp_path / "finance.db", [], []
    start = threading.Barrier(4)

    def first_visit():
        start.wait()
        results.append(ensure_database(str(db)))
        seen.append(count(db))

    threads = [threading.Thread(target=first_visit) for _ in range(4)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert sorted(results) == [False, False, False, True]
    assert seen == [13, 13, 13, 13]


# --- importing --------------------------------------------------------------

def test_importing_the_same_statement_again_adds_nothing(db):
    before = query(db, "SELECT * FROM Transactions ORDER BY 1")
    assert import_statement(db, *TWO_MONTHS) == (0, len(TWO_MONTHS))
    assert query(db, "SELECT * FROM Transactions ORDER BY 1") == before


def test_an_overlapping_statement_adds_only_what_is_new(db):
    assert import_statement(db, TWO_MONTHS[-1], "07/04/2025,KOPITIAM,3.00,,POS") == (1, 1)
    assert count(db) == len(TWO_MONTHS) + 1


def test_two_equal_purchases_on_one_day_are_both_kept(tmp_path):
    coffee = "05/01/2025,KOPITIAM,4.50,,POS"
    db = build_database(tmp_path / "finance.db", coffee, coffee)
    assert count(db) == 2
    assert import_statement(db, coffee, coffee, coffee) == (1, 2), "a later export shows a third one"
    assert import_statement(db, coffee) == (0, 1)


def test_nothing_is_stored_until_the_whole_import_is_confirmed(db):
    # The caller commits at the end. If the loader saved each row, a failure
    # halfway would leave part of a statement behind.
    before = count(db)
    clean = transform(extract(io.BytesIO(statement("01/05/2025,A,1,,POS", "02/05/2025,B,1,,POS").encode())))
    conn = sqlite3.connect(db)
    assert load_transactions(conn, clean, build_code_cache(conn)) == (2, 0)
    conn.rollback()
    conn.close()
    assert count(db) == before
    assert query(db, "SELECT * FROM Merchants WHERE name IN ('A', 'B')") == []


def test_each_transaction_keeps_its_date_amount_and_code(db):
    assert query(db, "SELECT transaction_date, amount, transaction_code FROM Transactions "
                     "ORDER BY transaction_date, amount") == [
        ("2025-03-10", -40.0, "POS"), ("2025-03-10", -15.0, "POS"), ("2025-03-12", -20.0, "MST"),
        ("2025-03-15", 2000.0, "IBG"), ("2025-03-20", -300.0, "ICT"), ("2025-04-02", -60.0, "POS"),
        ("2025-04-03", -100.0, "AWL"), ("2025-04-05", -7.5, None), ("2025-04-06", 25.0, "ICT"),
    ]


def test_an_unknown_bank_code_does_not_stop_the_import(db):
    assert import_statement(db, "07/05/2025,ODD SHOP,3.00,,NOSUCHCODE") == (1, 0)
    assert categories(fresh(db), "ODD SHOP") == ["Uncategorised"]


def test_text_that_looks_like_commands_is_stored_as_text(db):
    evil = "ROBERT'); DROP TABLE Transactions;--"
    assert import_statement(db, f"07/05/2025,{evil},3.00,,POS", "08/05/2025,<script>alert(1)</script>,3.00,,POS",
                            "09/05/2025,CAFÉ O'NEIL 🍰,3.00,,POS") == (3, 0)
    df = fresh(db)
    assert len(df) == len(TWO_MONTHS) + 3
    assert evil.upper() in set(df["description"])
    assert "<SCRIPT>ALERT(1)</SCRIPT>" in set(df["description"])
    assert "CAFÉ O'NEIL 🍰" in set(df["merchant"])


# --- loading ----------------------------------------------------------------

def test_transactions_load_newest_first_with_their_month_and_day(db):
    df = fresh(db)
    assert df["transaction_date"].is_monotonic_decreasing
    first = df.iloc[-1]
    assert (first["month"], first["day"], bool(first["is_expense"])) == ("2025-03", 10, True)
    assert df["is_expense"].sum() == 7


def test_a_long_list_loads_every_transaction_once(tmp_path):
    rows = [f"{1 + i % 28:02d}/{1 + i % 12:02d}/2024,SHOP {i},{1 + i}.00,,POS" for i in range(1500)]
    df = fresh(str(build_database(tmp_path / "finance.db", *rows)))
    assert len(df) == 1500
    assert df["transaction_id"].is_unique
    assert df["amount"].sum() == -sum(range(1, 1501))
    assert df["transaction_date"].is_monotonic_decreasing


def test_a_two_way_code_follows_the_sign_of_each_transaction(db):
    # The same person is paid by, and pays, the owner. One merchant, two categories.
    assert categories(fresh(db), "PAYNOW TO ALEX") == ["PayNow & FAST", "Income"]


def test_no_database_and_an_empty_database_load_as_empty(tmp_path):
    missing = str(tmp_path / "missing.db")
    assert load_all_transactions(missing).empty
    assert load_budgets(missing).empty
    assert load_category_names(missing) == []
    assert not os.path.exists(missing), "looking must not create a file"

    empty = str(tmp_path / "empty.db")
    conn = sqlite3.connect(empty)
    initialise_schema(conn)
    conn.commit()
    conn.close()
    assert load_all_transactions(empty).empty
    assert "Food & Drink" in load_category_names(empty)


def test_category_names_are_sorted_and_complete(db):
    names = load_category_names(db)
    assert names == sorted(names) and len(names) == len(set(names))
    assert set(names) >= {"Cash Withdrawals", "Income", "PayNow & FAST", "Insurance", "Subscriptions",
                          "Shopping", "Uncategorised", "Food & Drink", "Transport", "Transfers"}


# --- changing a merchant's category -----------------------------------------

def test_changing_a_category_moves_all_of_that_merchant_and_no_other(db):
    before = load_all_transactions(db)          # fills the cache, as an open page does
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    after = load_all_transactions(db)           # must not be the cached copy
    assert categories(after, "FAIRPRICE") == ["Shopping"] * 3
    others = lambda df: df[df["merchant"] != "FAIRPRICE"].reset_index(drop=True)
    pd.testing.assert_frame_equal(others(after), others(before))


def test_a_changed_category_is_kept_when_more_statements_are_imported(db):
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    import_statement(db, *TWO_MONTHS, "07/05/2025,FAIRPRICE XTRA,9.00,,POS")
    assert categories(fresh(db), "FAIRPRICE") == ["Shopping"] * 4


def test_a_chosen_category_beats_the_two_way_code(db):
    update_merchant_category(db, "PAYNOW TO ALEX", "Food & Drink")
    assert categories(fresh(db), "PAYNOW TO ALEX") == ["Food & Drink", "Food & Drink"]


@pytest.mark.parametrize("name, similar", [
    ("O'BRIEN'S", "OBRIENS"), ("X' OR '1'='1", "X"), ("50% OFF", "50 CENTS OFF"), ("CAFÉ 🍰", "CAFE"),
])
def test_a_merchant_with_an_unusual_name_can_be_changed(db, name, similar):
    import_statement(db, f"07/05/2025,{name},3.00,,POS", f"07/05/2025,{similar},3.00,,POS")
    update_merchant_category(db, name, "Donations")
    df = fresh(db)
    assert list(df[df["category"] == "Donations"]["merchant"]) == [name]


def test_a_category_that_does_not_exist_changes_nothing(db):
    before = fresh(db)
    update_merchant_category(db, "FAIRPRICE", "No Such Category")
    pd.testing.assert_frame_equal(fresh(db), before)


def test_a_category_or_merchant_in_use_cannot_be_deleted(db):
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    for table, name in (("Categories", "Food & Drink"), ("Merchants", "FAIRPRICE")):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(f"DELETE FROM {table} WHERE name = ?", (name,))
    conn.close()


# --- budgets ----------------------------------------------------------------

def limits(db) -> dict[str, float]:
    return dict(load_budgets(db).itertuples(index=False))


def table(**values) -> pd.DataFrame:
    return pd.DataFrame({"category": list(values), "monthly_limit": list(values.values())})


def test_budgets_are_saved_changed_and_removed(db):
    assert load_budgets(db).empty
    save_budgets(db, table(Transport=100.0, Shopping=50.25))
    assert limits(db) == {"Transport": 100.0, "Shopping": 50.25}
    save_budgets(db, table(Transport=120.0, Shopping=50.25))
    assert limits(db) == {"Transport": 120.0, "Shopping": 50.25}
    assert len(load_budgets(db)) == 2, "saving again replaces, it does not add rows"
    save_budgets(db, table(Transport=120.0))
    assert limits(db) == {"Transport": 120.0}


def test_saving_budgets_leaves_transactions_alone(db):
    before = fresh(db)
    save_budgets(db, table(Transport=100.0))
    pd.testing.assert_frame_equal(fresh(db), before)


# --- older databases, backups -----------------------------------------------

def test_a_database_from_before_budgets_existed_still_works(db):
    execute(db, "DROP TABLE Budgets")
    assert list(load_budgets(db).columns) == ["category", "monthly_limit"]
    assert len(fresh(db)) == len(TWO_MONTHS)
    save_budgets(db, table(Transport=100.0))
    assert limits(db) == {"Transport": 100.0}


def test_opening_the_schema_again_keeps_everything(db):
    save_budgets(db, table(Transport=100.0))
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    before = fresh(db)
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.commit()
    conn.close()
    pd.testing.assert_frame_equal(fresh(db), before)
    assert limits(db) == {"Transport": 100.0}


def test_a_copy_of_the_database_file_is_a_working_backup(db, tmp_path):
    save_budgets(db, table(Transport=100.0))
    update_merchant_category(db, "FAIRPRICE", "Shopping")
    before = fresh(db)
    backup = str(tmp_path / "backup.db")
    shutil.copyfile(db, backup)
    import_statement(db, "07/05/2025,LATER SHOP,3.00,,POS")
    pd.testing.assert_frame_equal(fresh(backup), before)
    assert limits(backup) == {"Transport": 100.0}


# --- the command line (the app tells people to use it) ----------------------

def test_the_command_line_import(tmp_path):
    csv_file, db = tmp_path / "bank.csv", tmp_path / "finance.db"
    csv_file.write_text(statement(*TWO_MONTHS), encoding="utf-8")

    def run(*extra):
        done = subprocess.run([sys.executable, "etl.py", "--csv", str(csv_file), "--db", str(db), *extra],
                              cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
                              env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        assert done.returncode == 0, done.stderr
        return count(db)

    assert run() == len(TWO_MONTHS)
    assert run() == len(TWO_MONTHS), "running it again adds nothing"
    save_budgets(str(db), table(Transport=100.0))
    assert run() == len(TWO_MONTHS) and limits(str(db)) == {"Transport": 100.0}
    csv_file.write_text(statement(TWO_MONTHS[0]), encoding="utf-8")
    assert run("--reset") == 1, "--reset starts again from the file"
