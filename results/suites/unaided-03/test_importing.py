"""Reading and cleaning a bank statement (core/transformer.py)."""

import io

import pytest

from helpers import DBS_HEADING, clean, statement

from core.transformer import describe_lines, extract, transform

GOOD_ROW = ("09/09/2025", "GOOD ROW", "1.00", "", "POS")


def dates(df):
    return df["transaction_date"].tolist()


def amounts(df):
    return df["amount"].tolist()


def left_out(df):
    return df.attrs["left_out"]


# ---------------------------------------------------------------------- the whole row

def test_every_column_of_a_statement_is_read():
    df = clean(statement(
        ("05/01/2025", "Kopitiam Bishan", "4.50", "", "POS"),
        ("06/01/2025", "Salary Acme", "", "3,000.00", "IBG"),
    ))

    assert df[["transaction_date", "year_month", "amount", "description",
               "transaction_code", "merchant_name"]].values.tolist() == [
        ["2025-01-05", "2025-01", -4.5, "KOPITIAM BISHAN", "POS", "KOPITIAM BISHAN"],
        ["2025-01-06", "2025-01", 3000.0, "SALARY ACME", "IBG", "SALARY ACME"],
    ]
    assert left_out(df) == []


def test_a_file_is_read_the_same_from_disk_and_from_an_upload(tmp_path):
    data = statement(GOOD_ROW, ("nope", "BAD", "1.00", "", ""))
    path = tmp_path / "export.csv"
    path.write_bytes(data)

    from_disk, from_upload = transform(extract(str(path))), clean(data)

    assert from_disk.equals(from_upload)
    assert left_out(from_disk) == left_out(from_upload) == [3]


def test_columns_may_come_in_another_order():
    df = clean(statement(
        ("POS", "", "4.50", "KOPITIAM", "05/01/2025"), heading=list(reversed(DBS_HEADING))
    ))
    assert (dates(df), amounts(df)) == (["2025-01-05"], [-4.5])


# ----------------------------------------------------------------------------- dates

@pytest.mark.parametrize("written, expected", [
    ("05/01/2025", "2025-01-05"),       # the examples in ABOUT.md
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("03/12/2025", "2025-12-03"),       # both numbers could be a month
    ("2025-03-12", "2025-03-12"),
    ("2025/03/12", "2025-03-12"),
    ("31/12/2025", "2025-12-31"),
    ("2025-12-31", "2025-12-31"),
    ("5/1/2025", "2025-01-05"),
    ("2025-1-5", "2025-01-05"),
    ("05-01-2025", "2025-01-05"),
    ("20250312", "2025-03-12"),
    ("05 Jan 2025", "2025-01-05"),
    ("29/02/2024", "2024-02-29"),
    (" 05/01/2025 ", "2025-01-05"),
])
def test_dates_are_day_first_or_year_first(written, expected):
    df = clean(statement((written, "SHOP", "1.00", "", "POS")))
    assert dates(df) == [expected]
    assert df["year_month"].tolist() == [expected[:7]]


def test_a_file_may_mix_both_ways_of_writing_dates():
    df = clean(statement(
        ("03/12/2025", "A", "1.00", "", ""),
        ("2025-03-12", "B", "1.00", "", ""),
        ("2025/03/12", "C", "1.00", "", ""),
        ("25/12/2025", "D", "1.00", "", ""),
        ("04/11/2025", "E", "1.00", "", ""),
    ))
    assert dates(df) == ["2025-12-03", "2025-03-12", "2025-03-12", "2025-12-25", "2025-11-04"]


@pytest.mark.parametrize("written", [
    "", "nope", "31/02/2025", "29/02/2025", "2025-02-30", "2025-13-01", "32/01/2025", "00/01/2025",
])
def test_a_row_with_an_unreadable_date_is_left_out(written):
    df = clean(statement((written, "BAD ROW", "5.00", "", "POS"), GOOD_ROW))
    assert df["description"].tolist() == ["GOOD ROW"]
    assert left_out(df) == [2]


# --------------------------------------------------------------------------- amounts

@pytest.mark.parametrize("written, expected", [
    ("5", 5.0), ("5.05", 5.05), ("0.01", 0.01), ("1234.50", 1234.5),
    ("1,234.50", 1234.5), ("12,345", 12345.0), ("1,234,567.89", 1234567.89), (" 5.00 ", 5.0),
    (" 1,234.50 ", 1234.5),
])
def test_withdrawals_are_negative_and_deposits_are_positive(written, expected):
    df = clean(statement(
        ("05/01/2025", "OUT", written, "", ""),
        ("05/01/2025", "IN", "", written, ""),
    ))
    assert amounts(df) == [-expected, expected]


@pytest.mark.parametrize("written", ["abc", "$5.00", "12,34", "1,23.45", "1.234,50", "5.00 CR"])
@pytest.mark.parametrize("column", ["withdrawal", "deposit"])
def test_a_row_with_an_unreadable_amount_is_left_out(written, column):
    pair = (written, "") if column == "withdrawal" else ("", written)
    df = clean(statement(("05/01/2025", "BAD ROW", *pair, "POS"), GOOD_ROW))
    assert df["description"].tolist() == ["GOOD ROW"]
    assert left_out(df) == [2]


def test_rows_with_no_amount_are_dropped_without_being_reported():
    df = clean(statement(
        ("05/01/2025", "BLANK", "", "", "ADV"),
        ("05/01/2025", "SPACES", " ", "  ", "ADV"),
        ("05/01/2025", "ZERO", "0", "0.00", "ADV"),
        GOOD_ROW,
    ))
    assert df["description"].tolist() == ["GOOD ROW"]
    assert left_out(df) == []


def test_the_empty_amount_of_a_row_may_be_written_as_spaces():
    df = clean(statement(
        (" 05/01/2025 ", " OUT ", " 5.00 ", " ", " POS "),
        ("05/01/2025", "IN", "  ", "7.00", ""),
        (" ", " ", " ", " ", " "),
    ))
    assert amounts(df) == [-5.0, 7.0]
    assert left_out(df) == []


# ------------------------------------------------------------------ which lines failed

def test_line_numbers_are_those_of_the_file():
    text = (
        "\n\n"                                                                      # lines 1-2
        "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code\n"  # 3
        "05/01/2025,FIRST,1.00,,POS\n"                                              # 4
        "nope,BAD DATE,1.00,,POS\n"                                                 # 5
        "\n"                                                                        # 6
        ",,,,\n"                                                                    # 7
        "06/01/2025,BAD AMOUNT,abc,,POS\n"                                          # 8
        "07/01/2025,LAST,2.00,,POS\n"                                               # 9
    )
    for ending in ("\n", "\r\n"):
        df = clean(text.replace("\n", ending).encode())
        assert df["description"].tolist() == ["FIRST", "LAST"]
        assert left_out(df) == [5, 8]


@pytest.mark.parametrize("lines, words", [
    ([4], "line 4"),
    ([4, 9], "lines 4 and 9"),
    ([4, 9, 12], "lines 4, 9 and 12"),
    ([1, 2, 3, 4, 5, 6], "lines 1, 2, 3, 4, 5 and 6"),
    ([1, 2, 3, 4, 5, 6, 7], "lines 1, 2, 3, 4, 5 and 2 more"),
    (list(range(1, 31)), "lines 1, 2, 3, 4, 5 and 25 more"),
])
def test_lines_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# ---------------------------------------------------------------------- text and codes

@pytest.mark.parametrize("start", [b"", b"\n", b"\r\n\r\n"], ids=["none", "one blank line", "two"])
def test_a_byte_order_mark_is_ignored(start):
    assert len(clean(b"\xef\xbb\xbf" + start + statement(GOOD_ROW))) == 1


def test_text_is_kept_as_the_bank_wrote_it():
    """pandas would otherwise turn these into blanks, numbers or broken letters."""
    df = clean(statement(
        ("05/01/2025", "NA", "1.00", "", "001"),
        ("05/01/2025", "null", "1.00", "", "NA"),
        ("05/01/2025", "0012", "1.00", "", ""),
        ("05/01/2025", "CAFÉ, 茶", "1.00", "", ""),
    ))
    assert df["description"].tolist() == ["NA", "NULL", "0012", "CAFÉ, 茶"]
    assert df["transaction_code"].tolist()[:2] == ["001", "NA"]


def test_descriptions_and_codes_are_tidied():
    df = clean(statement(
        ("05/01/2025", "  Kopitiam  ", "1.00", "", " pos "),
        ("05/01/2025", "", "2.00", "", "  "),
    ))
    assert df["description"].tolist() == ["KOPITIAM", "UNKNOWN PAYEE"]
    assert df["transaction_code"].iloc[0] == "POS"
    assert df["transaction_code"].isna().tolist() == [False, True]


# --------------------------------------------------------------------- repeated rows

def test_every_transaction_has_its_own_identity():
    """The hash decides what counts as a duplicate, so any difference must change it."""
    rows = [
        ("05/01/2025", "BUS", "2.00", "", "POS"),
        ("05/01/2025", "BUS", "2.00", "", "POS"),   # the same trip twice on one day
        ("06/01/2025", "BUS", "2.00", "", "POS"),
        ("05/01/2025", "BUS", "2.01", "", "POS"),
        ("05/01/2025", "BUS", "", "2.00", "POS"),
        ("05/01/2025", "BUS 7", "2.00", "", "POS"),
    ]
    first, again = clean(statement(*rows)), clean(statement(*rows))
    assert first["transaction_hash"].nunique() == len(rows)
    assert first["transaction_hash"].tolist() == again["transaction_hash"].tolist()


# --------------------------------------------------------------------- rejected files

@pytest.mark.parametrize("data, reason", [
    (b"Name,Phone\nAlice,123\n", "Unsupported CSV format"),
    (b"just some text\n", "Unsupported CSV format"),
    (statement(), "no transactions"),
    (statement(("05/01/2025", "ADVICE", "", "", "ADV")), "no transactions"),
    (statement(("nope", "BAD", "1.00", "", "")), "no transactions.*line 2"),
    (statement(("nope", "BAD", "1.00", "", ""), ("05/01/2025", "BAD", "x", "", "")),
     "no transactions.*lines 2 and 3"),
    (b"Transaction Date,Withdrawal Amount,Transaction Code\n05/01/2025,1.00,POS\n", "Missing"),
], ids=["other file", "not a table", "heading only", "no amounts", "one bad row", "all bad rows",
        "missing columns"])
def test_files_that_cannot_be_imported_are_rejected_with_a_reason(data, reason):
    with pytest.raises(ValueError, match=f"(?s){reason}"):
        clean(data)


def test_an_empty_file_is_rejected():
    with pytest.raises(ValueError):
        clean(b"")


@pytest.mark.parametrize("rows", [
    "05/01/2025,SHOP,1.00,,POS,\n",
    "05/01/2025,SHOP,1.00,,POS,\n06/01/2025,SHOP,2.00,,POS,\n",
    "05/01/2025,SHOP,1.00,,POS\n06/01/2025,SHOP, 1,234.50,,POS\n",
], ids=["one row", "every row", "unquoted thousands"])
def test_rows_wider_than_the_heading_are_rejected(rows):
    """Read as they stand, their values would slide into the wrong columns."""
    with pytest.raises(ValueError, match="(?i)more columns|expected 5 fields"):
        clean((",".join(DBS_HEADING) + "\n" + rows).encode())


# ----------------------------------------------------------------------- other banks

@pytest.mark.parametrize("heading", [
    ["Transaction Date", "Description", "Withdrawals", "Deposits"],            # OCBC
    ["Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"],         # UOB
], ids=["OCBC", "UOB"])
def test_statements_of_the_other_supported_banks_are_read(heading):
    df = clean(statement(
        ("05/01/2025", "Kopitiam", "4.50", ""), ("06/01/2025", "Refund", "", "1,000.00"),
        heading=heading,
    ))
    assert dates(df) == ["2025-01-05", "2025-01-06"]
    assert amounts(df) == [-4.5, 1000.0]
    assert df["description"].tolist() == ["KOPITIAM", "REFUND"]
    assert df["transaction_code"].isna().all()


def test_a_text_stream_can_be_read_too():
    assert len(transform(extract(io.StringIO(statement(GOOD_ROW).decode())))) == 1
