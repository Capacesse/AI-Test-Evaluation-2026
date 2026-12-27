"""The command-line import: python etl.py. The app tells its owner to run it."""

import os
import subprocess
import sys

from support import PROJECT, SAMPLE, query, statement, stored


def etl(db, *options, csv=SAMPLE):
    return subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), *options],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def test_import_repeat_and_reset(tmp_path):
    db = tmp_path / "finance.db"
    first = etl(db)
    assert first.returncode == 0, first.stderr
    assert len(stored(db)) == 13
    assert "Food & Drink" in first.stdout

    assert etl(db).returncode == 0
    assert len(stored(db)) == 13, "the same file must not be added twice"

    other = tmp_path / "other.csv"
    other.write_bytes(statement(("05/04/2025", "KOUFU", "5", "", "POS")))
    assert etl(db, csv=other).returncode == 0
    assert len(stored(db)) == 14
    assert etl(db, "--reset", csv=other).returncode == 0
    assert stored(db) == [("2025-04-05", -5.0, "KOUFU")]


def test_a_bad_file_adds_nothing(tmp_path):
    db = tmp_path / "finance.db"
    etl(db)
    bad = tmp_path / "bad.csv"
    bad.write_text("not a statement")
    result = etl(db, csv=bad)
    assert result.returncode != 0
    assert len(stored(db)) == 13
    assert query(db, "PRAGMA integrity_check") == [("ok",)]
