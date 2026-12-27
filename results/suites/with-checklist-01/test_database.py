"""The database: first run, duplicates, failed imports, older databases, backups and the command line."""

import csv
import os
import shutil
import sqlite3
import subprocess
import sys
import threading

import pytest

from helpers import (
    CODES_TXT,
    DBS_HEADING,
    PROJECT,
    SAMPLE_CSV,
    build_database,
    count_transactions,
    import_rows,
    merchant_category,
    query,
    statement,
)

from core.bootstrap import ensure_database
from core.loader import initialise_schema

FIRST = "05/01/2025,KOPI SHOP,1.50,,POS"


def everything(db) -> dict[str, list[tuple]]:
    return {
        table: query(db, f"SELECT * FROM {table} ORDER BY 1")
        for table in ("Categories", "TransactionCodes", "Merchants", "Transactions", "Budgets")
    }


def files(folder) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


# ── First run ────────────────────────────────────────────────────────────────

def test_the_first_run_loads_every_sample_transaction(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True

    with open(SAMPLE_CSV, encoding="utf-8-sig", newline="") as f:
        sample = list(csv.DictReader(f))
    expected = sum(float(r["Deposit Amount"] or 0) - float(r["Withdrawal Amount"] or 0) for r in sample)
    [(rows, total)] = query(db, "SELECT COUNT(*), SUM(amount) FROM Transactions")
    assert rows == len(sample) > 0
    assert total == pytest.approx(expected)
    assert files(tmp_path) == ["finance.db"]


def test_an_existing_database_is_never_rebuilt(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST)
    before = everything(db)
    assert ensure_database(db) is False
    assert everything(db) == before


def test_a_failed_first_run_leaves_nothing_behind_and_can_be_repeated(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b"not,a,statement\n1,2,3\n")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert files(tmp_path) == ["broken.csv"]

    assert ensure_database(str(db)) is True
    assert count_transactions(db) > 0


def test_the_first_run_works_without_the_code_list(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db), codes_path=tmp_path / "missing.txt") is True
    assert count_transactions(db) > 0
    assert merchant_category(db, "ATM CASH WITHDRAWAL") == "Cash Withdrawals"


def test_visitors_arriving_together_build_one_database(tmp_path):
    db = tmp_path / "finance.db"
    start, results, errors = threading.Barrier(6), [], []

    def visit():
        try:
            start.wait(timeout=10)
            results.append(ensure_database(str(db)))
        except Exception as e:
            errors.append(e)

    visitors = [threading.Thread(target=visit) for _ in range(6)]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join(timeout=60)
    assert errors == []
    assert sorted(results) == [False] * 5 + [True]
    assert files(tmp_path) == ["finance.db"]


# ── Duplicates ───────────────────────────────────────────────────────────────

def test_importing_the_same_statement_again_adds_nothing(tmp_path):
    rows = [FIRST, "06/01/2025,SALARY,,3000.00,IBG", "06/01/2025,NO CODE,2.00,,"]
    db = build_database(tmp_path / "finance.db", *rows)
    before = everything(db)
    assert import_rows(db, *rows) == (0, 3)
    assert everything(db) == before


def test_an_overlapping_statement_adds_only_what_is_new(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST, "06/01/2025,LUNCH,5.00,,POS")
    assert import_rows(db, "06/01/2025,LUNCH,5.00,,POS", "07/01/2025,DINNER,9.00,,POS") == (1, 1)
    assert query(db, "SELECT description FROM Transactions ORDER BY transaction_date") == [
        ("KOPI SHOP",), ("LUNCH",), ("DINNER",)
    ]


def test_two_equal_purchases_are_both_kept_and_stay_two(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST, FIRST)
    assert count_transactions(db) == 2
    assert import_rows(db, FIRST, FIRST) == (0, 2)
    assert import_rows(db, FIRST, FIRST, FIRST) == (1, 2)


def test_the_database_itself_refuses_duplicates(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST)
    conn = sqlite3.connect(db)
    for copy_a_row in (
        "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash) "
        "SELECT transaction_date, amount, description, merchant_id, transaction_hash FROM Transactions",
        "INSERT INTO Merchants (name, category_id) SELECT name, category_id FROM Merchants",
        "INSERT INTO Categories (name) SELECT name FROM Categories",
    ):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(copy_a_row)
    conn.close()


# ── What is stored ───────────────────────────────────────────────────────────

def test_a_transaction_is_stored_as_written_on_the_statement(tmp_path):
    db = build_database(tmp_path / "finance.db", '05/01/2025,"Kopi Shop SI SGP 05JAN 5264","1,234.50",,pos')
    assert query(
        db,
        "SELECT transaction_date, amount, description, transaction_code, merchant, category "
        "FROM v_transactions_full",
    ) == [("2025-01-05", -1234.5, "KOPI SHOP SI SGP 05JAN 5264", "POS", "KOPI SHOP", "Shopping")]


def test_an_unknown_bank_code_does_not_stop_the_import(tmp_path):
    db = build_database(tmp_path / "finance.db", "05/01/2025,KOPI,1.50,,NOT-A-CODE", FIRST)
    assert query(db, "SELECT description, transaction_code FROM Transactions ORDER BY description") == [
        ("KOPI", None), ("KOPI SHOP", "POS")
    ]


def test_one_merchant_is_stored_once_across_imports(tmp_path):
    db = build_database(tmp_path / "finance.db", "05/01/2025,GRAB* GPC-01,1.00,,", "06/01/2025,GRAB* GPC-02,2.00,,")
    import_rows(db, "07/01/2025,GRAB* GPC-03,3.00,,")
    assert query(db, "SELECT name FROM Merchants") == [("GRAB",)]
    assert count_transactions(db) == 3


def test_commands_in_a_description_are_only_text(tmp_path):
    text = "X'); DROP TABLE Transactions;--"
    db = build_database(tmp_path / "finance.db", FIRST, f'06/01/2025,"{text}",1.00,,')
    assert query(db, "SELECT description FROM Transactions ORDER BY transaction_date") == [
        ("KOPI SHOP",), (text.upper(),)
    ]


def test_linked_records_cannot_be_broken(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    for removal in ("DELETE FROM Merchants", "DELETE FROM Categories WHERE name = 'Shopping'"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(removal)
    conn.execute("DELETE FROM TransactionCodes WHERE code = 'POS'")
    assert conn.execute("SELECT description, transaction_code FROM Transactions").fetchall() == [("KOPI SHOP", None)]
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    conn.close()


def test_preparing_the_tables_again_keeps_everything(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO Budgets VALUES ('Transport', 100.0)")
    conn.commit()
    before = everything(db)
    initialise_schema(conn)
    conn.close()
    assert everything(db) == before


# ── Older databases and backups ──────────────────────────────────────────────

# A database as an earlier version of the app wrote it: before budgets existed, with
# the transaction fingerprints of that time. If a change to the app alters how a
# fingerprint is made, importing an old statement again would double every transaction.
OLD_DATABASE = """
CREATE TABLE Categories (category_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
INSERT INTO Categories VALUES (1, 'Food & Drink'), (2, 'Income'), (3, 'Uncategorised'), (4, 'Education');
CREATE TABLE TransactionCodes (
    code TEXT PRIMARY KEY, description TEXT NOT NULL,
    category_id INTEGER NOT NULL REFERENCES Categories(category_id));
INSERT INTO TransactionCodes VALUES ('POS', 'Point-of-Sale', 3), ('IBG', 'GIRO', 2);
CREATE TABLE Merchants (
    merchant_id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
    category_id INTEGER NOT NULL REFERENCES Categories(category_id));
INSERT INTO Merchants VALUES (1, 'FAIRPRICE BISHAN', 1), (2, 'KOPI', 4), (3, 'SALARY', 2);
CREATE TABLE Transactions (
    transaction_id INTEGER PRIMARY KEY, transaction_date TEXT NOT NULL, amount REAL NOT NULL,
    description TEXT NOT NULL, merchant_id INTEGER NOT NULL REFERENCES Merchants(merchant_id),
    transaction_code TEXT REFERENCES TransactionCodes(code), transaction_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT '2025-02-01T00:00:00');
INSERT INTO Transactions
    (transaction_date, amount, description, merchant_id, transaction_code, transaction_hash) VALUES
    ('2025-01-05', -40.0, 'FAIRPRICE BISHAN', 1, 'POS', '3b669efb761359ab'),
    ('2025-01-06', -1.5, 'KOPI', 2, NULL, 'b6a6ed5ae920563e'),
    ('2025-01-06', -1.5, 'KOPI', 2, NULL, '80ca9fbfc4a67c67'),
    ('2025-01-07', 3000.0, 'SALARY', 3, 'IBG', '0d51e9eb9def0880');
"""
OLD_STATEMENT = [
    "05/01/2025,FAIRPRICE BISHAN,40.00,,POS", "06/01/2025,KOPI,1.50,,", "06/01/2025,KOPI,1.50,,",
    "07/01/2025,SALARY,,3000.00,IBG",
]


@pytest.fixture
def old_db(tmp_path) -> str:
    db = str(tmp_path / "old.db")
    conn = sqlite3.connect(db)
    conn.executescript(OLD_DATABASE)
    conn.close()
    return db


def test_a_database_from_an_earlier_version_still_recognises_its_transactions(old_db):
    assert import_rows(old_db, *OLD_STATEMENT, "08/01/2025,KOPI,2.00,,") == (1, 4)
    assert merchant_category(old_db, "KOPI") == "Education"


def test_a_database_from_before_budgets_can_be_read_and_given_budgets(old_db):
    from dashboard import data

    assert data.load_budgets(old_db).empty
    assert len(data.load_all_transactions(old_db)) == 4
    data.save_budgets(old_db, data.add_missing_budget_rows(data.load_budgets(old_db), ["Education"]))
    assert data.load_budgets(old_db).values.tolist() == [["Education", 0.0]]


def test_a_copy_of_the_database_file_is_a_full_backup(tmp_path):
    db = build_database(tmp_path / "finance.db", FIRST)
    import_rows(db, "06/01/2025,LUNCH,5.00,,POS")
    expected = everything(db)
    (tmp_path / "restored").mkdir()
    restored = shutil.copy(db, tmp_path / "restored" / "finance.db")
    assert everything(restored) == expected
    assert import_rows(restored, FIRST, "06/01/2025,LUNCH,5.00,,POS") == (0, 2)


# ── The command line ─────────────────────────────────────────────────────────

def run_etl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "etl.py", *map(str, args)],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


@pytest.fixture
def csv_file(tmp_path):
    path = tmp_path / "statement.csv"
    path.write_bytes(statement(FIRST, "06/01/2025,SPOTIFY,9.99,,MST", "07/01/2025,SALARY,,3000.00,IBG"))
    return path


def test_command_line_import_can_be_repeated(tmp_path, csv_file):
    db = tmp_path / "cli.db"
    first = run_etl("--csv", csv_file, "--db", db, "--codes", CODES_TXT)
    assert first.returncode == 0, first.stderr
    assert "Subscriptions" in first.stdout and "3000.00" in first.stdout
    before = everything(db)
    assert len(before["Transactions"]) == 3

    again = run_etl("--csv", csv_file, "--db", db)
    assert again.returncode == 0, again.stderr
    assert everything(db) == before


def test_command_line_reset_starts_again(tmp_path, csv_file):
    db = build_database(tmp_path / "cli.db", "01/01/2020,FORGOTTEN,1.00,,POS")
    result = run_etl("--csv", csv_file, "--db", db, "--reset")
    assert result.returncode == 0, result.stderr
    assert query(db, "SELECT description FROM Transactions ORDER BY 1") == [("KOPI SHOP",), ("SALARY",), ("SPOTIFY",)]


def test_command_line_reports_an_unusable_file(tmp_path):
    db = build_database(tmp_path / "cli.db", FIRST)
    before = everything(db)
    wrong = tmp_path / "wrong.csv"
    wrong.write_text("Name,Phone\nAda,123\n", encoding="utf-8")
    result = run_etl("--csv", wrong, "--db", db)
    assert result.returncode != 0
    assert "Unsupported CSV format" in result.stderr
    assert everything(db) == before


def test_command_line_import_that_fails_halfway_adds_nothing(tmp_path, csv_file):
    db = build_database(tmp_path / "cli.db", FIRST)
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TRIGGER disk_full BEFORE INSERT ON Transactions WHEN NEW.description = 'SALARY' "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END"
    )
    conn.commit()
    conn.close()
    before = everything(db)
    assert run_etl("--csv", csv_file, "--db", db).returncode != 0
    assert everything(db) == before


def test_the_sample_statement_has_the_documented_columns():
    assert SAMPLE_CSV.read_text(encoding="utf-8-sig").splitlines()[0] == DBS_HEADING
