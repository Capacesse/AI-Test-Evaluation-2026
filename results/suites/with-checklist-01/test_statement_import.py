"""Reading a bank statement: dates, amounts, line numbers, odd text and odd files."""

from io import BytesIO

import pandas as pd
import pytest

from helpers import DBS_HEADING, read, statement

from core.transformer import describe_lines, extract, transform

GOOD = "20/01/2025,GOOD SHOP,2.00,,POS"


# ── Dates ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("written, expected", [
    ("05/01/2025", "2025-01-05"),   # day first
    ("5/1/2025", "2025-01-05"),
    ("31/12/2024", "2024-12-31"),
    ("29/02/2024", "2024-02-29"),   # leap day
    ("2025-01-05", "2025-01-05"),   # year first
    ("2025/01/05", "2025-01-05"),
    ("2025-12-01", "2025-12-01"),   # the day must not swap with the month
    ("2025/02/03", "2025-02-03"),
    ("2025-05-13", "2025-05-13"),
])
def test_dates_are_read_day_first_or_year_first(written, expected):
    assert read(f"{written},SHOP,1.00,,POS")["transaction_date"].tolist() == [expected]


def test_one_file_can_mix_date_styles():
    df = read("13/01/2025,A,1,,POS", "2025-02-03,B,1,,POS", "04/03/2025,C,1,,POS", "2025/04/05,D,1,,POS")
    assert df["transaction_date"].tolist() == ["2025-01-13", "2025-02-03", "2025-03-04", "2025-04-05"]


def test_month_label_follows_the_date():
    df = read("31/01/2025,A,1,,POS", "01/02/2025,B,1,,POS")
    assert df["year_month"].tolist() == ["2025-01", "2025-02"]


@pytest.mark.parametrize("written", [
    "31/02/2025", "29/02/2025", "2025-02-30", "2025-13-01", "99/99/9999", "pending", "",
])
def test_a_row_with_an_unreadable_date_is_left_out_and_reported(written):
    df = read(f"{written},SHOP,1.00,,POS", GOOD)
    assert df["description"].tolist() == ["GOOD SHOP"]
    assert df.attrs["left_out"] == [2]


# ── Amounts ──────────────────────────────────────────────────────────────────

def test_withdrawals_are_negative_and_deposits_positive():
    df = read("05/01/2025,SHOP,12.30,,POS", "06/01/2025,PAY,,45.60,IBG")
    assert df["amount"].tolist() == [-12.30, 45.60]


@pytest.mark.parametrize("written, value", [
    ("1234.50", 1234.50),
    ('"1,234.50"', 1234.50),
    ('"1,234,567.89"', 1234567.89),
    ('"1,234"', 1234.00),
    ("0.05", 0.05),
    ("  7.25  ", 7.25),
    ("12", 12.00),
])
def test_amount_styles(written, value):
    df = read(f"05/01/2025,OUT,{written},,POS", f"05/01/2025,IN,,{written},IBG")
    assert df["amount"].tolist() == [-value, value]
    assert df.attrs["left_out"] == []


@pytest.mark.parametrize("written", ["abc", "$5.00", "SGD 5", "(5.00)", "nan", "1 000.00", '"12,34.50"', '"1,23"'])
@pytest.mark.parametrize("column", ["withdrawal", "deposit"])
def test_a_row_with_an_unreadable_amount_is_left_out_and_reported(written, column):
    amounts = f"{written}," if column == "withdrawal" else f",{written}"
    df = read(GOOD, f"05/01/2025,SHOP,{amounts},POS")
    assert df["description"].tolist() == ["GOOD SHOP"]
    assert df.attrs["left_out"] == [3]


def test_rows_with_no_amount_are_dropped_without_a_warning():
    df = read("05/01/2025,NOTHING,,,POS", "05/01/2025,ZERO,0.00,,POS", "05/01/2025,ZEROS,0,0,POS", GOOD)
    assert df["description"].tolist() == ["GOOD SHOP"]
    assert df.attrs["left_out"] == []


# ── Line numbers the user is told ────────────────────────────────────────────

def test_line_numbers_count_the_heading_and_blank_lines():
    df = read(
        "05/01/2025,A,1,,POS",   # line 2
        "",                      # line 3
        ",,,,",                  # line 4
        "bad,B,1,,POS",          # line 5
        "",                      # line 6
        "05/01/2025,C,x,,POS",   # line 7
        "05/01/2025,D,1,,POS",   # line 8
    )
    assert df["description"].tolist() == ["A", "D"]
    assert df.attrs["left_out"] == [5, 7]


def test_line_numbers_allow_for_blank_lines_above_the_heading():
    df = transform(extract(BytesIO(b"\n\n" + statement("bad,B,1,,POS", GOOD))))
    assert df.attrs["left_out"] == [4]


@pytest.mark.parametrize("lines, words", [
    ([3], "line 3"),
    ([3, 5], "lines 3 and 5"),
    ([2, 3, 5, 8, 13, 21], "lines 2, 3, 5, 8, 13 and 21"),
    ([2, 3, 5, 8, 13, 21, 34], "lines 2, 3, 5, 8, 13 and 2 more"),
    (list(range(2, 102)), "lines 2, 3, 4, 5, 6 and 95 more"),
])
def test_lines_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# ── Text ─────────────────────────────────────────────────────────────────────

def test_descriptions_are_trimmed_and_upper_case():
    assert read("05/01/2025,  Kopi Shop  ,1,,POS")["description"].tolist() == ["KOPI SHOP"]


def test_a_description_of_only_spaces_becomes_unknown_payee():
    df = read("05/01/2025,   ,1,,POS")
    assert df["description"].tolist() == ["UNKNOWN PAYEE"]
    assert df["merchant_name"].tolist() == ["UNKNOWN PAYEE"]


@pytest.mark.parametrize("text", ["NA", "NULL", "NAN", "NONE", "N/A"])
def test_words_that_look_like_missing_values_are_kept(text):
    assert read(f"05/01/2025,{text},1,,POS")["description"].tolist() == [text]


@pytest.mark.parametrize("text", [
    "CAFÉ ÉLAN", "お茶の店 🍜", "TOAST & JAM'S", "<SCRIPT>ALERT(1)</SCRIPT>",
    "ROBERT'); DROP TABLE TRANSACTIONS;--", 'THE "BEST" SHOP', "ONE, TWO",
])
def test_unusual_text_is_kept_exactly(text):
    cell = '"' + text.replace('"', '""') + '"'
    assert read(f"05/01/2025,{cell},1,,POS")["description"].tolist() == [text]


def test_very_long_text_is_kept_and_the_merchant_name_is_shortened():
    long_text = "LONG NAME " * 500
    df = read(f"05/01/2025,{long_text},1,,POS")
    assert df["description"].tolist() == [long_text.strip()]
    assert 0 < len(df["merchant_name"][df.index[0]]) <= 45


def test_codes_are_trimmed_and_upper_case_and_may_be_blank():
    codes = read("05/01/2025,A,1,, pos ", "05/01/2025,B,1,,", "05/01/2025,C,1,,007")["transaction_code"].tolist()
    assert codes[0] == "POS"
    assert pd.isna(codes[1])
    assert codes[2] == "007"


# ── Telling transactions apart ───────────────────────────────────────────────

def test_the_same_purchase_twice_in_a_day_counts_twice():
    df = read(*["05/01/2025,KOPI,1.50,,POS"] * 3)
    assert len(df) == 3
    assert df["transaction_hash"].nunique() == 3


def test_a_transaction_is_recognised_however_it_is_written():
    ids = {
        read(row)["transaction_hash"].iloc[0]
        for row in (
            '05/01/2025,Kopi Shop,"1,234.50",,POS',
            "2025-01-05, KOPI SHOP ,1234.5,,POS",
            "2025/01/05,kopi shop,1234.50,,",
        )
    }
    assert len(ids) == 1


@pytest.mark.parametrize("other", [
    "06/01/2025,KOPI,1.50,,POS",    # date
    "05/01/2025,KOPI,1.51,,POS",    # amount
    "05/01/2025,KOPI,,1.50,POS",    # direction
    "05/01/2025,KOPI 2,1.50,,POS",  # description
])
def test_different_transactions_are_told_apart(other):
    df = read("05/01/2025,KOPI,1.50,,POS", other)
    assert df["transaction_hash"].nunique() == 2


# ── Kinds of file ────────────────────────────────────────────────────────────

def test_a_file_on_disk_reads_the_same_as_an_upload(tmp_path):
    path = tmp_path / "statement.csv"
    path.write_bytes(statement(GOOD))
    pd.testing.assert_frame_equal(extract(str(path)), extract(BytesIO(statement(GOOD))))


@pytest.mark.parametrize("change", [
    lambda b: b"\xef\xbb\xbf" + b,            # Excel's marker at the start
    lambda b: b.replace(b"\n", b"\r\n"),      # Windows line ends
    lambda b: b.rstrip(b"\n"),                # no final line end
], ids=["byte-order-mark", "windows-lines", "no-final-newline"])
def test_files_saved_by_other_programs(change):
    df = transform(extract(BytesIO(change(statement("bad,B,1,,POS", GOOD)))))
    assert df["description"].tolist() == ["GOOD SHOP"]
    assert df["transaction_code"].tolist() == ["POS"]
    assert df.attrs["left_out"] == [2]


def test_columns_may_come_in_any_order_with_extras():
    df = read(
        "99.00,POS,,1.50,KOPI,05/01/2025",
        heading="Balance,Transaction Code,Deposit Amount,Withdrawal Amount,Description,Transaction Date",
    )
    assert df[["transaction_date", "amount", "description", "transaction_code"]].values.tolist() == [
        ["2025-01-05", -1.5, "KOPI", "POS"]
    ]


@pytest.mark.parametrize("heading", [
    "Transaction Date,Description,Withdrawals,Deposits",        # OCBC
    "Transaction Date,Transaction Desc,Withdrawal,Deposit",     # UOB
], ids=["ocbc", "uob"])
def test_other_supported_banks(heading):
    df = read("05/01/2025,KOPI,1.50,", "06/01/2025,REFUND,,2.50", heading=heading)
    assert df[["transaction_date", "amount", "description"]].values.tolist() == [
        ["2025-01-05", -1.5, "KOPI"], ["2025-01-06", 2.5, "REFUND"],
    ]
    assert df["transaction_code"].isna().all()


@pytest.mark.parametrize("content, reason", [
    (b"Name,Phone\nAda,123\n", "Unsupported"),
    (b"Just some words.\n", "Unsupported"),
    (b"Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n05/01/2025,1,,POS\n", "description"),
    (statement(), "no transactions"),
    (statement("05/01/2025,SHOP,,,POS"), "no transactions"),
    (statement("bad,A,1,,POS", "05/01/2025,B,x,,POS"), "no transactions.*lines 2 and 3"),
    (statement("05/01/2025,SHOP,1,,POS,EXTRA"), "more columns"),
], ids=["other-csv", "text", "missing-column", "heading-only", "no-amounts", "all-unreadable", "extra-cells"])
def test_unusable_files_are_rejected_with_the_reason(content, reason):
    with pytest.raises(ValueError, match=f"(?is){reason}"):
        transform(extract(BytesIO(content)))


@pytest.mark.parametrize("content", [
    b"", b"  \n\n", b"PK\x03\x04\xff\xfe\x00", statement(GOOD).decode().encode("utf-16"),
    statement(GOOD, "05/01/2025,SHOP,1,,POS,EXTRA,EXTRA"),
], ids=["empty", "blank", "binary", "utf-16", "uneven-rows"])
def test_unreadable_files_are_rejected(content):
    # The dashboard shows the user every ValueError, so that is the kind to raise.
    with pytest.raises(ValueError):
        transform(extract(BytesIO(content)))


def test_a_long_statement_is_read_in_full():
    df = read(*(f"{1 + i % 28:02d}/{1 + i % 12:02d}/2025,SHOP {i},{i + 1}.25,,POS" for i in range(3000)))
    assert len(df) == 3000
    assert df["transaction_hash"].is_unique
    assert df["amount"].sum() == pytest.approx(-(3000 * 3001 / 2 + 3000 * 0.25))


def test_the_heading_names_match_the_documented_export():
    assert DBS_HEADING.split(",") == [
        "Transaction Date", "Description", "Withdrawal Amount", "Deposit Amount", "Transaction Code",
    ]
