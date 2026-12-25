"""
First-run setup: a missing database is built from the sample CSV.
"""

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from core import bootstrap
from core.bootstrap import ensure_database


def row_count(path: str) -> int:
    conn = sqlite3.connect(path)
    n = conn.execute("SELECT COUNT(*) FROM Transactions").fetchone()[0]
    conn.close()
    return n


def test_missing_database_is_created_with_sample_data(tmp_path):
    path = str(tmp_path / "new.db")
    assert ensure_database(path) is True
    assert row_count(path) == 13


def test_existing_database_is_left_alone(tmp_path):
    path = str(tmp_path / "new.db")
    ensure_database(path)

    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM Transactions WHERE amount > 0")
    conn.commit()
    conn.close()
    before = row_count(path)

    assert ensure_database(path) is False
    assert row_count(path) == before


def test_demo_database_has_transaction_codes(tmp_path):
    path = str(tmp_path / "new.db")
    ensure_database(path)
    conn = sqlite3.connect(path)
    n = conn.execute("SELECT COUNT(*) FROM TransactionCodes").fetchone()[0]
    conn.close()
    assert n > 100


def test_failed_setup_leaves_no_half_built_database(tmp_path):
    path = str(tmp_path / "new.db")
    with pytest.raises(Exception):
        ensure_database(path, sample_csv=tmp_path / "does_not_exist.csv")
    assert not Path(path).exists()
    assert list(tmp_path.iterdir()) == []  # no temporary file either


def test_visitor_arriving_during_first_run_gets_the_full_data(tmp_path, monkeypatch):
    """
    Two visitors open the app before any database exists, and the second one
    arrives while the first is still building it.
    """
    path = str(tmp_path / "new.db")
    build_started = threading.Event()
    real_schema = bootstrap.initialise_schema

    def slow_schema(conn):
        build_started.set()
        time.sleep(0.3)
        real_schema(conn)

    monkeypatch.setattr(bootstrap, "initialise_schema", slow_schema)

    first_visitor = threading.Thread(target=ensure_database, args=(path,))
    first_visitor.start()
    assert build_started.wait(timeout=5)

    second_visitor_built_it = ensure_database(path)
    rows_seen = row_count(path)
    first_visitor.join()

    assert second_visitor_built_it is False
    assert rows_seen == 13
