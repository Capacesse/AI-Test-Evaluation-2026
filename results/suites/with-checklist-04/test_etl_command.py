"""The command line: python etl.py --csv ... --db ... [--reset]"""

import sys

import pytest

from helpers import PROJECT, rows_in, statement

import etl

SAMPLE = PROJECT / "bank_export_sample.csv"
CODES = PROJECT / "DBS Transaction Codes & Descriptions.txt"

# Known gap, left out on purpose: --reset deletes the database before it checks that
# the CSV exists and can be read, so a wrong path loses everything.


@pytest.fixture
def run(tmp_path, monkeypatch):
    db = tmp_path / "finance.db"

    def _run(csv, *extra):
        monkeypatch.setattr(
            sys, "argv",
            ["etl.py", "--csv", str(csv), "--db", str(db), "--codes", str(CODES), *extra],
        )
        etl.main()
        return db

    _run.db = db
    return _run


def total(db):
    return rows_in(db, "SELECT COUNT(*), ROUND(SUM(amount), 2) FROM Transactions")[0]


def test_command_loads_a_statement_and_prints_a_summary(run, capsys):
    db = run(SAMPLE)
    assert total(db) == (13, 2952.75)
    printed = capsys.readouterr().out
    assert "Food & Drink" in printed and "-67.70" in printed
    assert "3501.20" in printed


def test_command_run_twice_adds_nothing(run):
    run(SAMPLE)
    assert total(run(SAMPLE)) == (13, 2952.75)


def test_reset_starts_again_from_the_new_statement(run, tmp_path):
    run(SAMPLE)
    mine = tmp_path / "mine.csv"
    mine.write_text(statement(("05/01/2025", "TEA", "1.50", "", "POS")), encoding="utf-8")
    assert total(run(mine)) == (14, 2951.25)
    assert total(run(mine, "--reset")) == (1, -1.5)


def test_unusable_statement_leaves_the_stored_data_alone(run, tmp_path):
    run(SAMPLE)
    bad = tmp_path / "bad.csv"
    bad.write_text("Name,Price\nTea,2\n", encoding="utf-8")
    with pytest.raises(ValueError):
        run(bad)
    assert total(run.db) == (13, 2952.75)
