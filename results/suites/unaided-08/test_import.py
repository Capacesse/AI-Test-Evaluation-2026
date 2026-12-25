"""
Reading a bank statement: `extract` and `transform` in core/transformer.py.

The expected values come from ABOUT.md, or from reading a statement line by eye.
They are written out in full, never worked out with the app's own code.
"""

import re
from io import BytesIO

import pytest

from core.transformer import describe_lines, extract, transform

DBS_HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


def read(*lines, heading=DBS_HEADING):
    """Read a statement with this heading and these lines, as an upload does."""
    text = "\n".join([heading, *lines]) + "\n"
    return transform(extract(BytesIO(text.encode("utf-8"))))


def one(line):
    """Read a statement that has a single line, and return that transaction."""
    result = read(line)
    assert len(result) == 1
    return result.iloc[0]


# ── Columns ──────────────────────────────────────────────────────────────────


def test_each_value_lands_in_the_right_column():
    result = read(
        "05/01/2025,Corner Shop,12.50,,POS",
        "06/02/2025,Salary Credit,,3500.00,IBG",
    )
    columns = [
        "transaction_date", "year_month", "amount",
        "description", "transaction_code", "merchant_name",
    ]
    assert result[columns].values.tolist() == [
        ["2025-01-05", "2025-01", -12.50, "CORNER SHOP", "POS", "CORNER SHOP"],
        ["2025-02-06", "2025-02", 3500.00, "SALARY CREDIT", "IBG", "SALARY CREDIT"],
    ]


def test_columns_are_found_by_name_and_not_by_position():
    result = read(
        "POS,,12.50,Corner Shop,05/01/2025",
        heading="Transaction Code,Deposit Amount,Withdrawal Amount,Description,Transaction Date",
    )
    row = result.iloc[0]
    assert (row["transaction_date"], row["amount"]) == ("2025-01-05", -12.50)
    assert (row["description"], row["transaction_code"]) == ("CORNER SHOP", "POS")


def test_transaction_code_is_trimmed_and_upper_case():
    assert one("05/01/2025,Corner Shop,1.00,, pos ")["transaction_code"] == "POS"


def test_blank_transaction_code_is_empty_and_not_text():
    code = one("05/01/2025,Corner Shop,1.00,,")["transaction_code"]
    assert not isinstance(code, str)


def test_blank_description_still_gives_a_transaction():
    row = one("05/01/2025,,1.00,,POS")
    assert row["amount"] == -1.00
    assert row["merchant_name"].strip() != ""


# ── Dates ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "written, expected",
    [
        # The three forms in ABOUT.md
        ("05/01/2025", "2025-01-05"),
        ("2025-01-05", "2025-01-05"),
        ("2025/01/05", "2025-01-05"),
        # Day and month could be swapped without any error
        ("03/04/2025", "2025-04-03"),
        ("2025-03-04", "2025-03-04"),
        ("2025/03/04", "2025-03-04"),
        ("12/11/2025", "2025-11-12"),
        ("2025-12-11", "2025-12-11"),
        ("2025/12/11", "2025-12-11"),
        # The day cannot be a month
        ("25/12/2025", "2025-12-25"),
        ("2025-12-25", "2025-12-25"),
        ("2025/12/25", "2025-12-25"),
        # Edges of the month and year
        ("31/12/2024", "2024-12-31"),
        ("01/01/2025", "2025-01-01"),
        ("29/02/2024", "2024-02-29"),
        # No leading zeros, and stray spaces
        ("5/1/2025", "2025-01-05"),
        (" 05/01/2025 ", "2025-01-05"),
    ],
)
def test_date_is_read(written, expected):
    row = one(f"{written},Corner Shop,1.00,,POS")
    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_one_statement_may_mix_the_date_forms():
    result = read(
        "2025-03-04,A,1.00,,POS",
        "03/04/2025,B,1.00,,POS",
        "2025/05/06,C,1.00,,POS",
        "25/12/2025,D,1.00,,POS",
    )
    assert result["transaction_date"].tolist() == [
        "2025-03-04", "2025-04-03", "2025-05-06", "2025-12-25",
    ]


# ── Amounts ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "written, expected",
    [
        ("12.50", 12.50),
        ("7", 7.00),
        ("0.05", 0.05),
        ("1234.50", 1234.50),
        ("1,234.50", 1234.50),
        ("1,000", 1000.00),
        ("12,345.67", 12345.67),
        ("1,234,567.89", 1234567.89),
        (" 12.50 ", 12.50),
    ],
)
def test_amount_is_read_as_a_withdrawal_or_a_deposit(written, expected):
    withdrawal = one(f'05/01/2025,Corner Shop,"{written}",,POS')
    deposit = one(f'05/01/2025,Corner Shop,,"{written}",POS')
    assert withdrawal["amount"] == pytest.approx(-expected)
    assert deposit["amount"] == pytest.approx(expected)


@pytest.mark.parametrize("empty", [",", "0.00,", ",0.00", "0,0", " , "])
def test_row_with_no_amount_is_dropped_without_a_warning(empty):
    result = read(
        "05/01/2025,Balance brought forward," + empty + ",",
        "06/01/2025,Corner Shop,1.00,,POS",
    )
    assert result["description"].tolist() == ["CORNER SHOP"]
    assert result.attrs["left_out"] == []


# ── Rows that cannot be read ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "date",
    ["someday", "", "31/02/2025", "32/01/2025", "2025-02-30", "2025-13-01", "2025/13/01"],
)
def test_row_with_an_unreadable_date_is_left_out(date):
    result = read(
        "05/01/2025,Before,1.00,,POS",
        f"{date},Broken,2.00,,POS",
        "07/01/2025,After,3.00,,POS",
    )
    assert result["description"].tolist() == ["BEFORE", "AFTER"]
    assert result.attrs["left_out"] == [3]


@pytest.mark.parametrize("column", ["withdrawal", "deposit"])
@pytest.mark.parametrize("amount", ["abc", "12.3.4", "12,34", "1.234,50", "12 or 13"])
def test_row_with_an_unreadable_amount_is_left_out(amount, column):
    cells = f'"{amount}",' if column == "withdrawal" else f',"{amount}"'
    result = read(
        "05/01/2025,Before,1.00,,POS",
        f"06/01/2025,Broken,{cells},POS",
        "07/01/2025,After,3.00,,POS",
    )
    assert result["description"].tolist() == ["BEFORE", "AFTER"]
    assert result.attrs["left_out"] == [3]


def test_one_unreadable_amount_is_enough_to_leave_a_row_out():
    result = read("05/01/2025,Before,1.00,,POS", "06/01/2025,Broken,abc,5.00,POS")
    assert result["description"].tolist() == ["BEFORE"]
    assert result.attrs["left_out"] == [3]


def test_every_unreadable_row_is_reported():
    result = read(
        "someday,A,1.00,,POS",
        "05/01/2025,B,1.00,,POS",
        "06/01/2025,C,abc,,POS",
        "07/01/2025,D,1.00,,POS",
        "someday,E,,abc,POS",
    )
    assert result["description"].tolist() == ["B", "D"]
    assert result.attrs["left_out"] == [2, 4, 6]


def test_nothing_is_reported_when_every_row_is_read():
    assert read("05/01/2025,A,1.00,,POS").attrs["left_out"] == []


@pytest.mark.parametrize(
    "lines, numbers",
    [
        ([4], ["4"]),
        ([3, 5], ["3", "5"]),
        ([2, 3, 7], ["2", "3", "7"]),
    ],
)
def test_message_names_the_lines(lines, numbers):
    assert re.findall(r"\d+", describe_lines(lines)) == numbers


def test_message_about_many_lines_names_the_first_and_counts_the_rest():
    *named, more = [int(n) for n in re.findall(r"\d+", describe_lines(list(range(2, 42))))]
    assert named == list(range(2, 2 + len(named)))
    assert len(named) + more == 40


def test_line_numbers_match_the_file_when_it_has_blank_lines():
    text = "\n".join([
        "",                             # line 1
        "",
        DBS_HEADING,                    # line 3
        "05/01/2025,A,1.00,,POS",
        "",
        ",,,,",
        "someday,B,1.00,,POS",          # line 7
        "08/01/2025,C,1.00,,POS",
        "",
    ])
    result = transform(extract(BytesIO(text.encode())))
    assert result["description"].tolist() == ["A", "C"]
    assert result.attrs["left_out"] == [7]


# ── Files that are rejected ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "lines, reason",
    [
        pytest.param(["Name,Age", "Ann,30"], "(?i)unsupported|not supported", id="not a statement"),
        pytest.param([DBS_HEADING], "(?i)no transactions", id="heading only"),
        pytest.param(
            [DBS_HEADING, "05/01/2025,Balance,,,"], "(?i)no transactions", id="no amounts",
        ),
        pytest.param(
            [DBS_HEADING, "someday,A,1.00,,POS", "06/01/2025,B,abc,,POS"],
            r"(?i)no transactions.*\b2\b.*\b3\b", id="no readable rows",
        ),
        pytest.param(
            ["Transaction Date,Description,Withdrawal Amount,Transaction Code",
             "05/01/2025,A,1.00,POS"],
            "(?i)deposit", id="missing column",
        ),
        pytest.param([DBS_HEADING, "05/01/2025,A,1.00,,POS,extra"], "(?i)column", id="extra cell"),
        pytest.param([""], None, id="empty file"),
    ],
)
def test_file_is_rejected_with_the_reason(lines, reason):
    text = "\n".join(lines)
    with pytest.raises(ValueError, match=reason):
        transform(extract(BytesIO(text.encode())))


# ── Files that are accepted ──────────────────────────────────────────────────


def test_file_on_disk_reads_the_same_as_an_upload(tmp_path):
    text = f"{DBS_HEADING}\n05/01/2025,Café,1.00,,POS\n"
    path = tmp_path / "statement.csv"
    path.write_text(text, encoding="utf-8")
    from_disk = transform(extract(str(path)))
    assert from_disk["description"].tolist() == ["CAFÉ"]
    assert from_disk.equals(transform(extract(BytesIO(text.encode("utf-8")))))


def test_file_saved_by_excel_is_accepted():
    text = f"{DBS_HEADING}\r\n05/01/2025,Corner Shop,1.00,,POS\r\n"
    result = transform(extract(BytesIO(text.encode("utf-8-sig"))))
    assert result["transaction_date"].tolist() == ["2025-01-05"]


def test_comma_inside_a_quoted_description_is_kept():
    assert one('05/01/2025,"Smith, Jones",1.00,,POS')["description"] == "SMITH, JONES"


@pytest.mark.parametrize(
    "heading",
    [
        pytest.param("Transaction Date,Description,Withdrawals,Deposits", id="OCBC"),
        pytest.param("Transaction Date,Transaction Desc,Withdrawal,Deposit", id="UOB"),
    ],
)
def test_other_supported_banks(heading):
    result = read('05/01/2025,Corner Shop,"1,012.50",', "06/01/2025,Refund,,3.00", heading=heading)
    assert result[["transaction_date", "amount", "description"]].values.tolist() == [
        ["2025-01-05", -1012.50, "CORNER SHOP"],
        ["2025-01-06", 3.00, "REFUND"],
    ]


# ── Telling transactions apart ───────────────────────────────────────────────


def test_reading_a_statement_again_gives_the_same_ids():
    lines = ["05/01/2025,A,1.00,,POS", "05/01/2025,A,1.00,,POS", "06/01/2025,B,2.00,,POS"]
    first, second = read(*lines), read(*lines)
    assert first["transaction_hash"].tolist() == second["transaction_hash"].tolist()


def test_different_transactions_get_different_ids():
    ids = read(
        "05/01/2025,Corner Shop,1.00,,POS",
        "06/01/2025,Corner Shop,1.00,,POS",     # another date
        "05/01/2025,Corner Shop,1.01,,POS",     # another amount
        "05/01/2025,Corner Shop,,1.00,POS",     # another direction
        "05/01/2025,Corner Stop,1.00,,POS",     # another description
        "05/01/2025,Corner Shop,1.00,,POS",     # bought twice on one day
        "05/01/2025,Corner Shop,1.00,,POS",     # and a third time
    )["transaction_hash"]
    assert ids.is_unique


def test_ids_do_not_depend_on_the_other_rows_of_the_statement():
    earlier = read("05/01/2025,A,1.00,,POS", "06/01/2025,B,2.00,,POS")
    later = read(
        "07/01/2025,C,3.00,,POS", "06/01/2025,B,2.00,,POS", "someday,X,1.00,,POS",
        "05/01/2025,A,1.00,,POS",
    )
    assert set(earlier["transaction_hash"]) < set(later["transaction_hash"])


def test_ids_match_the_ones_already_stored_in_existing_databases():
    """If these ids change, importing an old statement again adds every row twice."""
    ids = read(
        "05/01/2025,A,1.00,,POS", "05/01/2025,A,1.00,,POS", '06/01/2025,Pay,,"1,234.50",IBG',
    )["transaction_hash"]
    assert ids.tolist() == ["19392089a76e7d12", "3675f84026176975", "60cfc7a75de0a5f9"]


# ── Merchant names ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "description, merchant",
    [
        # The table in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # Other forms of card and reference numbers
        ("GRAB*A-8YFF9ABC SI SGP 02JAN 5264-7110-0000-0000 000000", "GRAB"),
        ("GRAB*FOOD A-123 SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("KOPITIAM SGP 01DEC 5264-7110-0000-0000", "KOPITIAM"),
        ("12345678 KOPITIAM", "KOPITIAM"),
        ("KOPITIAM #12345", "KOPITIAM"),
        ("KOPITIAM SG", "KOPITIAM"),
        ("KOPITIAM PTE LTD", "KOPITIAM"),
        # One shop under several names
        ("NTUC FAIRPRICE", "FAIRPRICE"),
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000", "FAIRPRICE"),
        ("FAIRPRICE FINEST", "FAIRPRICE"),
        ("GRABFOOD", "GRAB FOOD"),
        ("APPLE.COM/BILL SI SGP 09JAN 5264-7110-0000-0000", "APPLE.COM"),
        ("MCDONALDS", "MCDONALD'S"),
        # Names with nothing to remove
        ("SINGAPORE POWER SERVICES", "SINGAPORE POWER SERVICES"),
        ("7-ELEVEN", "7-ELEVEN"),
        ("4FINGERS", "4FINGERS"),
        ("Corner   Shop", "CORNER SHOP"),
    ],
)
def test_merchant_name_is_cleaned(description, merchant):
    row = one(f"05/01/2025,{description},1.00,,POS")
    assert row["merchant_name"] == merchant


def test_bank_description_is_kept_in_full():
    description = "GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000"
    assert one(f"05/01/2025,{description},1.00,,POS")["description"] == description


def test_one_shop_is_one_merchant_whatever_the_card_or_day():
    result = read(
        "25/03/2025,GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000,1.00,,",
        "26/03/2025,GRAB* GPC-111111111111 SI SGP 26MAR 4119-1100-0000-1234,2.00,,",
        "27/04/2025,GRAB*A-7XK2 SI SGP 27APR 4119-1100-0000-1234 000000,3.00,,",
    )
    assert set(result["merchant_name"]) == {"GRAB"}
