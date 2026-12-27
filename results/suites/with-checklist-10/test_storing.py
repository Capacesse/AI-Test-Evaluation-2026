"""Storing transactions in SQLite: duplicates, links, first start, older databases and the command line."""

import sqlite3
import subprocess
import sys
import threading

import pytest

from support import (
    PROJECT, TWO_MONTHS, add, build, connect, count, empty_database, into, out, query, statement,
)

from core.bootstrap import ensure_database
from core.loader import initialise_schema

SAMPLE = PROJECT / "bank_export_sample.csv"
COFFEE = out("05/03/2025", "KOPITIAM", "1.50", "POS")


@pytest.fixture
def db(tmp_path):
    """A database that already holds the two-month statement."""
    return build(tmp_path / "finance.db", TWO_MONTHS)


def everything(db):
    return {
        table: query(db, f"SELECT * FROM {table} ORDER BY 1")
        for table in ("Transactions", "Merchants", "Categories", "TransactionCodes", "Budgets")
    }


# ------------------------------------------------------------------- importing

def test_transactions_are_stored_as_they_were_read(tmp_path):
    db = build(tmp_path / "finance.db", statement(
        out("05/01/2025", "NETFLIX.COM SI SGP 05JAN 5264-7110-0000-0000", "1,015.98", "MST"),
        into("06/01/2025", "JOHN TAN", "20.00", "ICT"),
    ))
    stored = query(db, """SELECT transaction_date, amount, merchant, category, transaction_code, description
                          FROM v_transactions_full ORDER BY transaction_date""")
    assert stored == [
        ("2025-01-05", -1015.98, "NETFLIX.COM", "Subscriptions", "MST",
         "NETFLIX.COM SI SGP 05JAN 5264-7110-0000-0000"),
        ("2025-01-06", 20.00, "JOHN TAN", "Income", "ICT", "JOHN TAN"),
    ]


def test_importing_the_same_file_again_adds_nothing(db):
    before = everything(db)
    assert add(db, TWO_MONTHS) == (0, 11)
    assert everything(db) == before


def test_the_same_statement_in_another_layout_adds_nothing(db):
    assert add(db, statement(into("2025-01-25", " salary credit ", "2000", "IBG"))) == (0, 1)


def test_an_overlapping_statement_adds_only_what_is_new(db):
    assert add(db, statement(COFFEE)) == (1, 0)
    # The next export repeats the first coffee and has a second, identical one.
    assert add(db, statement(COFFEE, COFFEE, out("06/03/2025", "KOPITIAM", "1.50", "POS"))) == (2, 1)
    assert query(db, "SELECT COUNT(*) FROM Transactions WHERE description = 'KOPITIAM'") == [(3,)]


def test_an_unknown_code_does_not_stop_the_import(db):
    assert add(db, statement(out("05/03/2025", "SPOTIFY", "1.00", "NO SUCH CODE"))) == (1, 0)
    assert query(db, "SELECT transaction_code FROM Transactions WHERE transaction_date = '2025-03-05'") == [(None,)]


def test_a_merchant_is_stored_once(db):
    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name = 'FAIRPRICE'") == [(1,)]
    assert query(db, "SELECT COUNT(*) FROM v_transactions_full WHERE merchant = 'FAIRPRICE'") == [(2,)]


def test_a_new_statement_keeps_the_category_that_the_user_chose(db):
    with connect(db) as conn:
        conn.execute("""UPDATE Merchants SET category_id =
                        (SELECT category_id FROM Categories WHERE name = 'Donations') WHERE name = 'SPOTIFY'""")
    add(db, statement(out("06/03/2025", "SPOTIFY", "10.00", "MST")))
    assert query(db, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = 'SPOTIFY'") == [("Donations",)]


@pytest.mark.parametrize("name", [
    "'; DROP TABLE TRANSACTIONS; --", "DE'LONGHI", 'THE "BEST" SHOP', "CAFÉ 拉面 🧋", "100% _REAL_",
])
def test_any_text_is_stored_as_text(db, name):
    assert add(db, statement(out("05/03/2025", name, "1.00"))) == (1, 0)
    assert query(db, "SELECT merchant FROM v_transactions_full WHERE description = ?", name) == [(name,)]
    assert count(db) == 12


# ----------------------------------------------------------------- first start

def test_the_first_start_creates_the_demo_database(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    assert count(db) == len(SAMPLE.read_text().strip().splitlines()) - 1
    assert query(db, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = 'YOUTUBE PREMIUM'") == [
        ("Subscriptions",)
    ]
    assert query(db, "SELECT COUNT(*) FROM TransactionCodes")[0][0] > 700
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"]


def test_a_later_start_leaves_the_database_alone(db):
    before = everything(db)
    assert ensure_database(db) is False
    assert everything(db) == before


def test_a_failed_first_start_leaves_nothing_behind(tmp_path):
    db = tmp_path / "data" / "finance.db"
    db.parent.mkdir()
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Age\nAda,36\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert list(db.parent.iterdir()) == []
    assert ensure_database(str(db)) is True


def test_visitors_who_arrive_together_get_one_complete_database(tmp_path):
    db, built, seen = str(tmp_path / "finance.db"), [], []

    def visit():
        built.append(ensure_database(db))
        seen.append(count(db))

    visitors = [threading.Thread(target=visit) for _ in range(6)]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join()
    assert sorted(built) == [False] * 5 + [True]
    assert seen == [13] * 6


def test_the_app_starts_without_the_code_list(tmp_path):
    db = str(tmp_path / "finance.db")
    assert ensure_database(db, codes_path=tmp_path / "missing.txt") is True
    assert count(db) == 13


# ------------------------------------------------------------- older databases

def test_preparing_an_existing_database_keeps_everything(db):
    before = everything(db)
    with connect(db) as conn:
        initialise_schema(conn)
    assert everything(db) == before


def test_transactions_from_an_older_version_are_still_recognised(tmp_path):
    # Fingerprints that the app stored when this suite was written. If they are
    # calculated differently, everyone's next import adds all their rows again.
    db = empty_database(tmp_path / "finance.db")
    with connect(db) as conn:
        conn.execute("INSERT INTO Merchants (name, category_id) VALUES ('KOPITIAM', 1)")
        conn.executemany(
            "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash)"
            " VALUES (?, ?, ?, 1, ?)", [
                ("2025-03-05", -1.50, "KOPITIAM", "45e0e88ca87bae49"),
                ("2025-03-05", -1.50, "KOPITIAM", "672677b51740ed74"),
                ("2025-03-06", 2000.00, "SALARY CREDIT", "08ef49c2c1aaa3cb"),
            ])
    assert add(db, statement(COFFEE, COFFEE, into("06/03/2025", "SALARY CREDIT", "2,000.00", "IBG"))) == (0, 3)


@pytest.mark.parametrize("sql", [
    "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash) "
    "VALUES ('2025-01-01', 1, 'X', 999999, 'new')",
    "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash) "
    "SELECT transaction_date, amount, description, merchant_id, transaction_hash FROM Transactions LIMIT 1",
    "DELETE FROM Merchants WHERE name = 'SPOTIFY'",
    "DELETE FROM Categories WHERE name = 'Subscriptions'",
], ids=["no such merchant", "duplicate", "merchant in use", "category in use"])
def test_the_database_itself_refuses_broken_data(db, sql):
    with pytest.raises(sqlite3.IntegrityError):
        with connect(db) as conn:
            conn.execute(sql)


# ------------------------------------------------------------ the command line

def run_etl(tmp_path, content, *options):
    export = tmp_path / "export.csv"
    export.write_bytes(content)
    done = subprocess.run(
        [sys.executable, "etl.py", "--csv", str(export), "--db", str(tmp_path / "etl.db"), *options],
        cwd=PROJECT, capture_output=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


def test_the_command_line_loads_adds_and_resets(tmp_path):
    db = tmp_path / "etl.db"
    run_etl(tmp_path, TWO_MONTHS)
    assert count(db) == 11
    assert query(db, "SELECT DISTINCT category FROM v_transactions_full WHERE merchant = 'SPOTIFY'") == [("Subscriptions",)]
    run_etl(tmp_path, statement(COFFEE))
    assert count(db) == 12
    run_etl(tmp_path, statement(COFFEE), "--reset")
    assert count(db) == 1
