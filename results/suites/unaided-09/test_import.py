"""Reading a bank statement (core/transformer.py): dates, amounts, bad rows, merchant names."""

from io import BytesIO

import pytest

from core.transformer import describe_lines, extract, transform

HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"


def statement(*rows: str, heading: str = HEADING) -> BytesIO:
    """A CSV export as the upload box hands it over. The heading is line 1."""
    return BytesIO("\n".join([heading, *rows]).encode("utf-8"))


def read(*rows: str, heading: str = HEADING):
    return transform(extract(statement(*rows, heading=heading)))


def dates(table) -> list[str]:
    return [str(d)[:10] for d in table["transaction_date"]]


# --- dates -------------------------------------------------------------------


@pytest.mark.parametrize(
    "written, expected",
    [
        ("05/01/2025", "2025-01-05"),  # 5 January, never 1 May
        ("13/01/2025", "2025-01-13"),
        ("31/12/2024", "2024-12-31"),
        ("2025-01-05", "2025-01-05"),
        ("2025-01-13", "2025-01-13"),
        ("2025/01/05", "2025-01-05"),
        ("2025/12/11", "2025-12-11"),
    ],
)
def test_dates_are_read_day_first_or_year_first(written, expected):
    assert dates(read(f"{written},CORNER SHOP,5.00,,POS")) == [expected]


def test_each_date_is_read_by_its_own_style_when_a_file_mixes_them():
    table = read(
        "05/01/2025,A,1.00,,POS",
        "2025-02-06,B,1.00,,POS",
        "2025/03/07,C,1.00,,POS",
        "28/02/2025,D,1.00,,POS",
        "04/03/2025,E,1.00,,POS",
    )
    assert dates(table) == ["2025-01-05", "2025-02-06", "2025-03-07", "2025-02-28", "2025-03-04"]


# --- amounts -----------------------------------------------------------------


@pytest.mark.parametrize(
    "withdrawal, deposit, expected",
    [
        ("45.30", "", -45.30),
        ("", "3500.00", 3500.00),
        ("0.05", "", -0.05),
        ("20.00", "0.00", -20.00),
        ("0.00", "20.00", 20.00),
        ('"1,234.50"', "", -1234.50),
        ("", '"1,234,567.89"', 1234567.89),
        ('"12,000"', "", -12000.00),
        (" 7.50 ", " ", -7.50),
    ],
)
def test_withdrawals_are_negative_and_deposits_positive(withdrawal, deposit, expected):
    table = read(f"05/01/2025,CORNER SHOP,{withdrawal},{deposit},POS")
    assert table["amount"].tolist() == [pytest.approx(expected)]


def test_rows_with_no_amount_are_dropped_without_a_warning():
    table = read(
        "05/01/2025,OPENING BALANCE,,,",
        "05/01/2025,FREE GIFT,0.00,0.00,POS",
        "06/01/2025,CORNER SHOP,5.00,,POS",
    )
    assert table["description"].tolist() == ["CORNER SHOP"]
    assert table.attrs["left_out"] == []


# --- rows that cannot be read ------------------------------------------------


def test_unreadable_rows_are_left_out_and_their_lines_reported():
    table = read(
        "05/01/2025,FIRST,1.00,,POS",  # line 2
        "someday,BAD DATE,2.00,,POS",  # line 3
        "06/01/2025,BAD WITHDRAWAL,abc,,POS",  # line 4
        "07/01/2025,SECOND,3.00,,POS",  # line 5
        "08/01/2025,BAD DEPOSIT,,12.3.4,POS",  # line 6
        "31/02/2025,NO SUCH DAY,4.00,,POS",  # line 7
        "2025-13-01,NO SUCH MONTH,4.00,,POS",  # line 8
        ",NO DATE,5.00,,POS",  # line 9
        "09/01/2025,THIRD,,6.00,POS",  # line 10
    )
    assert table["description"].tolist() == ["FIRST", "SECOND", "THIRD"]
    assert table["amount"].tolist() == [-1.00, -3.00, 6.00]
    assert table.attrs["left_out"] == [3, 4, 6, 7, 8, 9]


@pytest.mark.parametrize("amount", ["1,23", "12,34.50", "1.234,50", "1,2345"])
def test_an_amount_with_misplaced_commas_is_reported_and_not_guessed(amount):
    table = read(
        f'05/01/2025,ODD AMOUNT,"{amount}",,POS',
        "06/01/2025,CORNER SHOP,5.00,,POS",
    )
    assert table["description"].tolist() == ["CORNER SHOP"]
    assert table.attrs["left_out"] == [2]


def test_reported_lines_match_a_text_editor_when_the_file_has_blank_lines():
    lines = [
        "",  # line 1
        "",  # line 2
        HEADING,  # line 3
        "05/01/2025,FIRST,1.00,,POS",  # line 4
        "",  # line 5
        ",,,,",  # line 6
        "someday,BAD DATE,2.00,,POS",  # line 7
        "06/01/2025,SECOND,3.00,,POS",  # line 8
        "",  # line 9
    ]
    table = transform(extract(BytesIO("\n".join(lines).encode())))
    assert table["description"].tolist() == ["FIRST", "SECOND"]
    assert table.attrs["left_out"] == [7]


@pytest.mark.parametrize(
    "lines, expected",
    [
        ([3], "line 3"),
        ([3, 5], "lines 3 and 5"),
        ([2, 3, 4], "lines 2, 3 and 4"),
        ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
        ([2, 3, 4, 5, 6, 7, 9], "lines 2, 3, 4, 5, 6 and 2 more"),
        (list(range(2, 102)), "lines 2, 3, 4, 5, 6 and 95 more"),
    ],
)
def test_lines_are_described_in_words(lines, expected):
    assert describe_lines(lines) == expected


# --- files that are rejected -------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [
        "name,age\nAnn,30\n",
        "just some text",
        "Transaction Date,Description,Amount\n05/01/2025,SHOP,5.00\n",
    ],
)
def test_a_file_that_is_not_a_supported_statement_is_rejected(content):
    with pytest.raises(ValueError, match="(?i)unsupported"):
        transform(extract(BytesIO(content.encode())))


def test_a_statement_that_lacks_a_needed_column_is_rejected_and_the_column_named():
    source = statement("05/01/2025,SHOP,5.00,POS",
                       heading="Transaction Date,Description,Withdrawal Amount,Transaction Code")
    with pytest.raises(ValueError, match="deposit"):
        transform(extract(source))


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [",,,,", ""],
        ["05/01/2025,OPENING BALANCE,,,", "05/01/2025,FREE GIFT,0.00,,POS"],
    ],
    ids=["heading only", "blank rows", "no amounts"],
)
def test_a_statement_without_transactions_is_rejected(rows):
    with pytest.raises(ValueError, match="no transactions"):
        read(*rows)


def test_a_statement_with_only_unreadable_rows_is_rejected_and_the_lines_named():
    with pytest.raises(ValueError, match="no transactions.*lines 2 and 4"):
        read("someday,SHOP,5.00,,POS", "05/01/2025,NOTHING,,,", "06/01/2025,SHOP,abc,,POS")


def test_an_empty_file_is_rejected():
    with pytest.raises(ValueError):
        transform(extract(BytesIO(b"")))


def test_rows_wider_than_the_heading_are_rejected_instead_of_shifting_columns():
    with pytest.raises(ValueError, match="more columns"):
        read("05/01/2025,SHOP,5.00,,POS,EXTRA")


# --- file formats ------------------------------------------------------------


def test_a_statement_is_read_the_same_from_disk_and_from_an_upload(tmp_path):
    source = statement("05/01/2025,CORNER SHOP,5.00,,POS", "someday,BAD,1.00,,POS")
    path = tmp_path / "export.csv"
    path.write_bytes(source.getvalue())
    from_disk, from_upload = transform(extract(str(path))), transform(extract(source))
    assert from_disk.to_dict("records") == from_upload.to_dict("records")
    assert from_disk.attrs["left_out"] == from_upload.attrs["left_out"] == [3]


def test_a_file_saved_by_excel_on_windows_is_read():
    text = f"{HEADING}\r\n05/01/2025,CAFÉ ROUGE,5.00,,POS\r\n"
    table = transform(extract(BytesIO(text.encode("utf-8-sig"))))  # byte order mark and CRLF
    assert dates(table) == ["2025-01-05"]
    assert table["description"].tolist() == ["CAFÉ ROUGE"]


@pytest.mark.parametrize(
    "heading",
    [
        "Transaction Date,Description,Withdrawals,Deposits",  # OCBC
        "Transaction Date,Transaction Desc,Withdrawal,Deposit",  # UOB
    ],
    ids=["OCBC", "UOB"],
)
def test_ocbc_and_uob_statements_are_supported_too(heading):
    table = read('05/01/2025,SPOTIFY,"1,009.90",', "06/01/2025,SALARY CREDIT,,3000.00", heading=heading)
    assert dates(table) == ["2025-01-05", "2025-01-06"]
    assert table["amount"].tolist() == [-1009.90, 3000.00]
    assert table["merchant_name"].tolist() == ["SPOTIFY", "SALARY CREDIT"]


def test_transaction_codes_are_tidied_and_may_be_missing():
    table = read("05/01/2025,A,1.00,, pos ", "06/01/2025,B,1.00,,")
    code, no_code = table["transaction_code"]
    assert code == "POS"
    assert not isinstance(no_code, str)


def test_a_transaction_without_a_description_is_kept():
    table = read("05/01/2025,,5.00,,POS")
    assert table["amount"].tolist() == [-5.00]
    assert table["merchant_name"].iloc[0].strip() != ""


# --- telling transactions apart ----------------------------------------------


def test_identical_rows_in_one_file_are_separate_transactions():
    table = read(*["05/01/2025,KOPITIAM,3.50,,POS"] * 3)
    assert table["transaction_hash"].nunique() == 3


def test_a_transaction_is_recognised_again_however_it_is_written():
    first = read("05/01/2025,Kopitiam,1234.50,,POS")
    again = read('2025-01-05, KOPITIAM ,"1,234.50",0.00,pos')
    assert first["transaction_hash"].tolist() == again["transaction_hash"].tolist()


def test_a_different_date_amount_sign_or_description_is_a_different_transaction():
    table = read(
        "05/01/2025,KOPITIAM,3.50,,POS",
        "06/01/2025,KOPITIAM,3.50,,POS",
        "05/01/2025,KOPITIAM,3.51,,POS",
        "05/01/2025,KOPITIAM,,3.50,POS",
        "05/01/2025,STARBUCKS,3.50,,POS",
    )
    assert table["transaction_hash"].nunique() == 5


# --- merchant names ----------------------------------------------------------


@pytest.mark.parametrize(
    "description, merchant",
    [
        # The table in ABOUT.md
        ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
        ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
        ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
        # More of the bank's formats
        ("GRAB* A-7XK2LMABCD SI SGP 25MAR 5264-7110-1234-5678 918273", "GRAB"),
        ("NETFLIX.COM SI SGP 09JAN 5264-7110-0000-0000 000000", "NETFLIX.COM"),
        ("WATSONS SINGAPORE SI SGP 08JAN 5264-7110-0000-0000 000000", "WATSONS"),
        ("12345678 ACME TRADING", "ACME TRADING"),
        ("ACME TRADING #12345", "ACME TRADING"),
        ("ACME TRADING PTE LTD", "ACME TRADING"),
        ("  Acme   Trading  ", "ACME TRADING"),
        # One name for each spelling of a merchant
        ("GRAB*FOOD A-123 SI SGP 25MAR 5264-7110-0000-0000", "GRAB FOOD"),
        ("GRABFOOD", "GRAB FOOD"),
        ("GRAB CAR", "GRAB TRANSPORT"),
        ("MCDONALDS JURONG SI SGP 01JAN 5264-7110-0000-0000", "MCDONALD'S"),
        ("NTUC FAIRPRICE CO-OP", "FAIRPRICE"),
        ("FAIRPRICE XTRA JURONG SI SGP 02JAN 5264-7110-0000-0000 000000", "FAIRPRICE"),
        ("COMFORTDELGRO TAXI", "COMFORT DELGRO"),
        ("SP SERVICES LTD", "SINGAPORE POWER"),
        ("APPLE.COM/BILL SI SGP 01FEB 5264-7110-0000-0000", "APPLE.COM"),
    ],
)
def test_merchant_names_are_cleaned(description, merchant):
    assert read(f"05/01/2025,{description},5.00,,POS")["merchant_name"].tolist() == [merchant]


def test_visits_to_one_merchant_share_a_name_whatever_the_date_and_card():
    table = read(
        "05/01/2025,KOPITIAM TAMPINES SI SGP 04JAN 5264-7110-1234-5678 918273,3.50,,POS",
        "09/02/2025,KOPITIAM TAMPINES SI SGP 08FEB 5264-7110-8765-4321 445566,4.10,,POS",
        "09/02/2025,KOPITIAM TAMPINES SGP 09FEB 5264-7110-8765-4321,4.20,,",
    )
    assert set(table["merchant_name"]) == {"KOPITIAM TAMPINES"}


def test_the_bank_description_is_kept_for_the_log():
    description = "GRAB* GPC-000000000000 SI SGP 05JAN 5264-7110-0000-0000 000000"
    assert read(f"05/01/2025,{description},5.00,,")["description"].tolist() == [description]
