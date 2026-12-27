"""Storing transactions in SQLite: no duplicates, no losses, no half-finished work."""

import os
import sqlite3
import subprocess
import sys
import threading

import pytest

from finance_helpers import (
    PROJECT,
    SAMPLE_CSV,
    clean_rows,
    connect,
    count_transactions,
    import_rows,
    make_db,
    query,
    statement,
)
from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions
from core.transformer import extract, transform
from dashboard.data import load_all_transactions, save_budgets, update_merchant_category

KOPI = ("2025-01-05", "KOPI SHOP", "5.00", "", "POS")
TEH = ("2025-01-06", "TEH HOUSE", "3.00", "", "POS")


# ---------------------------------------------------------- importing statements

def test_importing_the_same_file_again_adds_nothing(tmp_path):
    db = str(tmp_path / "finance.db")
    ensure_database(db)
    before = query(db, "SELECT * FROM Transactions ORDER BY transaction_id")
    assert len(before) == 13

    conn = connect(db)
    again = load_transactions(conn, transform(extract(str(SAMPLE_CSV))), build_code_cache(conn))
    conn.commit()
    conn.close()

    assert again == (0, 13)
    assert query(db, "SELECT * FROM Transactions ORDER BY transaction_id") == before


def test_a_newer_statement_that_overlaps_adds_only_the_new_rows(tmp_path):
    db = make_db(tmp_path / "finance.db", KOPI, TEH)
    later = ("2025-01-07", "TEH HOUSE", "4.00", "", "POS")
    assert import_rows(db, TEH, later) == (1, 1)
    assert count_transactions(db) == 3


def test_two_equal_purchases_on_one_day_are_both_kept_once(tmp_path):
    db = make_db(tmp_path / "finance.db", KOPI, KOPI, TEH)
    assert count_transactions(db) == 3
    assert import_rows(db, KOPI, KOPI, TEH) == (0, 3)
    assert count_transactions(db) == 3


def test_the_database_itself_refuses_a_duplicate(tmp_path):
    db = make_db(tmp_path / "finance.db", KOPI)
    conn = connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash) "
            "SELECT transaction_date, amount, description, merchant_id, transaction_hash FROM Transactions"
        )
    conn.close()


def test_values_are_stored_exactly(tmp_path):
    text = "O'BRIEN CAFÉ 🍜'); DROP TABLE TRANSACTIONS;--"
    db = make_db(tmp_path / "finance.db", ("31/12/2024", text, "1,234.56", "", "POS"))
    assert query(db, "SELECT transaction_date, amount, description, transaction_code FROM Transactions") == [
        ("2024-12-31", -1234.56, text, "POS")
    ]


def test_a_transaction_with_an_unknown_code_is_kept(tmp_path):
    db = make_db(tmp_path / "finance.db", ("2025-01-05", "SPOTIFY", "9.99", "", "ZZZ9"))
    assert query(db, "SELECT amount, transaction_code FROM Transactions") == [(-9.99, None)]
    loaded = load_all_transactions(db)
    assert loaded[["merchant", "category"]].values.tolist() == [["SPOTIFY", "Subscriptions"]]


def test_a_changed_category_survives_the_next_import(tmp_path):
    db = make_db(tmp_path / "finance.db", ("2025-01-05", "SPOTIFY", "9.99", "", "MST"))
    update_merchant_category(db, "SPOTIFY", "Entertainment")
    assert import_rows(db, ("2025-02-05", "SPOTIFY", "9.99", "", "MST")) == (1, 0)
    assert load_all_transactions(db)["category"].tolist() == ["Entertainment", "Entertainment"]


def test_an_import_keeps_the_saved_budgets(tmp_path):
    import pandas as pd

    db = make_db(tmp_path / "finance.db", KOPI)
    save_budgets(db, pd.DataFrame({"category": ["Shopping"], "monthly_limit": [120.0]}))
    import_rows(db, TEH)
    assert query(db, "SELECT category, monthly_limit FROM Budgets") == [("Shopping", 120.0)]


def test_an_import_that_fails_halfway_can_be_undone_completely(tmp_path):
    db = make_db(tmp_path / "finance.db", KOPI)
    conn = connect(db)
    conn.execute(
        "CREATE TRIGGER fail_late BEFORE INSERT ON Transactions WHEN NEW.description = 'BROKEN' "
        "BEGIN SELECT RAISE(ABORT, 'disk trouble'); END"
    )
    conn.commit()
    rows = clean_rows(TEH, ("2025-01-07", "BROKEN", "1.00", "", "POS"))
    with pytest.raises(sqlite3.Error):
        load_transactions(conn, rows, build_code_cache(conn))
    conn.rollback()
    conn.close()
    assert query(db, "SELECT description FROM Transactions") == [("KOPI SHOP",)]
    assert query(db, "SELECT name FROM Merchants") == [("KOPI SHOP",)]


# ------------------------------------------------------------------ the schema

def test_applying_the_schema_again_keeps_the_data(tmp_path):
    db = make_db(tmp_path / "finance.db", KOPI, TEH)
    conn = connect(db)
    categories = conn.execute("SELECT COUNT(*) FROM Categories").fetchone()[0]
    initialise_schema(conn)
    initialise_schema(conn)
    assert conn.execute("SELECT COUNT(*) FROM Categories").fetchone()[0] == categories
    conn.close()
    assert count_transactions(db) == 2


@pytest.mark.parametrize("table, column", [("Merchants", "merchant_id"), ("Categories", "category_id")])
def test_a_merchant_or_category_in_use_cannot_be_deleted(tmp_path, table, column):
    db = make_db(tmp_path / "finance.db", KOPI)
    used = query(db, "SELECT merchant_id, category_id FROM Merchants")[0]
    key = used[0] if table == "Merchants" else used[1]
    conn = connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (key,))
    conn.close()


def test_the_joined_view_shows_each_transaction_once(tmp_path):
    db = str(tmp_path / "finance.db")
    ensure_database(db)
    rows = query(db, "SELECT merchant, category, amount FROM v_transactions_full")
    assert len(rows) == 13
    assert ("GRAB", "Transport", -18.5) in rows


# ---------------------------------------------------- creating the first database

def test_the_first_database_comes_from_the_sample_file(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    assert count_transactions(db) == 13
    assert query(db, "SELECT COUNT(*) FROM TransactionCodes")[0][0] > 900
    assert round(query(db, "SELECT SUM(amount) FROM Transactions")[0][0], 2) == 2952.75


def test_an_existing_database_is_never_replaced(tmp_path):
    db = make_db(tmp_path / "finance.db", KOPI)
    assert ensure_database(db) is False
    assert query(db, "SELECT description FROM Transactions") == [("KOPI SHOP",)]


def test_a_failed_first_build_leaves_nothing_behind_and_can_be_repeated(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir()
    broken = tmp_path / "broken.csv"
    broken.write_text("this is not a statement\n")
    db = folder / "finance.db"
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert list(folder.iterdir()) == []
    assert ensure_database(str(db)) is True
    assert count_transactions(db) == 13


def test_a_build_that_was_cut_off_does_not_block_the_next_one(tmp_path):
    db = tmp_path / "finance.db"
    (tmp_path / "finance.building.db").write_bytes(b"half a file")
    assert ensure_database(str(db)) is True
    assert count_transactions(db) == 13


def test_two_first_visitors_at_once_share_one_database(tmp_path):
    db = str(tmp_path / "finance.db")
    start = threading.Barrier(6)
    results, errors = [], []

    def visit():
        start.wait()
        try:
            results.append(ensure_database(db))
        except Exception as error:
            errors.append(error)

    visitors = [threading.Thread(target=visit) for _ in range(6)]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join()
    assert errors == []
    assert sorted(results) == [False] * 5 + [True]
    assert count_transactions(db) == 13


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
def test_nobody_can_open_the_first_database_before_it_is_complete(tmp_path):
    """The sample is a pipe here, so the build stops in the middle until the test feeds it."""
    folder = tmp_path / "data"
    folder.mkdir()
    db, pipe = folder / "finance.db", tmp_path / "slow.csv"
    os.mkfifo(pipe)
    build = threading.Thread(target=ensure_database, args=(str(db),), kwargs={"sample_csv": pipe}, daemon=True)
    build.start()
    with open(pipe, "wb") as feed:  # opens when the build starts to read
        assert list(folder.iterdir()), "the build should be under way"
        assert not db.exists()
        feed.write(SAMPLE_CSV.read_bytes())
    build.join(timeout=30)
    assert count_transactions(db) == 13


def test_a_missing_code_list_does_not_stop_the_first_build(tmp_path):
    db = str(tmp_path / "finance.db")
    assert ensure_database(db, codes_path=tmp_path / "missing.txt") is True
    df = load_all_transactions(db)
    assert len(df) == 13
    # Rules that need no code list still work
    found = dict(zip(df["merchant"], df["category"]))
    assert found["GRAB"] == "Transport"
    assert found["ATM CASH WITHDRAWAL"] == "Cash Withdrawals"
    assert found["SALARY CREDIT JAN 2025"] == "Income"


# ---------------------------------------------------------- the command-line load

def run_etl(*arguments):
    return subprocess.run(
        [sys.executable, "etl.py", *map(str, arguments)],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_the_command_line_load_can_be_repeated_and_reset(tmp_path):
    db, source = tmp_path / "finance.db", tmp_path / "bank.csv"
    source.write_bytes(statement(KOPI, TEH))
    for _ in range(2):
        done = run_etl("--csv", source, "--db", db)
        assert done.returncode == 0, done.stderr
        assert count_transactions(db) == 2

    source.write_bytes(statement(TEH))
    assert run_etl("--csv", source, "--db", db).returncode == 0
    assert count_transactions(db) == 2
    done = run_etl("--csv", source, "--db", db, "--reset")
    assert done.returncode == 0, done.stderr
    assert query(db, "SELECT description FROM Transactions") == [("TEH HOUSE",)]


def test_a_failed_command_line_load_keeps_the_existing_data(tmp_path):
    db, source = tmp_path / "finance.db", tmp_path / "bank.csv"
    source.write_bytes(statement(KOPI))
    assert run_etl("--csv", source, "--db", db).returncode == 0
    source.write_text("this is not a statement\n")
    assert run_etl("--csv", source, "--db", db).returncode != 0
    assert query(db, "SELECT description FROM Transactions") == [("KOPI SHOP",)]
