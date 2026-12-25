"""
Creating the database, without a browser. Test plan, section 7.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers import PROJECT, everything, import_statement, statement, stored

from core.bootstrap import ensure_database  # after helpers, which finds the app

SAMPLE = PROJECT / "bank_export_sample.csv"

# bank_export_sample.csv, copied by hand: withdrawals negative, deposits positive
SAMPLE_ROWS = [
    ("2025-01-02", -45.30),
    ("2025-01-03", -9.99),
    ("2025-01-04", -14.20),
    ("2025-01-05", -18.50),
    ("2025-01-06", -50.00),
    ("2025-01-07", 3500.00),
    ("2025-01-08", -23.10),
    ("2025-01-09", -15.98),
    ("2025-01-10", -200.00),
    ("2025-01-11", -3.98),
    ("2025-01-12", -145.00),
    ("2025-01-15", -22.40),
    ("2025-01-20", 1.20),
]


def test_a_new_database_holds_the_sample_statement(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    assert [(date, amount) for date, amount, _ in stored(db)] == SAMPLE_ROWS


def test_an_existing_database_is_left_alone(tmp_path):
    db = tmp_path / "finance.db"
    ensure_database(str(db))
    import_statement(db, statement(("01/02/2025", "KOPITIAM", "4.50", "", "POS")))
    before = everything(db)
    assert ensure_database(str(db)) is False
    assert everything(db) == before


def test_the_sample_can_be_uploaded_again_without_doubling(tmp_path):
    db = tmp_path / "finance.db"
    ensure_database(str(db))
    assert import_statement(db, SAMPLE.read_bytes()) == (0, 13)


def test_two_visitors_at_the_same_time_get_one_database(tmp_path):
    db = tmp_path / "finance.db"
    with ThreadPoolExecutor(8) as pool:
        created = list(pool.map(lambda _: ensure_database(str(db)), range(8)))
    assert created.count(True) == 1
    assert len(stored(db)) == 13


def test_a_failed_start_leaves_no_half_made_database(tmp_path):
    """Otherwise the next start would find a database with nothing in it."""
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_text("name,age\nBob,42\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert not db.exists()
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13


def test_the_command_line_import_can_be_repeated_and_reset(tmp_path):
    """The app tells people to run etl.py when they want to rebuild the database."""
    db = tmp_path / "finance.db"

    def etl(*extra):
        done = subprocess.run(
            [sys.executable, "etl.py", "--csv", str(SAMPLE), "--db", str(db), *extra],
            cwd=PROJECT, capture_output=True, text=True, encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert done.returncode == 0, done.stderr

    etl()
    etl()
    assert [(date, amount) for date, amount, _ in stored(db)] == SAMPLE_ROWS

    import_statement(db, statement(("01/02/2025", "KOPITIAM", "4.50", "", "POS")))
    etl("--reset")
    assert [(date, amount) for date, amount, _ in stored(db)] == SAMPLE_ROWS
