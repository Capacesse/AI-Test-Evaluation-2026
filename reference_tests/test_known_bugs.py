"""
One test for each real bug. These prove that the broken copies are broken;
Claude never sees them.
"""

import io
import sqlite3
import threading
import time

from playwright.sync_api import expect

from core.bootstrap import ensure_database
from core.transformer import extract, transform
from dashboard.filters import _ingest_upload

HEADER = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code\n"
FEBRUARY = (
    HEADER
    + "2025-02-03,STARBUCKS VIVOCITY SI SGP 03FEB 5264-7110-0000-0000 000000,7.80,,POS\n"
    + "2025-02-14,SALARY CREDIT FEB 2025,,3500.00,IBG\n"
)
NOT_A_STATEMENT = "Name,Email,Score\nAlex,alex@example.com,90\n"


def clean(csv_text: str):
    return transform(extract(io.StringIO(csv_text)))


def upload(page, app_url: str, name: str, content: str) -> None:
    page.goto(app_url)
    expect(page.get_by_text("Total Spent")).to_be_visible(timeout=30_000)
    page.locator('input[type="file"]').first.set_input_files(
        files=[{"name": name, "mimeType": "text/csv", "buffer": content.encode()}]
    )
    page.get_by_role("button", name="Process New Transactions").click()


def test_k1_iso_date_is_read_as_written():
    df = clean(HEADER + "2025-01-02,FAIRPRICE,45.30,,POS\n")
    assert df["transaction_date"].tolist() == ["2025-01-02"]


def test_k2_rejected_file_keeps_its_error_on_screen(page, app_url):
    upload(page, app_url, "scores.csv", NOT_A_STATEMENT)
    expect(page.get_by_text("Unsupported CSV format")).to_be_visible(timeout=15_000)
    page.wait_for_timeout(2_000)
    expect(page.get_by_text("Unsupported CSV format")).to_be_visible(timeout=1_000)


def test_k3_upload_changes_the_totals_at_once(page, app_url):
    upload(page, app_url, "february.csv", FEBRUARY)
    expect(page.get_by_text("SGD 7,001.20").first).to_be_visible(timeout=15_000)


def test_k4_uploaded_statement_is_not_left_on_disk(tmp_path, monkeypatch):
    db = tmp_path / "finance.db"
    ensure_database(str(db))
    folder = tmp_path / "app-folder"
    folder.mkdir()
    monkeypatch.chdir(folder)

    _ingest_upload(io.BytesIO(FEBRUARY.encode()), str(db))

    assert list(folder.iterdir()) == []


def test_k5_two_identical_purchases_are_both_kept():
    ride = "2025-01-02,BUS/MRT SI SGP 02JAN 5264-7110-0000-0000 000000,1.09,,MST\n"
    df = clean(HEADER + ride + ride)
    assert len(df) == 2
    assert df["transaction_hash"].nunique() == 2


def test_k6_app_works_on_first_run(page, app_url):
    page.goto(app_url)
    expect(page.get_by_text("Total Spent")).to_be_visible(timeout=30_000)


def test_k7_saving_a_budget_is_confirmed(page, app_url):
    page.goto(app_url)
    button = page.get_by_role("button", name="Save Budget Limits")
    expect(button).to_be_visible(timeout=30_000)
    button.click()
    expect(page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=15_000)
    page.wait_for_timeout(2_000)
    expect(page.get_by_text("Budgets successfully updated")).to_be_visible(timeout=1_000)


def test_k8_visitors_during_first_start_all_get_the_full_data(tmp_path):
    db = str(tmp_path / "finance.db")
    seen = []

    def visit(delay: float) -> None:
        time.sleep(delay)
        try:
            ensure_database(db)
            conn = sqlite3.connect(db)
            seen.append(conn.execute("SELECT COUNT(*) FROM Transactions").fetchone()[0])
            conn.close()
        except sqlite3.Error as error:
            seen.append(str(error))

    visitors = [threading.Thread(target=visit, args=(0.002 * i,)) for i in range(6)]
    for v in visitors:
        v.start()
    for v in visitors:
        v.join()

    assert seen == [13] * 6
