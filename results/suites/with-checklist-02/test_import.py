"""Reading and cleaning a bank statement: dates, amounts, text and files that must be refused."""

import re

import pytest
from support import COLUMNS, read, statement

from core.transformer import describe_lines


def dates(df) -> list[str]:
    return [str(value)[:10] for value in df["transaction_date"]]


def one_row(date="05/01/2025", description="KOPITIAM", withdrawal="4.50", deposit="", code="POS"):
    return read(statement((date, description, withdrawal, deposit, code)))


# Dates

@pytest.mark.parametrize("written", ["05/01/2025", "5/1/2025", "2025-01-05", "2025/01/05"])
def test_a_date_is_read_day_first_or_year_first(written):
    assert dates(one_row(date=written)) == ["2025-01-05"]


def test_every_date_in_a_file_keeps_its_own_day_and_month():
    written = ["12/11/2025", "13/01/2025", "31/12/2024", "29/02/2024", "2025-03-04", "2025/12/10", "01/02/2025"]
    df = read(statement(*[(d, f"SHOP {i}", "1.00", "", "POS") for i, d in enumerate(written)]))
    assert dates(df) == [
        "2025-11-12", "2025-01-13", "2024-12-31", "2024-02-29", "2025-03-04", "2025-12-10", "2025-02-01",
    ]


# Amounts

def test_withdrawals_are_negative_and_deposits_are_positive():
    df = read(statement(
        ("05/01/2025", "KOPITIAM", "4.50", "", "POS"),
        ("06/01/2025", "SALARY", "", "3500.00", "IBG"),
    ))
    assert df["amount"].tolist() == [-4.5, 3500.0]


@pytest.mark.parametrize("written, value", [
    ("1,234.50", 1234.5), ("1,234,567.89", 1234567.89), ("12,000", 12000), ("0.05", 0.05), (" 45.30 ", 45.3),
])
def test_amounts_may_use_commas_for_thousands(written, value):
    df = read(statement(
        ("05/01/2025", "OUT", written, "", "POS"),
        ("06/01/2025", "IN", "", written, "ICT"),
    ))
    assert df["amount"].tolist() == pytest.approx([-value, value])


def test_rows_with_no_amount_are_dropped_without_a_warning():
    df = read(statement(
        ("05/01/2025", "BLANK", "", "", ""),
        ("05/01/2025", "ZERO", "0.00", "", "POS"),
        ("05/01/2025", "ZEROS", "0.00", "0.00", "POS"),
        ("05/01/2025", "KOPITIAM", "4.50", "0.00", "POS"),
    ))
    assert df["description"].tolist() == ["KOPITIAM"]
    assert df.attrs["left_out"] == []


# Rows that cannot be read

def test_unreadable_rows_are_left_out_and_their_lines_are_reported():
    df = read(statement(
        ("05/01/2025", "FIRST", "1.00", "", "POS"),          # line 2
        ("31/02/2025", "NO SUCH DAY", "2.00", "", "POS"),    # line 3
        ("06/01/2025", "NOT A NUMBER", "abc", "", "POS"),    # line 4
        ("", "NO DATE", "3.00", "", "POS"),                  # line 5
        ("07/01/2025", "BAD DEPOSIT", "", "12.3.4", ""),     # line 6
        ("2025-13-01", "NO SUCH MONTH", "5.00", "", "POS"),  # line 7
        ("08/01/2025", "LAST", "", "4.00", "ICT"),           # line 8
    ))
    assert df["description"].tolist() == ["FIRST", "LAST"]
    assert df["amount"].tolist() == [-1.0, 4.0]
    assert df.attrs["left_out"] == [3, 4, 5, 6, 7]


@pytest.mark.parametrize("written", ["1,23", "1.234,50", "12 dollars"])
def test_an_unclear_amount_is_never_guessed(written):
    df = read(statement(
        ("05/01/2025", "UNCLEAR", written, "", "POS"), ("06/01/2025", "CLEAR", "2.00", "", "POS"),
    ))
    assert df["description"].tolist() == ["CLEAR"]
    assert df.attrs["left_out"] == [2]


def test_line_numbers_count_blank_lines():
    heading, good, bad = statement(
        ("05/01/2025", "GOOD", "1.00", "", "POS"), ("someday", "BAD", "2.00", "", "POS"),
    ).splitlines()
    df = read(b"\n".join([b"", b"", heading, good, b"", b",,,,", bad, b""]))
    assert df["description"].tolist() == ["GOOD"]
    assert df.attrs["left_out"] == [7]


def test_the_list_of_lines_is_readable():
    assert re.findall(r"\d+", describe_lines([4])) == ["4"]
    assert re.findall(r"\d+", describe_lines([4, 9])) == ["4", "9"]
    assert re.findall(r"\d+", describe_lines([2, 3, 4, 5, 6, 7])) == ["2", "3", "4", "5", "6", "7"]


def test_a_long_list_of_lines_is_cut_short_with_the_right_count():
    *shown, more = map(int, re.findall(r"\d+", describe_lines(list(range(2, 32)))))
    assert shown == list(range(2, 2 + len(shown)))
    assert len(shown) + more == 30


# Text

@pytest.mark.parametrize("text", [
    "O'BRIEN & SÖNS CAFÉ", "拉面馆 RAMEN 😀", "<B>BOLD</B> <SCRIPT>ALERT(1)</SCRIPT>",
    "X'); DROP TABLE TRANSACTIONS;--", 'SAY "HI", BOB',
])
def test_unusual_text_is_kept_as_it_was_written(text):
    assert one_row(description=text)["description"].tolist() == [text]


def test_a_very_long_description_is_kept_in_full():
    df = one_row(description="LONG NAME " * 500 + "END")
    assert df["description"].tolist() == ["LONG NAME " * 500 + "END"]
    assert df["merchant_name"].tolist()[0].startswith("LONG NAME")


def test_a_blank_description_still_gets_a_merchant():
    df = read(statement(("05/01/2025", "", "1.00", "", ""), ("06/01/2025", "   ", "2.00", "", "")))
    assert df["amount"].tolist() == [-1.0, -2.0]
    assert all(name.strip() for name in df["merchant_name"])
    assert all(text.strip() for text in df["description"])


def test_transaction_codes_are_tidied():
    df = read(statement(
        ("05/01/2025", "A", "1.00", "", " pos "), ("05/01/2025", "B", "1.00", "", "ICT"), ("05/01/2025", "C", "1.00", "", ""),
    ))
    codes = df["transaction_code"].tolist()
    assert codes[:2] == ["POS", "ICT"]
    assert not isinstance(codes[2], str)


@pytest.mark.parametrize("change", [
    lambda data: b"\xef\xbb\xbf" + data,
    lambda data: data.replace(b"\n", b"\r\n"),
    lambda data: b"\n\n" + data,
    lambda data: data + b"\n\n",
], ids=["byte order mark", "windows line ends", "blank lines first", "blank lines last"])
def test_harmless_differences_in_the_file_do_not_matter(change):
    rows = [("05/01/2025", "CAFÉ", "1.00", "", "POS"), ("06/01/2025", "SHOP", "2.00", "", "POS")]
    df = read(change(statement(*rows)))
    assert df["description"].tolist() == ["CAFÉ", "SHOP"]
    assert df["amount"].tolist() == [-1.0, -2.0]
    assert df.attrs["left_out"] == []


def test_a_file_on_disk_is_read_like_an_upload(tmp_path):
    from core.transformer import extract, transform

    data = statement(("05/01/2025", "CAFÉ", "1.00", "", "POS"))
    path = tmp_path / "export.csv"
    path.write_bytes(data)
    assert transform(extract(str(path))).to_dict("records") == read(data).to_dict("records")


# Files that must be refused

REFUSED = {
    "another kind of table": b"Name,Age\nBob,3\n",
    "not a table": b"Dear customer, thank you for banking with us.\n",
    "empty": b"",
    "only blank lines": b"\n\n\n",
    "a picture": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe\x00",
    "only the heading": statement(),
    "no amounts at all": statement(("05/01/2025", "BALANCE", "", "", "")),
    "nothing readable": statement(("someday", "SHOP", "1.00", "", "POS")),
    "no date column": statement(("05/01/2025", "SHOP", "1.00", "", "POS")).replace(b"Transaction Date", b"When"),
    "no deposit column": statement(("05/01/2025", "SHOP", "1.00", "", "POS")).replace(b"Deposit Amount", b"Balance"),
    "more columns than headings": (",".join(COLUMNS) + "\n05/01/2025,SHOP,1.00,,POS,EXTRA\n").encode(),
}


@pytest.mark.parametrize("name", REFUSED)
def test_a_file_that_cannot_be_used_is_refused_with_a_reason(name):
    with pytest.raises(ValueError) as refusal:
        read(REFUSED[name])
    assert str(refusal.value).strip()


def test_a_file_with_nothing_readable_says_which_lines_are_wrong():
    with pytest.raises(ValueError) as refusal:
        read(statement(("someday", "SHOP", "1.00", "", "POS"), ("05/01/2025", "SHOP", "abc", "", "POS")))
    assert re.findall(r"\d+", str(refusal.value)) == ["2", "3"]


@pytest.mark.parametrize("columns", [
    "Transaction Date,Description,Withdrawals,Deposits",
    "Transaction Date,Transaction Desc,Withdrawal,Deposit",
], ids=["OCBC", "UOB"])
def test_the_other_supported_banks_are_read(columns):
    df = read(f"{columns}\n05/01/2025,KOPITIAM,4.50,\n06/01/2025,SALARY,,100.00\n".encode())
    assert dates(df) == ["2025-01-05", "2025-01-06"]
    assert df["amount"].tolist() == [-4.5, 100.0]
    assert df["description"].tolist() == ["KOPITIAM", "SALARY"]


# Merchant names

CARD = "SGP 25MAR 5264-7110-0000-0000"


@pytest.mark.parametrize("description, merchant", [
    (f"GRAB* GPC-000000000000 SI {CARD}", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    (f"GRAB*A-7XK2PQ9 {CARD}", "GRAB"),
    (f"GRAB* A-7XK2PQ9 {CARD}", "GRAB"),
    (f"GRAB*FOOD {CARD}", "GRAB FOOD"),
    (f"UNIQLO {CARD}", "UNIQLO"),
    ("123456 KOPITIAM", "KOPITIAM"),
    ("SHOPEE SINGAPORE PTE LTD", "SHOPEE"),
    ("KOPITIAM", "KOPITIAM"),
    ("O'BRIEN CAFÉ", "O'BRIEN CAFÉ"),
])
def test_card_and_reference_numbers_are_removed_from_the_merchant(description, merchant):
    assert one_row(description=description)["merchant_name"].tolist() == [merchant]


@pytest.mark.parametrize("first, second", [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB* GPC-999999999999 SI SGP 02APR 4119-0000-0000-1234"),
    ("NTUC FAIRPRICE SGP 25MAR 5264", "FAIRPRICE XTRA JURONG SI SGP 02JAN 5264"),
    ("MCDONALDS SGP 25MAR 5264", "MCDONALD'S SGP 26MAR 5264"),
    ("kopitiam", "KOPITIAM"),
])
def test_one_merchant_written_two_ways_is_still_one_merchant(first, second):
    df = read(statement(("05/01/2025", first, "1.00", "", ""), ("06/01/2025", second, "2.00", "", "")))
    assert df["merchant_name"].nunique() == 1


def test_different_merchants_stay_apart():
    names = ["GRAB", "GRAB*FOOD", "SHOPEE", "SHEIN", "KOPITIAM", "KOI"]
    df = read(statement(*[("05/01/2025", name, "1.00", "", "") for name in names]))
    assert df["merchant_name"].nunique() == len(names)
