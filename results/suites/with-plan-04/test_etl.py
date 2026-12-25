"""The command-line import. The dashboard sends people to `python etl.py --reset`."""

import os
import subprocess
import sys

from dashboard.data import update_merchant_category
from helpers import PROJECT, SAMPLE_CSV, categories_by_merchant, everything_in, statement, stored


def etl(db, csv, *options):
    return subprocess.run(
        [sys.executable, "etl.py", "--csv", str(csv), "--db", str(db), *options],
        cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def test_import_twice_then_reset(tmp_path):
    db = tmp_path / "finance.db"
    assert etl(db, SAMPLE_CSV).returncode == 0
    assert len(stored(db)) == 13
    assert categories_by_merchant(db)["GRAB"] == "Transport"

    update_merchant_category(str(db), "GRAB", "Entertainment")
    assert etl(db, SAMPLE_CSV).returncode == 0
    assert len(stored(db)) == 13
    assert categories_by_merchant(db)["GRAB"] == "Entertainment"

    assert etl(db, SAMPLE_CSV, "--reset").returncode == 0
    assert len(stored(db)) == 13
    assert categories_by_merchant(db)["GRAB"] == "Transport"


def test_a_file_that_cannot_be_read_changes_nothing(tmp_path):
    db = tmp_path / "finance.db"
    etl(db, SAMPLE_CSV)
    before = everything_in(db)
    headings_only = tmp_path / "empty.csv"
    headings_only.write_bytes(statement())
    assert etl(db, headings_only).returncode != 0
    assert everything_in(db) == before
