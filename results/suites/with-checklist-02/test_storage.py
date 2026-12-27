"""Saving to SQLite: nothing is stored twice, lost, or left half done."""

import os
import subprocess
import sys
import threading

import pytest
from support import (
    BOOK, CODES_FILE, PROJECT, SAMPLE_CSV, connect, import_statement, merchant_categories,
    new_database, query, statement, stored,
)

from core.bootstrap import ensure_database
from core.loader import initialise_schema


def count(db) -> int:
    return query(db, "SELECT COUNT(*) FROM Transactions")[0][0]


# Importing

def test_an_import_saves_every_row(tmp_path):
    db = new_database(tmp_path / "finance.db")
    assert import_statement(db, statement(*BOOK)) == (len(BOOK), 0)
    assert [(date, amount) for date, amount, _, _ in stored(db)] == [
        ("2025-01-05", -40.0), ("2025-01-05", -10.0), ("2025-01-20", 3000.0), ("2025-01-21", -25.0),
        ("2025-01-22", -100.0), ("2025-01-23", -30.0), ("2025-02-05", -60.0), ("2025-02-10", -9.9),
        ("2025-02-11", 15.0), ("2025-03-05", -7.1),
    ]


def test_the_original_description_and_code_are_saved(tmp_path):
    text = "GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000"
    db = new_database(tmp_path / "finance.db", statement(
        ("05/01/2025", text, "10.00", "", "POS"), ("06/01/2025", "O'BRIEN CAFÉ 😀", "1.00", "", "NOSUCHCODE"),
    ))
    assert query(db, "SELECT description, transaction_code FROM Transactions ORDER BY transaction_date") == [
        (text, "POS"), ("O'BRIEN CAFÉ 😀", None),
    ]


def test_importing_the_same_file_again_adds_nothing(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(*BOOK))
    before = stored(db)
    assert import_statement(db, statement(*BOOK)) == (0, len(BOOK))
    assert stored(db) == before


def test_a_later_statement_that_overlaps_adds_only_the_new_rows(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(*BOOK[:6]))
    assert import_statement(db, statement(*BOOK[3:])) == (4, 3)
    assert sorted(stored(db)) == sorted(stored(new_database(tmp_path / "other.db", statement(*BOOK))))


def test_the_same_transactions_written_another_way_are_not_added_again(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        ("05/01/2025", "KOPITIAM", "1,234.50", "", "POS"), ("06/01/2025", "SHOP", "2.00", "", "POS"),
    ))
    assert import_statement(db, statement(
        ("2025-01-06", "shop ", "2", "", "POS"), ("2025/01/05", "Kopitiam", "1234.50", "0.00", "POS"),
    )) == (0, 2)
    assert count(db) == 2


def test_two_equal_purchases_on_one_day_are_both_kept(tmp_path):
    ride = ("05/01/2025", "BUS RIDE", "1.20", "", "POS")
    db = new_database(tmp_path / "finance.db")
    assert import_statement(db, statement(ride, ride)) == (2, 0)
    assert import_statement(db, statement(ride, ride)) == (0, 2)
    assert import_statement(db, statement(ride, ride, ride)) == (1, 2)
    assert count(db) == 3


@pytest.mark.parametrize("other", [
    ("06/01/2025", "KOPITIAM", "4.50", "", "POS"),
    ("05/01/2025", "KOPITIAM", "4.49", "", "POS"),
    ("05/01/2025", "KOPITIAM", "", "4.50", "POS"),
    ("05/01/2025", "KOPITIAM 2", "4.50", "", "POS"),
], ids=["date", "amount", "direction", "description"])
def test_transactions_that_differ_in_one_thing_are_both_kept(tmp_path, other):
    db = new_database(tmp_path / "finance.db", statement(("05/01/2025", "KOPITIAM", "4.50", "", "POS")))
    assert import_statement(db, statement(other)) == (1, 0)


def test_a_category_chosen_by_the_user_survives_later_imports(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(*BOOK))
    conn = connect(db)
    conn.execute(
        "UPDATE Merchants SET category_id = (SELECT category_id FROM Categories WHERE name = 'Education') "
        "WHERE name = 'FAIRPRICE'"
    )
    conn.commit()
    conn.close()
    import_statement(db, statement(*BOOK, ("01/04/2025", "FAIRPRICE", "8.00", "", "POS")))
    assert merchant_categories(db)["FAIRPRICE"] == "Education"
    assert merchant_categories(db)["SPOTIFY"] == "Subscriptions"


def test_text_that_looks_like_sql_is_only_text(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(
        ("05/01/2025", "X'); DROP TABLE TRANSACTIONS;--", "1.00", "", "POS"), ("06/01/2025", "KOPITIAM", "2.00", "", "POS"),
    ))
    assert count(db) == 2


def test_applying_the_schema_again_keeps_the_data(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(*BOOK))
    before = stored(db), query(db, "SELECT * FROM Categories")
    conn = connect(db)
    conn.execute("INSERT INTO Budgets VALUES ('Transport', 80)")
    conn.commit()
    initialise_schema(conn)
    conn.close()
    assert (stored(db), query(db, "SELECT * FROM Categories")) == before
    assert query(db, "SELECT * FROM Budgets") == [("Transport", 80.0)]


# The first start

def test_the_first_start_builds_a_database_from_the_sample(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    assert [(date, amount, category) for date, amount, _, category in stored(db)] == [
        ("2025-01-02", -45.3, "Food & Drink"), ("2025-01-03", -9.99, "Subscriptions"),
        ("2025-01-04", -14.2, "Transport"), ("2025-01-05", -18.5, "Transport"),
        ("2025-01-06", -50.0, "Transfers"), ("2025-01-07", 3500.0, "Income"),
        ("2025-01-08", -23.1, "Health & Wellness"), ("2025-01-09", -15.98, "Subscriptions"),
        ("2025-01-10", -200.0, "Cash Withdrawals"), ("2025-01-11", -3.98, "Subscriptions"),
        ("2025-01-12", -145.0, "Utilities"), ("2025-01-15", -22.4, "Food & Drink"),
        ("2025-01-20", 1.2, "Income"),
    ]
    assert query(db, "SELECT COUNT(*) FROM TransactionCodes")[0][0] > 900


def test_the_sample_can_be_uploaded_without_adding_anything(tmp_path):
    db = tmp_path / "finance.db"
    ensure_database(str(db))
    assert import_statement(db, SAMPLE_CSV.read_bytes()) == (0, 13)


def test_an_existing_database_is_never_replaced(tmp_path):
    db = new_database(tmp_path / "finance.db", statement(*BOOK))
    before = stored(db)
    assert ensure_database(db) is False
    assert stored(db) == before


def test_a_failed_first_start_leaves_nothing_behind(tmp_path):
    broken = tmp_path / "broken.csv"
    broken.write_text("Name,Age\nBob,3\n", encoding="utf-8")
    folder = tmp_path / "data"
    folder.mkdir()
    with pytest.raises(ValueError):
        ensure_database(str(folder / "finance.db"), sample_csv=broken)
    assert list(folder.iterdir()) == []
    assert ensure_database(str(folder / "finance.db")) is True
    assert count(folder / "finance.db") == 13


def test_nobody_sees_a_half_built_database(tmp_path):
    db = tmp_path / "finance.db"
    build = threading.Thread(target=ensure_database, args=(str(db),))
    build.start()
    while build.is_alive() and not db.exists():
        pass
    assert count(db) == 13
    build.join()


def test_the_first_start_works_without_the_list_of_codes(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db), codes_path=tmp_path / "missing.txt") is True
    assert count(db) == 13


def test_two_people_opening_the_dashboard_first_get_one_database(tmp_path):
    db = tmp_path / "finance.db"
    built, failures = [], []

    def start():
        try:
            built.append(ensure_database(str(db)))
        except Exception as error:
            failures.append(error)

    threads = [threading.Thread(target=start) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failures == []
    assert sorted(built) == [False, False, False, True]
    assert count(db) == 13


# The command line

def run_etl(db, csv_path, *options):
    return subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv_path), "--db", str(db), "--codes", str(CODES_FILE), *options],
        cwd=PROJECT, capture_output=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_the_command_line_import(tmp_path):
    db, first, second = tmp_path / "finance.db", tmp_path / "first.csv", tmp_path / "second.csv"
    first.write_bytes(statement(*BOOK[:6]))
    second.write_bytes(statement(*BOOK[6:]))

    result = run_etl(db, first)
    assert result.returncode == 0, result.stderr
    assert "Cash Withdrawals" in result.stdout
    assert count(db) == 6

    assert run_etl(db, first).returncode == 0
    assert count(db) == 6
    assert run_etl(db, second).returncode == 0
    assert count(db) == 10
    assert run_etl(db, second, "--reset").returncode == 0
    assert count(db) == 4


def test_a_command_line_import_of_a_bad_file_fails_and_keeps_the_data(tmp_path):
    db, bad = new_database(tmp_path / "finance.db", statement(*BOOK)), tmp_path / "bad.csv"
    bad.write_text("Name,Age\nBob,3\n", encoding="utf-8")
    assert run_etl(db, bad).returncode != 0
    assert count(db) == len(BOOK)
