"""Creating the database, storing transactions, and keeping them intact."""

import sqlite3
import threading

import pytest

from helpers import PROJECT, build_db, import_statement, rows_in, statement

import core.bootstrap
from core.bootstrap import ensure_database
from core.loader import initialise_schema

SAMPLE = (PROJECT / "bank_export_sample.csv").read_text(encoding="utf-8")

STORED = """
    SELECT t.transaction_date, t.amount, m.name, c.name
    FROM Transactions t JOIN Merchants m USING (merchant_id) JOIN Categories c USING (category_id)
    ORDER BY t.transaction_date, t.transaction_id
"""

# Known gap, left out on purpose: the category is stored per merchant, so a merchant's
# first transaction also decides the category of later ones, whatever their code says.


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "finance.db"
    ensure_database(str(path))
    return str(path)


def count(db_path, table="Transactions"):
    return rows_in(db_path, f"SELECT COUNT(*) FROM {table}")[0][0]


# ---- first start -----------------------------------------------------------------
def test_missing_database_is_built_from_the_sample(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path)) is True

    stored = rows_in(path, STORED)
    assert len(stored) == 13
    assert sum(amount for _, amount, _, _ in stored) == pytest.approx(2952.75)
    assert [(d, a, c) for d, a, _, c in stored] == [
        ("2025-01-02", -45.30, "Food & Drink"),
        ("2025-01-03", -9.99, "Subscriptions"),
        ("2025-01-04", -14.20, "Transport"),
        ("2025-01-05", -18.50, "Transport"),
        ("2025-01-06", -50.00, "Transfers"),
        ("2025-01-07", 3500.00, "Income"),
        ("2025-01-08", -23.10, "Health & Wellness"),
        ("2025-01-09", -15.98, "Subscriptions"),
        ("2025-01-10", -200.00, "Cash Withdrawals"),
        ("2025-01-11", -3.98, "Subscriptions"),
        ("2025-01-12", -145.00, "Utilities"),
        ("2025-01-15", -22.40, "Food & Drink"),
        ("2025-01-20", 1.20, "Income"),
    ]
    assert {"GRAB", "YOUTUBE PREMIUM", "FOOD PANDA"} <= {m for _, _, m, _ in stored}


def test_existing_database_is_never_rebuilt(db):
    import_statement(db, statement(("01/02/2025", "TEA", "1.00", "", "POS")))
    before = rows_in(db, STORED)
    assert ensure_database(db) is False
    assert rows_in(db, STORED) == before


def test_failed_first_build_leaves_nothing_behind(tmp_path):
    path = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Price\nTea,2\n", encoding="utf-8")

    with pytest.raises(ValueError):
        ensure_database(str(path), sample_csv=broken)
    assert [p.name for p in tmp_path.iterdir()] == ["broken.csv"]

    assert ensure_database(str(path)) is True  # the next start works
    assert count(path) == 13


def test_leftovers_of_an_interrupted_build_do_not_get_in(tmp_path):
    (tmp_path / "finance.building.db").write_bytes(b"half a database")
    path = tmp_path / "finance.db"
    assert ensure_database(str(path)) is True
    assert count(path) == 13


def test_two_visitors_at_the_first_start_build_it_once(tmp_path):
    path, results, start = tmp_path / "finance.db", [], threading.Barrier(6)

    def visit():
        start.wait()
        results.append(ensure_database(str(path)))

    threads = [threading.Thread(target=visit) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False] * 5 + [True]
    assert count(path) == 13


def test_database_is_built_without_the_codes_file(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path), codes_path=tmp_path / "missing.txt") is True
    assert count(path) == 13


# ---- importing again -------------------------------------------------------------
def test_importing_the_same_file_again_adds_nothing(db):
    before = rows_in(db, STORED)
    assert import_statement(db, SAMPLE) == (0, 13)
    assert rows_in(db, STORED) == before


def test_overlapping_statement_adds_only_the_new_rows(db):
    old = ("05/01/2025", "TEA", "1.50", "", "POS")
    new = ("06/01/2025", "BUN", "2.50", "", "POS")
    assert import_statement(db, statement(old)) == (1, 0)
    assert import_statement(db, statement(old, new)) == (1, 1)
    assert count(db) == 15


def test_same_file_with_other_date_and_amount_styles_is_still_a_duplicate(db):
    assert import_statement(db, statement(("05/02/2025", "RENT", "1,234.50", "", "POS"))) == (1, 0)
    assert import_statement(db, statement(("2025-02-05", "rent", "1234.5", "", "POS"))) == (0, 1)


def test_repeated_purchase_is_counted_not_dropped(db):
    kopi = ("05/02/2025", "KOPI", "1.50", "", "POS")
    assert import_statement(db, statement(kopi, kopi)) == (2, 0)
    assert import_statement(db, statement(kopi, kopi)) == (0, 2)
    assert import_statement(db, statement(kopi, kopi, kopi)) == (1, 2)


# ---- what is stored --------------------------------------------------------------
def test_known_codes_are_linked_and_unknown_codes_do_not_block_the_import(db):
    import_statement(
        db,
        statement(
            ("01/02/2025", "ONE", "1", "", "POS"),
            ("02/02/2025", "TWO", "1", "", "NO-SUCH-CODE"),
            ("03/02/2025", "THREE", "1", "", ""),
        ),
    )
    assert rows_in(
        db,
        "SELECT description, transaction_code FROM Transactions "
        "WHERE transaction_date >= '2025-02-01' ORDER BY transaction_date",
    ) == [("ONE", "POS"), ("TWO", None), ("THREE", None)]


@pytest.mark.parametrize("text", ["STUFF'D", "CAFÉ 🧋", "海底捞", "'); DROP TABLE TRANSACTIONS;--"])
def test_unusual_text_is_stored_as_written(db, text):
    import_statement(db, statement(("01/02/2025", text, "1", "", "POS")))
    assert rows_in(
        db, "SELECT description FROM Transactions WHERE transaction_date = '2025-02-01'"
    ) == [(text,)]
    assert count(db) == 14


def test_import_keeps_the_category_chosen_by_the_user(db):
    conn = sqlite3.connect(db)
    conn.execute(
        "UPDATE Merchants SET category_id = "
        "(SELECT category_id FROM Categories WHERE name = 'Entertainment') WHERE name = 'GRAB'"
    )
    conn.commit()
    conn.close()

    import_statement(db, statement(("01/02/2025", "GRAB* GPC-111111111111", "5", "", "")))
    grab = rows_in(
        db,
        "SELECT c.name, COUNT(*) FROM Transactions t JOIN Merchants m USING (merchant_id) "
        "JOIN Categories c USING (category_id) WHERE m.name = 'GRAB' GROUP BY c.name",
    )
    assert grab == [("Entertainment", 2)]


def test_each_merchant_and_category_is_stored_once(db):
    import_statement(
        db,
        statement(
            ("01/02/2025", "GRAB* GPC-111111111111", "5", "", ""),
            ("02/02/2025", "GRAB* GPC-222222222222", "6", "", ""),
        ),
    )
    assert count(db, "Merchants") == 13
    assert count(db, "Categories") == 20


def test_a_record_in_use_cannot_be_deleted_from_under_its_transactions(db):
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    for statement_ in ("DELETE FROM Merchants WHERE name = 'GRAB'",
                       "DELETE FROM Categories WHERE name = 'Transport'"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement_)
    conn.close()


# ---- databases from an earlier version -------------------------------------------
def test_applying_the_schema_again_keeps_all_data(db):
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO Budgets VALUES ('Transport', 120)")
    conn.commit()
    before = rows_in(db, STORED)

    initialise_schema(conn)  # every upload does this
    conn.commit()
    conn.close()

    assert rows_in(db, STORED) == before
    assert rows_in(db, "SELECT * FROM Budgets") == [("Transport", 120.0)]
    assert count(db, "Categories") == 20


def test_schema_adds_tables_that_an_older_database_lacks(db):
    conn = sqlite3.connect(db)
    conn.execute("DROP TABLE Budgets")
    conn.commit()
    initialise_schema(conn)
    conn.commit()
    conn.close()
    assert count(db, "Budgets") == 0
    assert count(db) == 13


def test_own_statement_can_replace_the_sample(tmp_path):
    path = build_db(tmp_path / "mine.db", statement(("05/01/2025", "TEA", "1.50", "", "POS")))
    assert rows_in(path, STORED) == [("2025-01-05", -1.5, "TEA", "Shopping")]


def test_sample_files_ship_with_the_app():
    assert core.bootstrap.SAMPLE_CSV.exists()
    assert core.bootstrap.CODES_TXT.exists()
