"""Test plan, section 1: importing a statement."""

import io

import pytest

from helpers import (
    CODES_TXT, HEADINGS, SAMPLE_CSV, contents, import_statement, new_database,
    read_statement, statement, stored,
)
from core.transformer import describe_lines, extract, transform


@pytest.fixture
def db(tmp_path):
    conn = new_database(tmp_path / "test.db")
    yield conn
    conn.close()


PURCHASE = ("03/02/2025", "KOPITIAM BEDOK", "12.80", "", "POS")
SALARY = ("04/02/2025", "SALARY ACME", "", "3200.00", "SAL")
TRANSFER = ("05/02/2025", "JOHN TAN", "75.00", "", "ICT")
LATER = ("06/02/2025", "IKEA TAMPINES", "250.00", "", "POS")


# ── Storing rows once ──────────────────────────────────────────────────────

def test_each_row_is_stored_once_with_its_date_sign_and_amount(db):
    assert import_statement(db, statement(PURCHASE, SALARY, TRANSFER)) == (3, 0)
    assert stored(db) == [
        ("2025-02-03", -12.80, "KOPITIAM BEDOK"),
        ("2025-02-04", 3200.00, "SALARY ACME"),
        ("2025-02-05", -75.00, "JOHN TAN"),
    ]


def test_the_sample_file_is_stored_correctly(db):
    assert import_statement(db, SAMPLE_CSV.read_text(encoding="utf-8")) == (13, 0)
    assert [(date, amount) for date, amount, _ in stored(db)] == [
        ("2025-01-02", -45.30), ("2025-01-03", -9.99), ("2025-01-04", -14.20),
        ("2025-01-05", -18.50), ("2025-01-06", -50.00), ("2025-01-07", 3500.00),
        ("2025-01-08", -23.10), ("2025-01-09", -15.98), ("2025-01-10", -200.00),
        ("2025-01-11", -3.98), ("2025-01-12", -145.00), ("2025-01-15", -22.40),
        ("2025-01-20", 1.20),
    ]


def test_the_same_file_again_adds_nothing(db, tmp_path):
    text = statement(PURCHASE, SALARY, TRANSFER)
    import_statement(db, text)
    before = contents(tmp_path / "test.db")
    assert import_statement(db, text) == (0, 3)
    assert contents(tmp_path / "test.db") == before


def test_an_overlapping_file_adds_only_the_new_rows(db):
    import_statement(db, statement(PURCHASE, SALARY, TRANSFER))
    assert import_statement(db, statement(SALARY, TRANSFER, LATER)) == (1, 2)
    assert stored(db) == [
        ("2025-02-03", -12.80, "KOPITIAM BEDOK"),
        ("2025-02-04", 3200.00, "SALARY ACME"),
        ("2025-02-05", -75.00, "JOHN TAN"),
        ("2025-02-06", -250.00, "IKEA TAMPINES"),
    ]


def test_a_second_purchase_that_day_is_recognised_without_the_first(db):
    """A shop visited twice in a day, and a later file that holds only the second visit."""
    second = ("03/02/2025", "KOPITIAM BEDOK", "4.10", "", "POS")
    import_statement(db, statement(PURCHASE, second))
    assert import_statement(db, statement(second, LATER)) == (1, 1)
    assert [amount for _, amount, _ in stored(db)] == [-12.80, -4.10, -250.00]


def test_a_duplicate_is_recognised_however_the_bank_writes_it(db):
    """The same transaction with another date style, case, spacing or number style."""
    import_statement(db, statement(("05/02/2025", "IKEA TAMPINES", "1,250.00", "", "POS")))
    again = statement(("2025-02-05", " Ikea Tampines ", "1250", "0.00", "pos"))
    assert import_statement(db, again) == (0, 1)


# ── Rows that look alike ───────────────────────────────────────────────────

def test_identical_rows_in_one_file_are_all_kept(db):
    """Two coffees on one day are two transactions, not a duplicate."""
    text = statement(PURCHASE, PURCHASE, SALARY)
    assert import_statement(db, text) == (3, 0)
    assert [amount for _, amount, _ in stored(db)] == [-12.80, -12.80, 3200.00]
    assert import_statement(db, text) == (0, 3)


def test_a_later_file_adds_only_the_extra_identical_row(db):
    import_statement(db, statement(PURCHASE, PURCHASE))
    assert import_statement(db, statement(PURCHASE, PURCHASE, PURCHASE)) == (1, 2)
    assert len(stored(db)) == 3


@pytest.mark.parametrize("other", [
    pytest.param(("04/02/2025", "KOPITIAM BEDOK", "12.80", "", "POS"), id="next day"),
    pytest.param(("03/03/2025", "KOPITIAM BEDOK", "12.80", "", "POS"), id="next month"),
    pytest.param(("03/02/2024", "KOPITIAM BEDOK", "12.80", "", "POS"), id="another year"),
    pytest.param(("03/02/2025", "KOPITIAM BEDOK", "12.81", "", "POS"), id="one cent more"),
    pytest.param(("03/02/2025", "KOPITIAM BEDOK", "", "12.80", "POS"), id="a refund"),
    pytest.param(("03/02/2025", "KOPITIAM SIMEI", "12.80", "", "POS"), id="another shop"),
])
def test_rows_that_differ_in_one_way_are_both_kept(db, tmp_path, other):
    assert import_statement(db, statement(PURCHASE, other)) == (2, 0)

    # The same must hold when they arrive in two files.
    second = new_database(tmp_path / "second.db")
    try:
        import_statement(second, statement(PURCHASE))
        assert import_statement(second, statement(other)) == (1, 0)
        assert len(stored(second)) == 2
    finally:
        second.close()


# ── Amounts ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, value", [
    ("45.30", 45.30),
    ("0.05", 0.05),
    ("7", 7.00),
    ("999.99", 999.99),
    ("1,234.50", 1234.50),
    ("12,345", 12345.00),
    ("1234.50", 1234.50),
    ("1,234,567.89", 1234567.89),
    ("98765432.10", 98765432.10),
    ("  45.30  ", 45.30),
])
def test_amounts_are_read_exactly(db, text, value):
    import_statement(db, statement(
        ("03/02/2025", "OUT", text, "", "POS"),
        ("04/02/2025", "IN", "", text, "POS"),
    ))
    assert stored(db) == [("2025-02-03", -value, "OUT"), ("2025-02-04", value, "IN")]


@pytest.mark.parametrize("withdrawal, deposit", [
    ("0", ""), ("0.00", ""), ("", "0.00"), ("0.00", "0.00"), ("", ""),
])
def test_rows_with_no_amount_are_dropped_without_a_warning(db, withdrawal, deposit):
    text = statement(PURCHASE, ("04/02/2025", "NOTHING", withdrawal, deposit, "POS"), TRANSFER)
    assert read_statement(text).attrs["left_out"] == []
    import_statement(db, text)
    assert [d for _, _, d in stored(db)] == ["KOPITIAM BEDOK", "JOHN TAN"]


def test_the_smallest_amount_is_not_taken_for_zero(db):
    assert import_statement(db, statement(("04/02/2025", "ONE CENT", "0.01", "", "POS"))) == (1, 0)
    assert stored(db) == [("2025-02-04", -0.01, "ONE CENT")]


# ── Dates ──────────────────────────────────────────────────────────────────

DATES = [
    ("05/01/2025", "2025-01-05"),      # day below 12: must not become 1 May
    ("12/11/2025", "2025-11-12"),
    ("11/12/2025", "2025-12-11"),
    ("13/01/2025", "2025-01-13"),      # day above 12
    ("25/12/2025", "2025-12-25"),
    ("01/01/2025", "2025-01-01"),      # first and last days of a month
    ("31/01/2025", "2025-01-31"),
    ("01/02/2025", "2025-02-01"),
    ("28/02/2025", "2025-02-28"),
    ("30/04/2025", "2025-04-30"),
    ("31/12/2024", "2024-12-31"),
    ("29/02/2024", "2024-02-29"),      # leap day
    ("05-01-2025", "2025-01-05"),      # another separator
    ("2025-01-05", "2025-01-05"),      # year first
    ("2025-12-11", "2025-12-11"),
    ("2025-01-31", "2025-01-31"),
    ("2024-02-29", "2024-02-29"),
    ("2025/01/05", "2025-01-05"),
    ("2025/11/12", "2025-11-12"),
    ("2025/12/31", "2025-12-31"),
]


@pytest.mark.parametrize("text, date", DATES)
def test_dates_are_read_day_first_or_year_first(text, date):
    row = read_statement(statement((text, "SHOP", "1.00", "", "POS"))).iloc[0]
    assert row["transaction_date"] == date
    assert row["year_month"] == date[:7]


def test_date_styles_can_be_mixed_in_one_file():
    """One row must not change how its neighbours are read."""
    df = read_statement(statement(*[(text, "SHOP", "1.00", "", "POS") for text, _ in DATES]))
    assert df["transaction_date"].tolist() == [date for _, date in DATES]
    assert df.attrs["left_out"] == []


# ── Rows that cannot be read ───────────────────────────────────────────────

@pytest.mark.parametrize("bad", [
    pytest.param(("29/02/2025", "BAD", "5.00", "", "POS"), id="no leap day that year"),
    pytest.param(("31/04/2025", "BAD", "5.00", "", "POS"), id="31 April"),
    pytest.param(("32/01/2025", "BAD", "5.00", "", "POS"), id="32 January"),
    pytest.param(("2025-13-01", "BAD", "5.00", "", "POS"), id="month 13"),
    pytest.param(("2025-02-30", "BAD", "5.00", "", "POS"), id="30 February, year first"),
    pytest.param(("not a date", "BAD", "5.00", "", "POS"), id="words for a date"),
    pytest.param(("", "BAD", "5.00", "", "POS"), id="no date"),
    pytest.param(("04/02/2025", "BAD", "abc", "", "POS"), id="words for a withdrawal"),
    pytest.param(("04/02/2025", "BAD", "", "abc", "POS"), id="words for a deposit"),
    pytest.param(("04/02/2025", "BAD", "12.3.4", "", "POS"), id="two decimal points"),
    pytest.param(("04/02/2025", "BAD", "12,34", "", "POS"), id="comma in the wrong place"),
    pytest.param(("04/02/2025", "BAD", "5.00", "abc", "POS"), id="only one amount readable"),
])
def test_an_unreadable_row_is_left_out_and_its_line_reported(db, bad):
    text = statement(PURCHASE, bad, TRANSFER)
    assert read_statement(text).attrs["left_out"] == [3]      # the headings are line 1
    assert import_statement(db, text) == (2, 0)
    assert [d for _, _, d in stored(db)] == ["KOPITIAM BEDOK", "JOHN TAN"]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    text = (
        "\n\n"                                   # lines 1 and 2
        + ",".join(HEADINGS) + "\n"              # line 3
        "xx,BAD,5.00,,POS\n"                     # line 4
        "\n"                                     # line 5
        "05/02/2025,GOOD,5.00,,POS\n"            # line 6
        "06/02/2025,BAD,five,,POS\n"             # line 7
    )
    for version in (text, text.replace("\n", "\r\n")):
        df = read_statement(version)
        assert df["description"].tolist() == ["GOOD"]
        assert df.attrs["left_out"] == [4, 7]


@pytest.mark.parametrize("lines, words", [
    ([3], "line 3"),
    ([3, 8], "lines 3 and 8"),
    ([3, 8, 10], "lines 3, 8 and 10"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 9], "lines 2, 3, 4, 5, 6 and 2 more"),
])
def test_lines_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


@pytest.mark.xfail(strict=True, reason="With no month 13, the app quietly reads the date month first")
def test_fault_a_month_first_date_is_reported_not_guessed():
    """A known fault: see the note in test_merchants.py."""
    text = statement(PURCHASE, ("01/13/2025", "AMERICAN DATE", "5.00", "", "POS"))
    assert read_statement(text).attrs["left_out"] == [3]


# ── Files with problems ────────────────────────────────────────────────────

def without(column):
    row = dict(zip(HEADINGS, PURCHASE))
    kept = [h for h in HEADINGS if h != column]
    return statement([row[h] for h in kept], headings=kept)


@pytest.mark.parametrize("text", [
    *[pytest.param(without(column), id=f"no {column}") for column in HEADINGS],
    pytest.param(statement(), id="headings only"),
    pytest.param("", id="empty"),
    pytest.param("  \n\n", id="only blank lines"),
    pytest.param("name,age\nSam,30\n", id="another kind of table"),
    pytest.param("Dear customer,\nplease find attached\n", id="a letter"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\x00", id="a picture"),
    pytest.param(statement((*PURCHASE, "extra")), id="more values than headings"),
    pytest.param(statement(PURCHASE, (*PURCHASE, "extra")), id="one row too long"),
    pytest.param(statement(("04/02/2025", "NOTHING", "0.00", "", "POS")), id="no amounts"),
])
def test_a_file_that_cannot_be_used_is_rejected_with_a_reason(text):
    with pytest.raises(ValueError) as error:       # the dashboard shows this to the user
        read_statement(text)
    assert str(error.value).strip()


def test_the_reason_names_the_problem():
    with pytest.raises(ValueError, match="(?i)no transactions"):
        read_statement(statement())
    with pytest.raises(ValueError, match="(?i)deposit"):
        read_statement(without("Deposit Amount"))
    with pytest.raises(ValueError, match="(?i)unsupported"):
        read_statement("name,age\nSam,30\n")
    with pytest.raises(ValueError, match="lines 2 and 3"):
        read_statement(statement(("xx", "BAD", "5.00", "", "POS"), ("04/02/2025", "BAD", "x", "", "POS")))


def test_columns_can_come_in_any_order(db):
    order = ["Deposit Amount", "Transaction Code", "Description", "Transaction Date", "Withdrawal Amount"]
    rows = [[dict(zip(HEADINGS, row))[h] for h in order] for row in (PURCHASE, SALARY)]
    import_statement(db, statement(*rows, headings=order))
    assert stored(db) == [
        ("2025-02-03", -12.80, "KOPITIAM BEDOK"),
        ("2025-02-04", 3200.00, "SALARY ACME"),
    ]


def test_an_extra_column_is_ignored(db):
    text = statement((*PURCHASE, "note"), headings=[*HEADINGS, "Remarks"])
    assert import_statement(db, text) == (1, 0)
    assert stored(db) == [("2025-02-03", -12.80, "KOPITIAM BEDOK")]


# ── How files are read ─────────────────────────────────────────────────────

def test_a_file_can_come_from_disk_or_from_an_upload(tmp_path):
    text = statement(PURCHASE, SALARY)
    path = tmp_path / "statement.csv"
    path.write_text(text, encoding="utf-8")
    from_disk = transform(extract(str(path)))
    from_upload = transform(extract(io.BytesIO(text.encode("utf-8"))))
    # Excel puts an invisible mark in front of the first heading.
    from_excel = transform(extract(io.BytesIO(text.encode("utf-8-sig"))))
    assert len(from_disk) == 2
    assert from_disk.equals(from_upload)
    assert from_disk.equals(from_excel)


def test_descriptions_keep_commas_and_a_blank_one_gets_a_name(db):
    import_statement(db, statement(
        ("03/02/2025", "Smith, John & Co", "5.00", "", "POS"),
        ("04/02/2025", "", "6.00", "", "POS"),
    ))
    assert stored(db) == [
        ("2025-02-03", -5.00, "SMITH, JOHN & CO"),
        ("2025-02-04", -6.00, "UNKNOWN PAYEE"),
    ]


@pytest.mark.parametrize("text", [
    pytest.param(
        "Transaction Date,Description,Withdrawals,Deposits\n"
        "05/01/2025,LUNCH,10.50,\n06/01/2025,PAYDAY,,\"2,000.00\"\n", id="OCBC"),
    pytest.param(
        "Transaction Date,Transaction Desc,Withdrawal,Deposit\n"
        "05/01/2025,LUNCH,10.50,\n06/01/2025,PAYDAY,,\"2,000.00\"\n", id="UOB"),
])
def test_statements_from_the_other_supported_banks(db, text):
    assert import_statement(db, text) == (2, 0)
    assert stored(db) == [("2025-01-05", -10.50, "LUNCH"), ("2025-01-06", 2000.00, "PAYDAY")]


# ── What is stored beside each row ─────────────────────────────────────────

def test_known_codes_are_stored_and_unknown_ones_are_left_blank(db):
    import_statement(db, statement(
        ("01/02/2025", "KNOWN", "1.00", "", "POS"),
        ("02/02/2025", "LOWER CASE", "1.00", "", " pos "),
        ("03/02/2025", "UNKNOWN", "1.00", "", "QQQ"),
        ("04/02/2025", "NONE", "1.00", "", ""),
    ))
    rows = db.execute("SELECT description, transaction_code FROM Transactions").fetchall()
    assert {d: c for d, c in rows} == {
        "KNOWN": "POS", "LOWER CASE": "POS", "UNKNOWN": None, "NONE": None,
    }


def test_the_bank_code_list_is_read_in_pairs(db):
    codes = dict(db.execute("SELECT code, description FROM TransactionCodes").fetchall())
    assert codes["AIA"] == "Bill Payment to AIA"
    assert codes["UPI"] == "Debit Card Transaction"                  # the last one
    assert codes["DCR"] == codes["DCRT"] == "Instant Direct Credit"  # "DCR / DCRT"
    assert "Explanation" not in codes and "EXPLANATION" not in codes


def test_loading_the_code_list_again_changes_nothing(db, tmp_path):
    from transaction_codes_loader import load_codes_into_db
    before = contents(tmp_path / "test.db")
    load_codes_into_db(str(tmp_path / "test.db"), str(CODES_TXT))
    assert contents(tmp_path / "test.db") == before
