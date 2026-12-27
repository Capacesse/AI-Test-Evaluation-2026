"""Reading a bank export: dates, amounts, unreadable rows, unsuitable files and merchant names."""

import datetime

import pytest

from support import DBS_HEADING, into, out, read, statement

from core.transformer import describe_lines, extract, transform


def only(content):
    """The single row of a statement."""
    rows = read(content)
    assert len(rows) == 1
    return rows.iloc[0]


def merchant(description):
    return only(statement(out("05/01/2025", description, "1.00")))["merchant_name"]


# --------------------------------------------------------------------- dates

@pytest.mark.parametrize("written, meant", [
    ("05/01/2025", "2025-01-05"),
    ("5/1/2025", "2025-01-05"),
    ("12/11/2025", "2025-11-12"),
    ("31/12/2025", "2025-12-31"),
    ("29/02/2024", "2024-02-29"),
    ("05 Jan 2025", "2025-01-05"),
    ("2025-01-05", "2025-01-05"),
    ("2025-11-12", "2025-11-12"),
    ("2025/01/05", "2025-01-05"),
    ("2025/11/12", "2025-11-12"),
])
def test_a_date_is_read_day_first_or_year_first(written, meant):
    row = only(statement(out(written, "KOPITIAM", "1.00")))
    assert row["transaction_date"] == meant
    assert row["year_month"] == meant[:7]


def test_every_day_of_a_year_is_read_correctly_in_every_format():
    days = [datetime.date(2024, 1, 1) + datetime.timedelta(days=n) for n in range(366)]
    for style in ("%d/%m/%Y", "%Y-%m-%d", "%Y/%m/%d"):
        rows = read(statement(*(out(d.strftime(style), "KOPITIAM", "1.00") for d in days)))
        assert rows["transaction_date"].tolist() == [d.isoformat() for d in days], style


def test_one_file_can_mix_date_formats():
    rows = read(statement(
        out("2025-02-03", "A", "1.00"), out("03/02/2025", "B", "1.00"), out("2025/02/03", "C", "1.00"),
    ))
    assert set(rows["transaction_date"]) == {"2025-02-03"}


# ------------------------------------------------------------------- amounts

def test_withdrawals_are_negative_and_deposits_positive():
    rows = read(statement(out("05/01/2025", "KOPITIAM", "4.50"), into("06/01/2025", "REFUND", "12.30")))
    assert rows["amount"].tolist() == [-4.50, 12.30]


@pytest.mark.parametrize("written, meant", [
    ("0.01", 0.01), ("45.30", 45.30), ("45", 45), (" 45.30 ", 45.30), ("1234.50", 1234.50),
    ("1,234.50", 1234.50), ("1,234", 1234), ("12,345,678.90", 12345678.90),
])
def test_amounts_are_read_exactly(written, meant):
    assert only(statement(out("05/01/2025", "A", written)))["amount"] == pytest.approx(-meant, abs=1e-6)
    assert only(statement(into("05/01/2025", "A", written)))["amount"] == pytest.approx(meant, abs=1e-6)


def test_rows_with_no_amount_are_dropped_without_being_called_unreadable():
    rows = read(statement(
        out("05/01/2025", "BALANCE BROUGHT FORWARD", ""),
        out("05/01/2025", "ZERO", "0.00"),
        out("05/01/2025", "KOPITIAM", "4.50"),
    ))
    assert rows["description"].tolist() == ["KOPITIAM"]
    assert rows.attrs["left_out"] == []


# ----------------------------------------------------------- unreadable rows

@pytest.mark.parametrize("date, amount", [
    ("31/02/2025", "1.00"), ("29/02/2025", "1.00"), ("2025-13-01", "1.00"), ("2025-02-30", "1.00"),
    ("not a date", "1.00"), ("", "1.00"), ("   ", "1.00"),
    ("05/01/2025", "abc"), ("05/01/2025", "12.3.4"), ("05/01/2025", "12,34"), ("05/01/2025", "1,2345.00"),
])
def test_an_unreadable_row_is_left_out_and_reported_and_the_rest_imported(date, amount):
    rows = read(statement(
        out("05/01/2025", "BEFORE", "1.00"), out(date, "BROKEN", amount), into("06/01/2025", "AFTER", "2.00"),
    ))
    assert rows["description"].tolist() == ["BEFORE", "AFTER"]
    assert rows["amount"].tolist() == [-1.00, 2.00]
    assert rows.attrs["left_out"] == [3]  # the heading is line 1


def test_an_unreadable_deposit_is_left_out_too():
    rows = read(statement(into("05/01/2025", "BROKEN", "2.0.0"), out("05/01/2025", "GOOD", "1.00")))
    assert rows["description"].tolist() == ["GOOD"]
    assert rows.attrs["left_out"] == [2]


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    lines = [
        "", "", ",".join(DBS_HEADING),   # lines 1 to 3
        "05/01/2025,GOOD,1.00,,",        # 4
        "",                              # 5
        "31/02/2025,BAD DATE,1.00,,",    # 6
        ",,,,",                          # 7
        "05/01/2025,NO AMOUNT,,,",       # 8
        "05/01/2025,BAD AMOUNT,x,,",     # 9
    ]
    rows = read("\n".join(lines).encode())
    assert rows["description"].tolist() == ["GOOD"]
    assert rows.attrs["left_out"] == [6, 9]


@pytest.mark.parametrize("lines, words", [
    ([4], "line 4"),
    ([4, 9], "lines 4 and 9"),
    ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
    ([2, 3, 4, 5, 6, 7, 8], "lines 2, 3, 4, 5, 6 and 2 more"),
    (list(range(2, 102)), "lines 2, 3, 4, 5, 6 and 95 more"),
])
def test_line_numbers_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# ---------------------------------------------------------- unsuitable files

@pytest.mark.parametrize("content", [
    b"", b"   \n\n", b"Name,Age\nAda,36\n", b"just some words", b"\x89PNG\r\n\x1a\n\x00\xff",
    b"Transaction Date,Description,Withdrawal Amount,Transaction Code\n05/01/2025,A,1.00,POS\n",
], ids=["empty", "blank", "other table", "text", "picture", "no deposit column"])
def test_a_file_that_is_not_a_statement_is_rejected(content):
    with pytest.raises(ValueError) as error:
        read(content)
    assert str(error.value)


def test_an_unsupported_file_is_named_as_such():
    with pytest.raises(ValueError, match="(?i)unsupported|not a supported"):
        read(b"Name,Age\nAda,36\n")


@pytest.mark.parametrize("rows", [
    [], [out("05/01/2025", "NO AMOUNT", "")], [("", "", "", "", "")],
], ids=["heading only", "no amounts", "blank rows"])
def test_a_statement_with_no_transactions_is_rejected(rows):
    with pytest.raises(ValueError, match="(?i)no transactions"):
        read(statement(*rows))


def test_a_statement_with_only_unreadable_rows_says_which_lines():
    with pytest.raises(ValueError, match="lines 2 and 3"):
        read(statement(out("31/02/2025", "A", "1.00"), out("05/01/2025", "B", "x")))


def test_rows_longer_than_the_heading_are_rejected_for_that_reason():
    content = (",".join(DBS_HEADING) + "\n05/01/2025,KOPITIAM,4.50,,POS,\n").encode()
    with pytest.raises(ValueError, match="(?i)column"):
        read(content)


def test_a_file_in_another_encoding_is_read_correctly_or_refused_but_never_garbled():
    content = statement(out("05/01/2025", "CAFÉ MÜLLER", "4.50")).decode().encode("latin-1")
    try:
        names = read(content)["description"].tolist()
    except ValueError:
        return
    assert names == ["CAFÉ MÜLLER"]


# --------------------------------------------------------- shapes of a file

def test_a_file_saved_by_excel_is_read():
    content = b"\xef\xbb\xbf" + statement(out("05/01/2025", "KOPITIAM", "4.50", "POS")).replace(b"\n", b"\r\n")
    row = only(content)
    assert (row["transaction_date"], row["amount"], row["transaction_code"]) == ("2025-01-05", -4.50, "POS")


def test_a_file_can_be_read_from_disk(tmp_path):
    path = tmp_path / "export.csv"
    path.write_bytes(statement(out("05/01/2025", "KOPITIAM", "4.50")))
    assert transform(extract(str(path)))["description"].tolist() == ["KOPITIAM"]


def test_columns_can_come_in_another_order_with_extras():
    content = (
        "Transaction Code,Balance,Deposit Amount,Withdrawal Amount,Description,Transaction Date\n"
        "POS,99.00,,4.50,KOPITIAM,05/01/2025\n"
    ).encode()
    row = only(content)
    assert (row["transaction_date"], row["description"], row["amount"]) == ("2025-01-05", "KOPITIAM", -4.50)


@pytest.mark.parametrize("heading", [
    ("Transaction Date", "Description", "Withdrawals", "Deposits"),
    ("Transaction Date", "Transaction Desc", "Withdrawal", "Deposit"),
], ids=["OCBC", "UOB"])
def test_ocbc_and_uob_statements_are_read(heading):
    rows = read(statement(
        ("05/01/2025", "KOPITIAM", "1,004.50", ""), ("06/01/2025", "REFUND", "", "2.00"), heading=heading,
    ))
    assert rows["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert rows["amount"].tolist() == [-1004.50, 2.00]


def test_codes_are_tidied_and_a_missing_code_is_not_text():
    rows = read(statement(out("05/01/2025", "A", "1.00", " pos "), out("05/01/2025", "B", "1.00", "  ")))
    assert rows["transaction_code"].iloc[0] == "POS"
    assert not isinstance(rows["transaction_code"].iloc[1], str)


@pytest.mark.parametrize("blank", ["", "    "])
def test_a_blank_description_still_gets_a_name(blank):
    row = only(statement(out("05/01/2025", blank, "1.00")))
    assert row["description"].strip() and row["merchant_name"].strip()


# ------------------------------------------------------------------- repeats

def test_identical_rows_in_one_file_are_separate_transactions():
    coffee = out("05/01/2025", "KOPITIAM", "1.50", "POS")
    rows = read(statement(coffee, coffee, coffee))
    assert rows["transaction_hash"].nunique() == 3


@pytest.mark.parametrize("other", [
    out("06/01/2025", "KOPITIAM", "1.50"), out("05/01/2025", "KOPITIAM", "1.51"),
    into("05/01/2025", "KOPITIAM", "1.50"), out("05/01/2025", "KOPITIAM 2", "1.50"),
], ids=["date", "amount", "direction", "description"])
def test_rows_that_differ_get_different_fingerprints(other):
    rows = read(statement(out("05/01/2025", "KOPITIAM", "1.50"), other))
    assert rows["transaction_hash"].nunique() == 2


# ------------------------------------------------------------ merchant names

@pytest.mark.parametrize("description, name", [
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    ("GRAB* A-7XK2PQ9 SI SGP 01JAN 5264-7110-0000-0000", "GRAB"),
    ("GRAB*FOOD A-7XK2PQ9 SI SGP 01JAN 5264-7110-0000-0000", "GRAB FOOD"),
    ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
    ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
    ("ANYTIME FITNESS PTE LTD", "ANYTIME FITNESS"),
    ("12345678 KOPITIAM", "KOPITIAM"),
    ("KOPITIAM SG", "KOPITIAM"),
    ("KOPITIAM #0042", "KOPITIAM"),
    ("TOAST   BOX", "TOAST BOX"),
])
def test_card_and_reference_numbers_are_removed(description, name):
    assert merchant(description) == name


@pytest.mark.parametrize("names, one_name", [
    (["NTUC FAIRPRICE", "FAIRPRICE XTRA JURONG", "FAIRPRICE FINEST"], "FAIRPRICE"),
    (["GRABFOOD", "GRAB FOOD", "GRAB*FOOD"], "GRAB FOOD"),
    (["GRAB CAR", "GRAB TAXI", "GRAB RIDE"], "GRAB TRANSPORT"),
    (["MCDONALDS", "MCDONALD S", "MCDONALD'S"], "MCDONALD'S"),
    (["COMFORTDELGRO", "COMFORT TAXI", "CDG TAXI"], "COMFORT DELGRO"),
    (["APPLE.COM/BILL", "APPLE COM BILL"], "APPLE.COM"),
])
def test_different_spellings_of_a_merchant_become_one(names, one_name):
    assert {merchant(name) for name in names} == {one_name}


def test_the_same_shop_on_different_days_and_cards_is_one_merchant():
    names = {
        merchant(f"KOPITIAM JURONG SI SGP {day} {card}")
        for day in ("02JAN", "28FEB") for card in ("5264-7110-0000-0000", "4111-1111-1111-1111 123456")
    }
    assert names == {"KOPITIAM JURONG"}


def test_the_banks_own_description_is_kept_beside_the_merchant_name():
    description = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    assert only(statement(out("05/01/2025", description, "1.00")))["description"] == description


@pytest.mark.parametrize("name", [
    "DE'LONGHI", "CAFÉ MÜLLER", "拉面馆", "BUBBLE TEA 🧋", 'THE "BEST" SHOP', "A, B AND C", "<B>BOLD</B>",
])
def test_unusual_characters_survive(name):
    row = only(statement(out("05/01/2025", name, "1.00")))
    assert row["description"] == name
    assert row["merchant_name"] == name


def test_a_very_long_description_is_kept_and_given_a_short_name():
    row = only(statement(out("05/01/2025", "X" * 5000, "1.00")))
    assert len(row["description"]) == 5000
    assert 0 < len(row["merchant_name"]) <= 100
