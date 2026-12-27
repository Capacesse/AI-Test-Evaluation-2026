"""etl.py, the same import from the command line."""

import subprocess
import sys
from pathlib import Path

from statements import statement, transactions

PROJECT = Path(__file__).resolve().parent.parent


def etl(*args) -> None:
    done = subprocess.run(
        [sys.executable, "etl.py", *map(str, args)],
        cwd=PROJECT, capture_output=True, text=True, timeout=120,
    )
    assert done.returncode == 0, done.stderr


def test_statements_are_imported_once_and_reset_starts_over(tmp_path):
    db, january, february = (tmp_path / n for n in ("finance.db", "jan.csv", "feb.csv"))
    january.write_bytes(statement("05/01/2025,SPOTIFY,9.99,,MST", "06/01/2025,GRAB,8.00,,POS"))
    february.write_bytes(statement("05/02/2025,NETFLIX,15.98,,MST"))

    etl("--csv", january, "--db", db)
    etl("--csv", january, "--db", db)
    assert transactions(db)["merchant"].tolist() == ["GRAB", "SPOTIFY"]
    assert transactions(db)["transaction_code"].tolist() == ["POS", "MST"]

    etl("--csv", february, "--db", db)
    assert transactions(db)["merchant"].tolist() == ["NETFLIX", "GRAB", "SPOTIFY"]

    etl("--csv", february, "--db", db, "--reset")
    assert transactions(db)["merchant"].tolist() == ["NETFLIX"]
