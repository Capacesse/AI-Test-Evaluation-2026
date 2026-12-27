"""Storing transactions and creating the first database: core/loader.py, core/bootstrap.py."""

import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from support import (
    CODES, ROWS, connect, import_rows, make_db, merchant_category, query, read_statement,
    statement, stored,
)

from core.bootstrap import ensure_database
from core.loader import build_code_cache, initialise_schema, load_transactions

COFFEE = ("05/04/2025", "KOUFU", "1.80", "", "POS")


@pytest.fixture
def db(tmp_path):
    return make_db(tmp_path / "finance.db")


# ── the first database ──────────────────────────────────────────────────────

def test_the_first_database_holds_the_sample_statement(tmp_path):
    db = str(tmp_path / "finance.db")
    assert ensure_database(db) is True

    found = query(
        db, "SELECT transaction_date, amount, merchant, category FROM v_transactions_full "
            "ORDER BY transaction_date"
    )
    expected = [   # the merchant is given by how its name starts
        ("2025-01-02", -45.30, "FAIRPRICE", "Food & Drink"),
        ("2025-01-03", -9.99, "SPOTIFY", "Subscriptions"),
        ("2025-01-04", -14.20, "COMFORT DELGRO TAXI", "Transport"),
        ("2025-01-05", -18.50, "GRAB", "Transport"),
        ("2025-01-06", -50.00, "TOP-UP TO PAYLAH!", "Transfers"),
        ("2025-01-07", 3500.00, "SALARY CREDIT JAN 2025", "Income"),
        ("2025-01-08", -23.10, "WATSONS", "Health & Wellness"),
        ("2025-01-09", -15.98, "NETFLIX.COM", "Subscriptions"),
        ("2025-01-10", -200.00, "ATM CASH WITHDRAWAL", "Cash Withdrawals"),
        ("2025-01-11", -3.98, "YOUTUBE PREMIUM", "Subscriptions"),
        ("2025-01-12", -145.00, "SINGAPORE POWER SERVICES", "Utilities"),
        ("2025-01-15", -22.40, "FOOD PANDA", "Food & Drink"),
        ("2025-01-20", 1.20, "INTEREST CREDIT", "Income"),
    ]
    assert [(d, a, c) for d, a, _, c in found] == [(d, a, c) for d, a, _, c in expected]
    for (_, _, name, _), (_, _, start, _) in zip(found, expected):
        assert name.startswith(start)
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"], "no half-built files left"


def test_an_existing_database_is_never_replaced(db):
    before = stored(db)
    assert ensure_database(db) is False
    assert stored(db) == before
    assert len(before) == len(ROWS)


def test_a_failed_first_start_leaves_nothing_behind_and_can_be_repeated(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("this is not a statement")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert not db.exists()

    broken.unlink()
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"]


def test_visitors_arriving_together_get_one_complete_database(tmp_path):
    db = str(tmp_path / "finance.db")
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda _: ensure_database(db), range(8)))
    assert results.count(True) == 1
    assert len(stored(db)) == 13


# ── importing ───────────────────────────────────────────────────────────────

def test_the_date_amount_code_and_text_are_stored(db):
    assert import_rows(db, ("05/04/2025", "Café O'Brien ☕", "1,234.56", "", "pos")) == (1, 0)
    row = query(
        db, "SELECT transaction_date, amount, description, transaction_code, merchant, category "
            "FROM v_transactions_full WHERE transaction_date = '2025-04-05'"
    )
    text = "CAFÉ O'BRIEN ☕"
    assert row == [("2025-04-05", -1234.56, text, "POS", text, "Shopping")]


def test_importing_the_same_file_again_adds_nothing(db):
    before = stored(db)
    assert import_rows(db, *ROWS) == (0, len(ROWS))
    assert stored(db) == before


def test_an_overlapping_file_adds_only_the_new_rows(db):
    assert import_rows(db, *ROWS[-3:], COFFEE) == (1, 3)
    assert len(stored(db)) == len(ROWS) + 1


def test_repeated_purchases_are_stored_once_each_however_often_they_are_imported(db):
    assert import_rows(db, COFFEE, COFFEE) == (2, 0)
    assert import_rows(db, COFFEE, COFFEE) == (0, 2)
    assert import_rows(db, COFFEE, COFFEE, COFFEE) == (1, 2)
    amounts = query(db, "SELECT amount FROM Transactions WHERE description = 'KOUFU'")
    assert amounts == [(-1.80,)] * 3


def test_payments_to_one_merchant_share_one_merchant_record(db):
    import_rows(db, ("05/04/2025", "FAIRPRICE XTRA AMK", "5", "", "POS"),
                ("06/04/2025", "NTUC FAIRPRICE", "6", "", "POS"))
    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name = 'FAIRPRICE'") == [(1,)]
    assert query(
        db, "SELECT SUM(amount) FROM v_transactions_full WHERE merchant = 'FAIRPRICE'"
    ) == [(-111.0,)]


def test_a_category_the_owner_chose_survives_the_next_import(db):
    conn = connect(db)
    conn.execute(
        "UPDATE Merchants SET category_id = (SELECT category_id FROM Categories "
        "WHERE name = 'Education') WHERE name = 'NETFLIX.COM'"
    )
    conn.commit()
    conn.close()
    import_rows(db, ("05/04/2025", "NETFLIX.COM", "15.98", "", "MST"))
    assert merchant_category(db, "NETFLIX.COM") == "Education"


def test_a_description_with_database_commands_is_only_text(db):
    nasty = "X'); DROP TABLE TRANSACTIONS;--"
    import_rows(db, ("05/04/2025", nasty, "5", "", "POS"))
    assert ("2025-04-05", -5.0, nasty) in stored(db)
    assert len(stored(db)) == len(ROWS) + 1


def test_a_large_statement_is_stored_completely(tmp_path):
    rows = [(f"{1 + i % 28:02d}/{1 + i % 12:02d}/2025", f"SHOP {i:04d}", f"{i}.25", "", "POS")
            for i in range(1, 1501)]
    db = make_db(tmp_path / "large.db", *rows)
    assert query(db, "SELECT COUNT(*), COUNT(DISTINCT description) FROM Transactions") == [
        (1500, 1500)
    ]
    assert query(db, "SELECT ROUND(SUM(amount), 2) FROM Transactions") == [
        (-(sum(range(1, 1501)) + 1500 * 0.25),)
    ]


# ── the tables ──────────────────────────────────────────────────────────────

def test_applying_the_schema_again_keeps_the_data(db):
    conn = connect(db)
    conn.execute("INSERT INTO Budgets VALUES ('Transport', 80)")
    conn.commit()
    before = [query(db, f"SELECT * FROM {t}") for t in ("Transactions", "Merchants", "Categories")]
    initialise_schema(conn)
    conn.commit()
    conn.close()
    after = [query(db, f"SELECT * FROM {t}") for t in ("Transactions", "Merchants", "Categories")]
    assert after == before
    assert query(db, "SELECT * FROM Budgets") == [("Transport", 80.0)]


def test_all_records_point_to_records_that_exist(db):
    assert query(db, "PRAGMA foreign_key_check") == []
    assert query(db, "PRAGMA integrity_check") == [("ok",)]


@pytest.mark.parametrize("table", ["Categories", "Merchants"])
def test_a_record_that_others_need_cannot_be_deleted(db, table):
    conn = connect(db)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(f"DELETE FROM {table}")
    conn.close()


def test_an_import_that_stops_halfway_can_be_undone(db):
    """Nothing is committed by the loader itself, so a failed import leaves no trace."""
    before = stored(db), query(db, "SELECT name FROM Merchants")
    conn = connect(db)
    conn.execute(
        "CREATE TEMP TRIGGER stop BEFORE INSERT ON Transactions WHEN NEW.description = 'LAST' "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    rows = read_statement(("05/04/2025", "FIRST", "1", "", "POS"),
                          ("06/04/2025", "LAST", "1", "", "POS"))
    with pytest.raises(sqlite3.Error):
        load_transactions(conn, rows, build_code_cache(conn))
    conn.rollback()
    conn.close()
    assert (stored(db), query(db, "SELECT name FROM Merchants")) == before


def test_a_copy_of_the_database_file_is_a_complete_backup(db, tmp_path):
    import_rows(db, COFFEE)
    copy = tmp_path / "backup.db"
    shutil.copy(db, copy)
    assert stored(copy) == stored(db)
    assert len(stored(copy)) == len(ROWS) + 1


def test_the_first_database_can_be_built_without_the_code_list(tmp_path):
    source = tmp_path / "statement.csv"
    source.write_bytes(statement(*ROWS))
    db = str(tmp_path / "finance.db")
    assert ensure_database(db, sample_csv=source, codes_path=tmp_path / "missing.txt")
    assert len(stored(db)) == len(ROWS)
    assert CODES.exists(), "the app ships with the bank's code list"
