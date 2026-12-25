"""Test plan, section 7, for the code that builds the database, and for etl.py."""

import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from helpers import PROJECT, SAMPLE_CSV, THREE_MONTHS, contents, statement, stored
from core.bootstrap import ensure_database


def count(path):
    conn = sqlite3.connect(path)
    try:
        return len(stored(conn))
    finally:
        conn.close()


def test_a_missing_database_is_built_from_the_sample_file(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path)) is True
    assert count(path) == 13
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"]      # nothing left behind


def test_an_existing_database_is_not_touched(tmp_path):
    path = tmp_path / "finance.db"
    other = tmp_path / "mine.csv"
    other.write_text(THREE_MONTHS, encoding="utf-8")
    ensure_database(str(path), sample_csv=other)
    before = contents(path)
    assert ensure_database(str(path)) is False
    assert contents(path) == before
    assert count(path) == 10


def test_a_failed_start_leaves_no_half_built_database(tmp_path):
    path, broken = tmp_path / "finance.db", tmp_path / "broken.csv"
    broken.write_text("not,a,statement\n1,2,3\n", encoding="utf-8")
    with pytest.raises(ValueError):
        ensure_database(str(path), sample_csv=broken)
    assert [p.name for p in tmp_path.iterdir()] == ["broken.csv"]
    assert ensure_database(str(path)) is True          # and the next start works
    assert count(path) == 13


def test_two_visitors_at_once_build_it_once(tmp_path):
    path = str(tmp_path / "finance.db")
    with ThreadPoolExecutor(4) as pool:
        built = list(pool.map(ensure_database, [path] * 4))
    assert sorted(built) == [False, False, False, True]
    assert count(path) == 13


def test_the_code_list_is_optional(tmp_path):
    path = tmp_path / "finance.db"
    assert ensure_database(str(path), codes_path=tmp_path / "missing.txt") is True
    assert count(path) == 13


# ── The command line, which the dashboard tells people to use ──────────────

def etl(db, csv, *options):
    done = subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), *options],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_etl_imports_adds_and_resets(tmp_path):
    db, extra = tmp_path / "etl.db", tmp_path / "extra.csv"
    extra.write_text(statement(("05/02/2025", "KOPITIAM", "4.50", "", "POS")), encoding="utf-8")
    etl(db, SAMPLE_CSV)
    assert count(db) == 13
    etl(db, SAMPLE_CSV)
    assert count(db) == 13
    etl(db, extra)
    assert count(db) == 14
    etl(db, SAMPLE_CSV, "--reset")
    assert count(db) == 13
