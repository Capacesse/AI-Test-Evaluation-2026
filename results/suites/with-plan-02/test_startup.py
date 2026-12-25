"""Making the first database, and leaving an existing one alone."""

import subprocess
import sys

import pytest

from core.bootstrap import ensure_database
from helpers import (
    PROJECT, SAMPLE_CSV, dump, import_statement, new_database, out, statement, stored,
)

# Worked out by hand from bank_export_sample.csv.
SAMPLE = [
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


def without_names(rows):
    return [(date, amount, category) for date, amount, _, category in rows]


def test_with_no_database_one_is_made_from_the_sample_file(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True
    assert without_names(stored(str(db))) == SAMPLE


def test_the_sample_file_can_be_uploaded_without_adding_anything(tmp_path):
    db = str(tmp_path / "finance.db")
    ensure_database(db)

    assert import_statement(db, SAMPLE_CSV.read_bytes()) == (0, 13)


def test_an_existing_database_is_left_alone(tmp_path):
    db = new_database(tmp_path / "finance.db", out("05/01/2025", "ZARA", "60.00", "POS"))
    before = dump(db)

    assert ensure_database(db) is False
    assert dump(db) == before


def test_a_failed_start_leaves_nothing_behind(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b"not,a,statement\n1,2,3\n")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert [p.name for p in tmp_path.iterdir()] == ["broken.csv"]

    assert ensure_database(str(db)) is True
    assert len(stored(str(db))) == 13


def test_the_command_line_import(tmp_path):
    """`python etl.py`, which the dashboard tells people to run."""
    db, csv_file = tmp_path / "finance.db", tmp_path / "export.csv"
    csv_file.write_bytes(statement(
        out("05/01/2025", "ZARA", "60.00", "POS"), out("06/01/2025", "AIA", "90.00", "AIA"),
    ))
    expected = [
        ("2025-01-05", -60.00, "ZARA", "Shopping"), ("2025-01-06", -90.00, "AIA", "Insurance"),
    ]

    def run(*options):
        command = [sys.executable, "etl.py", "--csv", str(csv_file), "--db", str(db), *options]
        subprocess.run(command, cwd=PROJECT, check=True, capture_output=True, timeout=60)
        return stored(str(db))

    assert run() == expected
    assert run() == expected  # nothing is added twice

    csv_file.write_bytes(statement(out("07/01/2025", "UNIQLO", "39.90", "POS")))
    assert len(run()) == 3
    assert run("--reset") == [("2025-01-07", -39.90, "UNIQLO", "Shopping")]
