"""Storing transactions: core/loader.py, core/schema.sql and the bank's code list."""

import sqlite3

import pytest

from helpers import (
    CODES_FILE, SAMPLE_FILE, categories_of, connect, create_database, import_statement, query, statement, stored,
)
from core.loader import build_code_cache, initialise_schema
from transaction_codes_loader import parse_codes_file, seed_transaction_codes

CARD = "5264-7110-0000-0000"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "finance.db"
    create_database(path)
    return path


# Importing -----------------------------------------------------------------------

def test_a_statement_is_stored_as_written(db):
    assert import_statement(db, statement(
        ("05/01/2025", "O'BRIEN'S CAFÉ 🍜", "1,234.50", "", "POS"),
        ("06/01/2025", "REFUND 100% \"OK\"", "", "20.05", ""),
    )) == (2, 0)
    assert stored(db) == [
        ("2025-01-05", -1234.50, "O'BRIEN'S CAFÉ 🍜"),
        ("2025-01-06", 20.05, "REFUND 100% \"OK\""),
    ]


def test_importing_the_same_file_again_adds_nothing(db):
    content = SAMPLE_FILE.read_bytes()
    assert import_statement(db, content) == (13, 0)
    before = stored(db)
    assert import_statement(db, content) == (0, 13)
    assert stored(db) == before


def test_equal_transactions_in_one_file_are_all_kept_once(db):
    two_coffees = statement(*[("05/01/2025", "KOPI", "1.20", "", "POS")] * 2)
    assert import_statement(db, two_coffees) == (2, 0)
    assert import_statement(db, two_coffees) == (0, 2)
    assert len(stored(db)) == 2


def test_overlapping_statements_add_only_the_new_transactions(db):
    rows = [(f"{day:02}/01/2025", f"SHOP {day}", "5", "", "POS") for day in range(1, 16)]
    assert import_statement(db, statement(*rows[:10])) == (10, 0)
    assert import_statement(db, statement(*rows[4:])) == (5, 6)
    assert len(stored(db)) == 15


def test_a_statement_exported_in_another_order_or_date_style_is_recognised(db):
    import_statement(db, statement(
        ("05/01/2025", "KOPI", "1.20", "", "POS"), ("05/01/2025", "KOPI", "1.30", "", "POS"),
    ))
    assert import_statement(db, statement(
        ("2025-01-05", "KOPI", "1.30", "", "POS"), ("2025-01-05", "KOPI", "1.20", "", "POS"),
    )) == (0, 2)


def test_statements_stored_by_an_earlier_version_are_still_recognised(db):
    """The ids below were made in December 2026. If this fails, people who import an old
    statement again get every transaction twice, so existing databases need a migration."""
    conn = connect(db)
    conn.execute("INSERT INTO Merchants (merchant_id, name, category_id) VALUES (1, 'KOPI', 1)")
    conn.executemany(
        "INSERT INTO Transactions (transaction_date, amount, description, merchant_id, transaction_hash) "
        "VALUES (?, ?, ?, 1, ?)",
        OLD_ROWS,
    )
    conn.commit()
    conn.close()
    assert import_statement(db, statement(
        ("05/01/2025", "KOPI", "1.20", "", "POS"),
        ("05/01/2025", "KOPI", "1.20", "", "POS"),
        ("06/01/2025", "KOPI", "", "1,000.00", "POS"),
    )) == (0, 3)


OLD_ROWS = [
    ("2025-01-05", -1.2, "KOPI", "cec1ed3d7ec3073a"),
    ("2025-01-05", -1.2, "KOPI", "2a345989c67fee2e"),
    ("2025-01-06", 1000.0, "KOPI", "55ad8b23b0fb9c12"),
]


def test_a_code_the_bank_does_not_list_does_not_stop_the_import(db):
    assert import_statement(db, statement(
        ("05/01/2025", "KOPI", "1", "", "NOSUCHCODE"),
        ("05/01/2025", "TEH", "1", "", ""),
        ("05/01/2025", "MILO", "1", "", "POS"),
    )) == (3, 0)
    assert query(db, "SELECT transaction_code FROM Transactions ORDER BY transaction_id") == [
        (None,), (None,), ("POS",),
    ]


def test_database_commands_in_a_description_are_only_text(db):
    text = "X'); DROP TABLE TRANSACTIONS;--"
    import_statement(db, statement(("05/01/2025", text, "1", "", "POS")))
    assert stored(db) == [("2025-01-05", -1.0, text)]


# Merchants and categories ------------------------------------------------------------

def test_the_sample_statement_is_categorised(db):
    import_statement(db, SAMPLE_FILE.read_bytes())
    found = categories_of(db)
    assert len(found) == 13
    assert {name: found[name] for name in (
        "FAIRPRICE", "GRAB", "SALARY CREDIT JAN 2025", "WATSONS", "NETFLIX.COM", "ATM CASH WITHDRAWAL",
        "YOUTUBE PREMIUM", "SINGAPORE POWER SERVICES", "FOOD PANDA", "INTEREST CREDIT",
    )} == {
        "FAIRPRICE": "Food & Drink",
        "GRAB": "Transport",
        "SALARY CREDIT JAN 2025": "Income",
        "WATSONS": "Health & Wellness",
        "NETFLIX.COM": "Subscriptions",
        "ATM CASH WITHDRAWAL": "Cash Withdrawals",
        "YOUTUBE PREMIUM": "Subscriptions",
        "SINGAPORE POWER SERVICES": "Utilities",
        "FOOD PANDA": "Food & Drink",
        "INTEREST CREDIT": "Income",
    }


def test_one_merchant_is_stored_once(db):
    import_statement(db, statement(
        ("25/03/2025", f"GRAB* GPC-111111111111 SI SGP 25MAR {CARD}", "5", "", ""),
        ("26/03/2025", f"GRAB* GPC-222222222222 SI SGP 26MAR {CARD}", "6", "", ""),
    ))
    assert query(db, "SELECT name, COUNT(*) FROM Merchants JOIN Transactions USING (merchant_id) GROUP BY name") == [
        ("GRAB", 2),
    ]


# The schema ----------------------------------------------------------------------------

def test_setting_up_the_tables_again_keeps_the_data(db):
    import_statement(db, SAMPLE_FILE.read_bytes())
    conn = connect(db)
    conn.execute("INSERT INTO Budgets VALUES ('Transport', 80)")
    conn.commit()
    names = conn.execute("SELECT COUNT(*) FROM Categories").fetchone()[0]
    initialise_schema(conn)
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM Categories").fetchone()[0] == names
    assert conn.execute("SELECT * FROM Budgets").fetchall()[0]["monthly_limit"] == 80
    conn.close()
    assert len(stored(db)) == 13


def test_a_category_or_merchant_in_use_cannot_be_deleted(db):
    import_statement(db, statement(("05/01/2025", "SPOTIFY", "1", "", "")))
    conn = connect(db)
    for sql in ("DELETE FROM Merchants", "DELETE FROM Categories WHERE name = 'Subscriptions'"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)
    conn.close()


# The bank's code list --------------------------------------------------------------------

def test_the_code_list_is_read_in_pairs(tmp_path):
    path = tmp_path / "codes.txt"
    path.write_text("Transaction Codes/Descriptions\nExplanation\n\nAIA\nBill Payment to AIA\n\nACO / ACOE\nOrder\n",
                    encoding="utf-8")
    assert parse_codes_file(str(path)) == {"AIA": "Bill Payment to AIA", "ACO": "Order", "ACOE": "Order"}


def test_the_bank_code_list_is_loaded_once(db):
    conn = connect(db)
    codes = parse_codes_file(str(CODES_FILE))
    assert len(codes) > 900
    count = conn.execute("SELECT COUNT(*) FROM TransactionCodes").fetchone()[0]
    seed_transaction_codes(conn, codes)
    assert conn.execute("SELECT COUNT(*) FROM TransactionCodes").fetchone()[0] == count
    cache = build_code_cache(conn)
    conn.close()
    assert {c: cache[c] for c in ("AIA", "POS", "AWL", "PAY", "INV")} == {
        "AIA": "Insurance", "POS": "Shopping", "AWL": "Transfers", "PAY": "Income", "INV": "Investments",
    }
