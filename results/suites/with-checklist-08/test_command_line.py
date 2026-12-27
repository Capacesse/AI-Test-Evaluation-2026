"""`python etl.py`, the other way to load statements into the database."""

import os
import subprocess
import sys

from support import CODES_TXT, PROJECT, TWO_MONTHS, count_transactions, query, spend, statement


def run_etl(db, csv_path, *options):
    return subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv_path), "--db", str(db), "--codes", CODES_TXT.name, *options],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_load_then_load_again_then_reset(tmp_path):
    db, source = tmp_path / "finance.db", tmp_path / "bank.csv"
    source.write_text(TWO_MONTHS, encoding="utf-8")

    first = run_etl(db, source)
    assert first.returncode == 0, first.stderr
    assert count_transactions(db) == 9
    assert query(db, "SELECT ROUND(SUM(amount), 2) FROM Transactions") == [(2575.0,)]
    assert "Food & Drink" in first.stdout and "-160.00" in first.stdout

    again = run_etl(db, source)
    assert again.returncode == 0, again.stderr
    assert count_transactions(db) == 9

    source.write_text(statement(spend("01/03/2025", "ONLY ONE", "1.00")), encoding="utf-8")
    added = run_etl(db, source)
    assert added.returncode == 0, added.stderr
    assert count_transactions(db) == 10

    reset = run_etl(db, source, "--reset")
    assert reset.returncode == 0, reset.stderr
    assert query(db, "SELECT description FROM Transactions") == [("ONLY ONE",)]


def test_unusable_file_is_an_error_and_adds_nothing(tmp_path):
    db, source = tmp_path / "finance.db", tmp_path / "bank.csv"
    source.write_text(TWO_MONTHS, encoding="utf-8")
    assert run_etl(db, source).returncode == 0

    source.write_text("Name,Age\nAnn,30\n", encoding="utf-8")
    assert run_etl(db, source).returncode != 0
    assert count_transactions(db) == 9
