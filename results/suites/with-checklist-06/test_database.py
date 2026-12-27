"""Building the database and importing into it: core/bootstrap.py and core/loader.py."""

import io
import sqlite3
import threading

import pytest
from finance_helpers import (
    PROJECT,
    build_database,
    execute,
    import_rows,
    merchant_category,
    query,
    statement,
    stored_budgets,
    stored_transactions,
)

from core.bootstrap import ensure_database
from core.loader import initialise_schema

FEBRUARY = [
    ("05/02/2025", "FAIRPRICE FINEST", "1,020.50", "", "POS"),
    ("06/02/2025", "ACME PAYROLL", "", "3,000.00", "IBG"),
    ("07/02/2025", "UNHEARD OF", "7.25", "", ""),
]


@pytest.fixture
def db(tmp_path):
    return build_database(tmp_path / "finance.db", ("05/01/2025", "ACME", "10", "", "POS"))


def count(db, table="Transactions"):
    return query(db, f"SELECT COUNT(*) FROM {table}")[0][0]


# ------------------------------------------------------------ first database


def test_the_first_database_holds_the_sample_statement(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    rows = query(
        db,
        "SELECT t.transaction_date, t.amount, c.name FROM Transactions t "
        "JOIN Merchants USING (merchant_id) JOIN Categories c USING (category_id) "
        "ORDER BY t.transaction_date",
    )
    assert rows == [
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


def test_an_existing_database_is_never_rebuilt(db):
    before = stored_transactions(db)
    assert ensure_database(db) is False
    assert stored_transactions(db) == before


def test_a_failed_build_leaves_no_half_made_database(tmp_path):
    db = tmp_path / "finance.db"
    bad = tmp_path / "bad.csv"
    bad.write_text("Name,Age\nAnn,41\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=bad)
    assert not db.exists()
    # The next attempt starts clean.
    assert ensure_database(str(db)) is True
    assert count(db) == 13


def test_visitors_arriving_together_build_one_database(tmp_path):
    db = str(tmp_path / "finance.db")
    start, results = threading.Barrier(6), []

    def visit():
        start.wait()
        try:
            results.append(ensure_database(db))
        except Exception as error:
            results.append(error)

    threads = [threading.Thread(target=visit) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results, key=str) == [False] * 5 + [True]
    assert count(db) == 13


def test_a_database_can_be_built_without_the_code_list(tmp_path):
    db = str(tmp_path / "finance.db")
    assert ensure_database(db, codes_path=tmp_path / "missing.txt") is True
    assert count(db) == 13


def test_the_bank_code_list_is_loaded(db):
    assert count(db, "TransactionCodes") > 900
    names = dict(
        query(
            db,
            "SELECT code, c.name FROM TransactionCodes JOIN Categories c USING (category_id)",
        )
    )
    assert names["AIA"] == "Insurance"
    assert names["INT"] == "Income"
    assert names["POS"] == "Shopping"
    # Codes listed together, such as "DCR / DCRT", are stored one by one.
    assert "DCR" in names and "DCRT" in names


# ----------------------------------------------------------------- importing


def test_imported_rows_are_stored_exactly(db):
    assert import_rows(db, *FEBRUARY) == (3, 0)
    assert stored_transactions(db) == [
        ("2025-01-05", -10.0, "ACME"),
        ("2025-02-05", -1020.50, "FAIRPRICE FINEST"),
        ("2025-02-06", 3000.0, "ACME PAYROLL"),
        ("2025-02-07", -7.25, "UNHEARD OF"),
    ]
    assert merchant_category(db, "FAIRPRICE") == "Food & Drink"
    assert merchant_category(db, "UNHEARD OF") == "Uncategorised"


def test_importing_the_same_statement_again_adds_nothing(db):
    import_rows(db, *FEBRUARY)
    before = stored_transactions(db)
    assert import_rows(db, *FEBRUARY) == (0, 3)
    assert stored_transactions(db) == before


def test_the_same_transactions_written_differently_add_nothing(db):
    import_rows(db, *FEBRUARY)
    assert import_rows(
        db,
        ("2025-02-07", "unheard of", "7.250", "", ""),
        ("2025/02/05", " Fairprice Finest ", "1020.5", "", "POS"),
    ) == (0, 2)


def test_two_equal_purchases_on_one_day_are_both_kept(db):
    kopi = ("05/02/2025", "KOPI", "1.50", "", "POS")
    assert import_rows(db, kopi, kopi) == (2, 0)
    assert import_rows(db, kopi, kopi) == (0, 2)
    # A later export of the same day holds one more.
    assert import_rows(db, kopi, kopi, kopi) == (1, 2)
    assert stored_transactions(db)[1:] == [("2025-02-05", -1.5, "KOPI")] * 3


def test_an_overlapping_statement_adds_only_the_new_rows(db):
    import_rows(db, *FEBRUARY)
    assert import_rows(db, *FEBRUARY[1:], ("08/02/2025", "NEW", "1", "", "POS")) == (1, 2)


def test_a_code_the_bank_list_does_not_have_does_not_stop_the_import(db):
    assert import_rows(db, ("05/02/2025", "ODD", "1", "", "NOSUCHCODE")) == (1, 0)
    assert import_rows(db, ("06/02/2025", "USUAL", "1", "", "POS")) == (1, 0)
    codes = dict(query(db, "SELECT description, transaction_code FROM Transactions"))
    assert codes["USUAL"] == "POS"
    assert query(db, "PRAGMA foreign_key_check") == []


def test_one_merchant_is_stored_once(db):
    import_rows(
        db,
        ("05/02/2025", "GRAB* GPC-111111111111 SI SGP 05FEB 5264-7110-0000-0000", "5", "", ""),
        ("06/02/2025", "GRAB* GPC-222222222222 SI SGP 06FEB 5264-7110-0000-0000", "6", "", ""),
    )
    assert query(db, "SELECT COUNT(*) FROM Merchants WHERE name LIKE 'GRAB%'") == [(1,)]


def test_a_category_chosen_by_the_user_survives_the_next_import(db):
    execute(
        db,
        "UPDATE Merchants SET category_id = (SELECT category_id FROM Categories "
        "WHERE name = 'Education') WHERE name = 'ACME'",
    )
    assert import_rows(db, ("05/02/2025", "ACME", "20", "", "POS")) == (1, 0)
    assert merchant_category(db, "ACME") == "Education"


def test_database_commands_in_a_statement_are_only_text(db):
    nasty = "X'); DROP TABLE TRANSACTIONS;--"
    assert import_rows(db, ("05/02/2025", nasty, "1", "", nasty)) == (1, 0)
    assert ("2025-02-05", -1.0, nasty) in stored_transactions(db)
    assert query(db, "PRAGMA integrity_check") == [("ok",)]


def test_a_long_statement_is_imported_in_full(db):
    rows = [
        (f"{1 + i % 28:02d}/{1 + i // 28 % 12:02d}/2024", f"SHOP {i:04d}", f"{i + 1}.25", "", "POS")
        for i in range(1200)
    ]
    assert import_rows(db, *rows) == (1200, 0)
    assert count(db) == 1201
    total = query(db, "SELECT SUM(amount) FROM Transactions WHERE description LIKE 'SHOP%'")
    assert total[0][0] == pytest.approx(-(1200 * 1201 / 2 + 1200 * 0.25))


# --------------------------------------------- the import used by the upload box


def ingest(db, *rows):
    from dashboard.filters import _ingest_upload

    return _ingest_upload(io.BytesIO(statement(*rows).encode("utf-8")), db)


def test_an_upload_reports_added_skipped_and_unreadable_rows(db):
    assert ingest(db, *FEBRUARY, ("oops", "BAD", "1", "", "")) == (3, 0, [5])
    assert ingest(db, *FEBRUARY, ("08/02/2025", "NEW", "1", "", "")) == (1, 3, [])


def test_an_upload_that_fails_halfway_saves_none_of_its_rows(db):
    execute(
        db,
        "CREATE TRIGGER fail BEFORE INSERT ON Transactions WHEN NEW.description = 'BREAKS' "
        "BEGIN SELECT RAISE(ABORT, 'disk full'); END;",
    )
    with pytest.raises(sqlite3.Error):
        ingest(db, *FEBRUARY, ("08/02/2025", "BREAKS", "1", "", ""))
    assert stored_transactions(db) == [("2025-01-05", -10.0, "ACME")]
    assert query(db, "SELECT name FROM Merchants") == [("ACME",)]
    # The same file works once the cause is gone.
    execute(db, "DROP TRIGGER fail")
    assert ingest(db, *FEBRUARY, ("08/02/2025", "BREAKS", "1", "", ""))[:2] == (4, 0)


def test_an_upload_leaves_budgets_and_categories_alone(db):
    execute(db, "INSERT INTO Budgets VALUES ('Shopping', 250.0)")
    execute(
        db,
        "UPDATE Merchants SET category_id = (SELECT category_id FROM Categories "
        "WHERE name = 'Education')",
    )
    ingest(db, *FEBRUARY)
    assert stored_budgets(db) == {"Shopping": 250.0}
    assert merchant_category(db, "ACME") == "Education"


def test_an_upload_works_on_a_database_from_before_budgets_existed(db):
    execute(db, "DROP TABLE Budgets")
    assert ingest(db, *FEBRUARY)[:2] == (3, 0)
    assert count(db, "Budgets") == 0


def test_applying_the_schema_again_changes_nothing(db):
    before = query(db, "SELECT type, name, sql FROM sqlite_master ORDER BY name")
    categories = query(db, "SELECT * FROM Categories")
    conn = sqlite3.connect(db)
    initialise_schema(conn)
    conn.close()
    assert query(db, "SELECT type, name, sql FROM sqlite_master ORDER BY name") == before
    assert query(db, "SELECT * FROM Categories") == categories
    assert len({name for _, name in categories}) == len(categories)


def test_the_database_refuses_loose_ends(db):
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM Merchants")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM Categories WHERE name = 'Shopping'")
    conn.close()


def test_the_sample_statement_is_part_of_the_project():
    assert (PROJECT / "bank_export_sample.csv").is_file()
    assert (PROJECT / "DBS Transaction Codes & Descriptions.txt").is_file()
