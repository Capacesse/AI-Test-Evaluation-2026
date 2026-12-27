"""Creating the first database: core/bootstrap.py. And the command line import: etl.py."""

import os
import shutil
import subprocess
import sys
import threading

import pytest

from helpers import LEDGER, PROJECT, SAMPLE_FILE, query, statement, stored
from core.bootstrap import ensure_database


def test_a_missing_database_is_built_from_the_sample(tmp_path):
    db = tmp_path / "finance.db"
    assert ensure_database(str(db)) is True
    rows = stored(db)
    assert len(rows) == 13
    assert rows[0] == ("2025-01-02", -45.30, "FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000")
    assert rows[-1] == ("2025-01-20", 1.20, "INTEREST CREDIT")
    assert sum(amount for _, amount, _ in rows) == pytest.approx(2952.75)
    assert query(db, "SELECT COUNT(*) > 900 FROM TransactionCodes") == [(1,)]
    assert [p.name for p in tmp_path.iterdir()] == ["finance.db"]   # nothing half-built is left behind


def test_an_existing_database_is_never_touched(tmp_path):
    db = tmp_path / "finance.db"
    db.write_bytes(b"the owner's data")
    assert ensure_database(str(db)) is False
    assert db.read_bytes() == b"the owner's data"


@pytest.mark.parametrize("bad_sample", [b"", b"name,age\nann,30\n", None])
def test_a_failed_build_leaves_no_database_and_can_be_repeated(tmp_path, bad_sample):
    db, sample = tmp_path / "finance.db", tmp_path / "sample.csv"
    if bad_sample is not None:
        sample.write_bytes(bad_sample)
    with pytest.raises((ValueError, OSError)):
        ensure_database(str(db), sample_csv=sample)
    assert list(tmp_path.glob("finance*")) == []   # nor a half-built one
    shutil.copy(SAMPLE_FILE, sample)
    assert ensure_database(str(db), sample_csv=sample) is True
    assert len(stored(db)) == 13


def test_the_database_is_built_without_the_code_list(tmp_path):
    db = tmp_path / "finance.db"
    ensure_database(str(db), codes_path=tmp_path / "missing.txt")
    assert len(stored(db)) == 13


def test_many_first_visitors_at_once_build_one_database(tmp_path):
    db = tmp_path / "finance.db"
    results, errors = [], []
    start = threading.Barrier(8)

    def visit():
        start.wait()
        try:
            results.append(ensure_database(str(db)))
            assert len(stored(db)) == 13   # complete as soon as it can be seen
        except Exception as e:
            errors.append(e)

    visitors = [threading.Thread(target=visit) for _ in range(8)]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join()
    assert errors == []
    assert sorted(results) == [False] * 7 + [True]


# etl.py ------------------------------------------------------------------------------------

def run_etl(db, csv_file, *options):
    return subprocess.run(
        [sys.executable, "etl.py", "--db", str(db), "--csv", str(csv_file), *options],
        cwd=PROJECT, capture_output=True, encoding="utf-8", timeout=60,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_the_command_line_import(tmp_path):
    db, ledger = tmp_path / "finance.db", tmp_path / "ledger.csv"
    ledger.write_bytes(LEDGER)
    assert run_etl(db, SAMPLE_FILE).returncode == 0
    assert len(stored(db)) == 13
    assert run_etl(db, SAMPLE_FILE).returncode == 0
    assert len(stored(db)) == 13
    assert run_etl(db, ledger).returncode == 0
    assert len(stored(db)) == 25
    assert run_etl(db, ledger, "--reset").returncode == 0   # --reset starts again from this file
    assert len(stored(db)) == 12


def test_the_command_line_import_fails_loudly_and_adds_nothing(tmp_path):
    db, bad = tmp_path / "finance.db", tmp_path / "bad.csv"
    run_etl(db, SAMPLE_FILE)
    for content in (b"name,age\nann,30\n", statement(("bad", "X", "1", "", ""))):
        bad.write_bytes(content)
        assert run_etl(db, bad).returncode != 0
        assert len(stored(db)) == 13
