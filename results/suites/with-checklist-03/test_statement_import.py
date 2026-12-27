"""Reading and cleaning a bank export: core/transformer.py."""

from io import BytesIO

import pytest
from support import HEADING, SAMPLE, read_statement, statement

from core.transformer import extract, transform


def one(date="05/01/2025", description="KOUFU", out="1.00", in_="", code="POS"):
    """Import a single row and return it."""
    result = read_statement((date, description, out, in_, code))
    assert len(result) == 1
    return result.iloc[0]


def import_text(text: str, encoding="utf-8"):
    return transform(extract(BytesIO(text.encode(encoding))))


# ── dates ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "written, expected",
    [
        ("05/01/2025", "2025-01-05"),   # day first, both numbers could be the month
        ("5/1/2025", "2025-01-05"),
        ("11/12/2024", "2024-12-11"),
        ("28/02/2025", "2025-02-28"),
        ("29/02/2024", "2024-02-29"),   # leap day
        ("31/12/2025", "2025-12-31"),
        ("2025-01-05", "2025-01-05"),   # year first
        ("2025/01/05", "2025-01-05"),
        ("2025-12-11", "2025-12-11"),
        ("2025/11/12", "2025-11-12"),
    ],
)
def test_dates_are_read_day_first_or_year_first(written, expected):
    row = one(date=written)
    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_date_formats_can_be_mixed_in_one_file():
    result = read_statement(
        ("2025-03-04", "A", "1", "", "POS"),
        ("04/03/2025", "B", "1", "", "POS"),
        ("2025/03/04", "C", "1", "", "POS"),
        ("25/03/2025", "D", "1", "", "POS"),
    )
    assert result["transaction_date"].tolist() == ["2025-03-04"] * 3 + ["2025-03-25"]


@pytest.mark.parametrize(
    "bad", ["", "soon", "31/02/2025", "2025-02-30", "2025-13-01", "29/02/2025", "00/01/2025"]
)
def test_a_row_with_an_unreadable_date_is_left_out(bad):
    result = read_statement((bad, "BAD", "1", "", "POS"), ("05/01/2025", "GOOD", "2", "", "POS"))
    assert result["description"].tolist() == ["GOOD"]
    assert result.attrs["left_out"] == [2]


# ── amounts ─────────────────────────────────────────────────────────────────

def test_withdrawals_are_negative_and_deposits_positive():
    result = read_statement(
        ("05/01/2025", "PAID OUT", "45.30", "", "POS"),
        ("06/01/2025", "PAID IN", "", "3500.00", "IBG"),
    )
    assert result["amount"].tolist() == pytest.approx([-45.30, 3500.00])


@pytest.mark.parametrize(
    "written, expected",
    [
        ("1,234.50", 1234.50),
        ("1,234", 1234.0),
        ("12,345.67", 12345.67),
        ("1,234,567.89", 1234567.89),
        ("0.01", 0.01),
        ("1000000", 1000000.0),
        (" 7.25 ", 7.25),
    ],
)
def test_amounts_may_use_commas_for_thousands(written, expected):
    assert one(out=written)["amount"] == pytest.approx(-expected)
    assert one(out="", in_=written)["amount"] == pytest.approx(expected)


@pytest.mark.parametrize("bad", ["abc", "12.3.4", "1,23", "12,34.50", "ten", "--"])
def test_a_row_with_an_unreadable_amount_is_left_out(bad):
    """A misplaced comma must not turn 1,23 into 123."""
    for out, in_ in [(bad, ""), ("", bad)]:
        result = read_statement(
            ("05/01/2025", "BAD", out, in_, "POS"), ("05/01/2025", "GOOD", "2", "", "POS")
        )
        assert result["description"].tolist() == ["GOOD"]
        assert result.attrs["left_out"] == [2]


def test_rows_with_no_amount_are_dropped_without_a_warning():
    result = read_statement(
        ("05/01/2025", "NO AMOUNT", "", "", "POS"),
        ("05/01/2025", "ZERO", "0.00", "0.00", "POS"),
        ("05/01/2025", "KEPT", "2", "", "POS"),
    )
    assert result["description"].tolist() == ["KEPT"]
    assert result.attrs["left_out"] == []


# ── which lines were left out ───────────────────────────────────────────────

def test_left_out_lines_are_numbered_as_in_the_file():
    """Line 1 is the heading, and blank lines count, so the owner can find the row."""
    result = import_text(
        f"\n\n{HEADING}\n"           # lines 1-3
        "05/01/2025,GOOD,1,,POS\n"   # 4
        "nope,BAD DATE,1,,POS\n"     # 5
        "\n"                         # 6
        "06/01/2025,ALSO GOOD,1,,\n" # 7
        "06/01/2025,BAD AMOUNT,x,,\n"  # 8
    )
    assert result["description"].tolist() == ["GOOD", "ALSO GOOD"]
    assert result.attrs["left_out"] == [5, 8]


def test_a_file_with_only_unreadable_rows_is_rejected_and_names_the_lines():
    with pytest.raises(ValueError) as error:
        read_statement(("nope", "A", "1", "", "POS"), ("05/01/2025", "B", "x", "", "POS"))
    assert "2" in str(error.value) and "3" in str(error.value)


# ── files that are not a statement ──────────────────────────────────────────

@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"   \n\n",
        b"hello, this is not a statement",
        b"name,age\nAlex,30\n",
        (HEADING + "\n").encode(),                                    # heading only
        statement(("05/01/2025", "A", "", "", "POS")),                # nothing with an amount
        bytes(range(256)),                                            # not text at all
        HEADING.replace(",Deposit Amount", "").encode() + b"\n05/01/2025,A,1,POS\n",
        HEADING.replace("Transaction Date,", "").encode() + b"\nA,1,,POS\n",
        HEADING.replace(",Description", "").encode() + b"\n05/01/2025,1,,POS\n",
    ],
    ids=["empty", "blank", "words", "other csv", "heading only", "no amounts", "binary",
         "no deposits", "no dates", "no descriptions"],
)
def test_unsupported_or_empty_files_are_rejected_with_a_reason(content):
    with pytest.raises(ValueError) as error:
        transform(extract(BytesIO(content)))
    assert str(error.value).strip()


def test_rows_longer_than_the_heading_are_rejected_instead_of_shifting_columns():
    """An unquoted 1,234.50 adds a column. Reading on would store the wrong amount."""
    with pytest.raises(ValueError):
        import_text(f"{HEADING}\n05/01/2025,A,1,234.50,,POS\n")


# ── text ────────────────────────────────────────────────────────────────────

def test_a_file_can_be_read_from_a_path_or_an_upload():
    from_path = transform(extract(str(SAMPLE)))
    from_upload = transform(extract(BytesIO(SAMPLE.read_bytes())))
    assert len(from_path) == 13
    assert from_path.to_dict("list").keys() == from_upload.to_dict("list").keys()
    assert from_path["transaction_hash"].tolist() == from_upload["transaction_hash"].tolist()


def test_windows_files_with_a_byte_order_mark_are_read():
    text = f"\ufeff{HEADING}\r\n05/01/2025,KOUFU,1.50,,POS\r\nbad,KOUFU,1.50,,POS\r\n"
    result = import_text(text)
    assert result["amount"].tolist() == [-1.50]
    assert result.attrs["left_out"] == [3]


def test_accents_apostrophes_emoji_commas_and_quotes_survive():
    text = "CAFÉ O'BRIEN ☕, \"THE BEST\" 咖啡"
    row = one(description=text)
    assert row["description"] == text
    assert row["merchant_name"] == text


def test_words_that_look_like_missing_values_are_kept():
    result = read_statement(
        *[("05/01/2025", word, "1", "", "POS") for word in ("NA", "NULL", "NONE", "NAN")]
    )
    assert result["description"].tolist() == ["NA", "NULL", "NONE", "NAN"]


def test_spaces_around_values_and_lower_case_codes_are_tidied():
    row = one(date=" 05/01/2025 ", description="  koufu  ", out=" 3.20 ", code=" pos ")
    assert row["transaction_date"] == "2025-01-05"
    assert row["description"] == "KOUFU"
    assert row["amount"] == pytest.approx(-3.20)
    assert row["transaction_code"] == "POS"


@pytest.mark.parametrize("blank", ["", "    "])
def test_a_blank_description_still_gets_a_name(blank):
    row = one(description=blank)
    assert row["description"].strip()
    assert row["merchant_name"].strip()


def test_a_very_long_description_is_kept_and_its_merchant_name_is_cut():
    text = "LONG NAME " * 500
    row = one(description=text)
    assert row["description"] == text.strip()
    assert 0 < len(row["merchant_name"]) <= 45


# ── merchant names ──────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "description, merchant",
    [
        # the examples in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # the same shapes with other numbers
        ("GRAB*A-7XK9QWERTY SI SGP 02JAN 5264-7110-1234-5678 000000", "GRAB"),
        ("GRAB* GPC-123456789012 SI SGP 31DEC 4119-1100-9999-0000", "GRAB"),
        ("GRAB*FOOD SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
        ("GOOGLE*YOUTUBEPREMIUM SI SGP 11JAN 5264-7110-0000-0000 000000", "YOUTUBE PREMIUM"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        # numbers in front of or behind the name, and company endings
        ("123456 KOUFU PTE LTD", "KOUFU"),
        ("KOUFU #0412", "KOUFU"),
        ("KOUFU SG", "KOUFU"),
        # one name for the branches of one merchant
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000", "FAIRPRICE"),
        ("NTUC FAIRPRICE FINEST BEDOK", "FAIRPRICE"),
        ("MCDONALDS (KAP)", "MCDONALD'S"),
        ("APPLE.COM/BILL SI SGP 01JAN 5264-7110-0000-0000", "APPLE.COM"),
        # nothing to clean
        ("KOUFU", "KOUFU"),
        ("SINGAPORE POWER SERVICES", "SINGAPORE POWER SERVICES"),
    ],
)
def test_card_and_reference_numbers_are_removed_from_merchant_names(description, merchant):
    row = one(description=description)
    assert row["merchant_name"] == merchant
    assert row["description"] == description, "the bank's own text must stay as it was"


# ── repeated transactions ───────────────────────────────────────────────────

def test_two_identical_purchases_on_one_day_are_both_kept():
    coffee = ("05/01/2025", "KOUFU", "1.80", "", "POS")
    result = read_statement(coffee, coffee, coffee)
    assert len(result) == 3
    assert result["transaction_hash"].is_unique


def test_the_same_row_gets_the_same_fingerprint_in_any_file():
    first = read_statement(("05/01/2025", "KOUFU", "1234.50", "", "POS"))
    again = read_statement(
        ("01/01/2025", "OTHER", "1", "", "POS"),
        ("2025-01-05", " koufu ", "1,234.50", "", "POS"),   # same payment, written differently
    )
    assert first["transaction_hash"].iloc[0] == again["transaction_hash"].iloc[1]


@pytest.mark.parametrize(
    "other",
    [
        ("06/01/2025", "KOUFU", "1.80", "", "POS"),
        ("05/01/2025", "KOPITIAM", "1.80", "", "POS"),
        ("05/01/2025", "KOUFU", "1.81", "", "POS"),
        ("05/01/2025", "KOUFU", "", "1.80", "POS"),
    ],
    ids=["date", "description", "amount", "direction"],
)
def test_a_different_payment_gets_a_different_fingerprint(other):
    result = read_statement(("05/01/2025", "KOUFU", "1.80", "", "POS"), other)
    assert result["transaction_hash"].is_unique


# ── other banks the importer recognises ─────────────────────────────────────

@pytest.mark.parametrize(
    "heading",
    [
        "Transaction Date,Description,Withdrawals,Deposits",       # OCBC
        "Transaction Date,Transaction Desc,Withdrawal,Deposit",    # UOB
    ],
    ids=["OCBC", "UOB"],
)
def test_ocbc_and_uob_statements_are_read(heading):
    result = import_text(f"{heading}\n05/01/2025,KOUFU,2.50,\n06/01/2025,SALARY,,100\n")
    assert result["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert result["amount"].tolist() == [-2.50, 100.0]
    assert result["transaction_code"].isna().all()
