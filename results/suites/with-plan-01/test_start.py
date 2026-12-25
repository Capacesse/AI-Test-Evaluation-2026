"""Test plan 7, below the screen: building the first database, and the command line."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from core.bootstrap import ensure_database
from statements import (
    CODES_TXT,
    PROJECT,
    QUARTER,
    SAMPLE_CSV,
    database_with,
    everything_in,
    paid,
    statement,
    stored,
    view,
)


def test_first_start_builds_the_sample_data(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db)) is True

    df = view(str(db))
    assert len(df) == 13
    assert df[df["amount"] < 0]["amount"].sum() == pytest.approx(-548.45)
    assert df[df["amount"] > 0]["amount"].sum() == pytest.approx(3501.20)
    assert {d.strftime("%d"): c for d, c in zip(df["transaction_date"], df["category"])} == {
        "02": "Food & Drink",        # Fairprice
        "03": "Subscriptions",       # Spotify
        "04": "Transport",           # Comfort Delgro
        "05": "Transport",           # Grab
        "06": "Transfers",           # PayLah top-up
        "07": "Income",              # salary
        "08": "Health & Wellness",   # Watsons
        "09": "Subscriptions",       # Netflix
        "10": "Cash Withdrawals",    # ATM
        "11": "Subscriptions",       # YouTube Premium
        "12": "Utilities",           # Singapore Power
        "15": "Food & Drink",        # Food Panda
        "20": "Income",              # interest
    }
    # Nothing half-built is left beside it.
    assert [p.name for p in tmp_path.glob("*.db")] == ["finance.db"]


def test_existing_database_is_left_alone(tmp_path):
    db = database_with(tmp_path / "finance.db", QUARTER)
    before = everything_in(db)

    assert ensure_database(db) is False
    assert everything_in(db) == before


def test_failed_first_start_leaves_no_database_behind(tmp_path):
    db = tmp_path / "finance.db"
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b"name,phone\nAmy,91234567\n")

    with pytest.raises(ValueError):
        ensure_database(str(db), sample_csv=broken)
    assert list(tmp_path.glob("*.db")) == []

    # So the next start can still build it.
    assert ensure_database(str(db)) is True
    assert len(stored(db)) == 13


def test_first_start_works_without_the_code_list(tmp_path):
    db = tmp_path / "finance.db"

    assert ensure_database(str(db), codes_path=tmp_path / "missing.txt") is True
    assert len(stored(db)) == 13


def test_two_people_opening_the_new_app_at_once_build_it_once(tmp_path):
    db = tmp_path / "finance.db"

    with ThreadPoolExecutor(4) as pool:
        built = list(pool.map(ensure_database, [str(db)] * 4))

    assert sorted(built) == [False, False, False, True]
    assert len(stored(db)) == 13


def run_etl(*args):
    return subprocess.run(
        [sys.executable, "etl.py", "--codes", str(CODES_TXT), *map(str, args)],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=120,
    )


def test_command_line_import_adds_and_reset_rebuilds(tmp_path):
    db = tmp_path / "finance.db"
    mine = tmp_path / "mine.csv"
    mine.write_bytes(statement(paid("05/02/2025", "TOAST BOX", "6.40", "POS")))

    for csv_file, rows in ((SAMPLE_CSV, 13), (SAMPLE_CSV, 13), (mine, 14)):
        result = run_etl("--csv", csv_file, "--db", db)
        assert result.returncode == 0, result.stderr
        assert len(stored(db)) == rows

    result = run_etl("--csv", mine, "--db", db, "--reset")
    assert result.returncode == 0, result.stderr
    assert stored(db) == [("2025-02-05", -6.40, "TOAST BOX")]
