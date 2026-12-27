"""Reading a bank export: dates, amounts, line numbers, rejected files and names."""

from io import BytesIO

import pytest
from helpers import CARD, HEADING, read, statement

from core.transformer import describe_lines, extract, transform


# --- Dates -----------------------------------------------------------------

@pytest.mark.parametrize("written, expected", [
    ("05/01/2025", "2025-01-05"),
    ("5/1/2025", "2025-01-05"),
    ("05-01-2025", "2025-01-05"),
    ("31/01/2025", "2025-01-31"),
    ("12/11/2025", "2025-11-12"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2025-1-5", "2025-01-05"),
    ("20250105", "2025-01-05"),
    ("2025-11-12", "2025-11-12"),
    ("2025/12/31", "2025-12-31"),
])
def test_dates_are_day_first_or_year_first(written, expected):
    assert read(f"{written},SHOP,1.00,,POS")["transaction_date"].tolist() == [expected]


def test_one_file_may_mix_both_ways_of_writing_a_date():
    result = read(
        "05/01/2025,A,1.00,,POS",
        "2025-01-06,B,1.00,,POS",
        "2025/01/07,C,1.00,,POS",
        "28/01/2025,D,1.00,,POS",
    )
    assert result["transaction_date"].tolist() == [
        "2025-01-05", "2025-01-06", "2025-01-07", "2025-01-28",
    ]


# --- Amounts ---------------------------------------------------------------

def test_withdrawals_are_negative_and_deposits_are_positive():
    result = read("05/01/2025,SHOP,45.30,,POS", "06/01/2025,SALARY,,3500.00,IBG")
    assert result["amount"].tolist() == pytest.approx([-45.30, 3500.00])


@pytest.mark.parametrize("written, expected", [
    ("1,234.50", 1234.50),
    ("1,234,567.89", 1234567.89),
    ("12,000", 12000.00),
    ("1234.50", 1234.50),
    ("7", 7.00),
    (" 7.05 ", 7.05),
])
def test_amounts_may_use_commas_for_thousands(written, expected):
    result = read(f'05/01/2025,SHOP,"{written}",,POS', f'06/01/2025,PAY,,"{written}",IBG')
    assert result["amount"].tolist() == pytest.approx([-expected, expected])


def test_rows_with_no_amount_are_dropped_without_a_complaint():
    result = read(
        "05/01/2025,NOTE ONLY,,,POS",
        "05/01/2025,ZERO,0.00,0.00,POS",
        "05/01/2025,SHOP,1.00,,POS",
    )
    assert result["description"].tolist() == ["SHOP"]
    assert result.attrs["left_out"] == []


# --- Rows that cannot be read ----------------------------------------------

@pytest.mark.parametrize("bad_row", [
    "31/02/2025,BAD,1.00,,POS",
    "2025-13-01,BAD,1.00,,POS",
    "Total,BAD,1.00,,POS",
    ",BAD,1.00,,POS",
    "05/01/2025,BAD,abc,,POS",
    "05/01/2025,BAD,,abc,POS",
    "05/01/2025,BAD,S$45.00,,POS",
    '05/01/2025,BAD,"12,34",,POS',
    '05/01/2025,BAD,"1,234,50",,POS',
])
def test_an_unreadable_row_is_left_out_and_the_rest_are_kept(bad_row):
    result = read("04/01/2025,FIRST,1.00,,POS", bad_row, "06/01/2025,LAST,2.00,,POS")
    assert result["description"].tolist() == ["FIRST", "LAST"]
    assert result.attrs["left_out"] == [3]


def test_every_unreadable_line_is_reported():
    result = read(
        "bad,A,1.00,,POS",
        "05/01/2025,B,1.00,,POS",
        "05/01/2025,C,oops,,POS",
        "05/01/2025,D,1.00,,POS",
        "99/99/2025,E,1.00,,POS",
    )
    assert result["description"].tolist() == ["B", "D"]
    assert result.attrs["left_out"] == [2, 4, 6]


@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_line_numbers_count_blank_lines_as_a_text_editor_does(line_end):
    lines = [
        "",                            # 1
        "",                            # 2
        HEADING,                       # 3
        "05/01/2025,A,1.00,,POS",      # 4
        "",                            # 5
        "bad,B,1.00,,POS",             # 6
        ",,,,",                        # 7
        "05/01/2025,C,bad,,POS",       # 8
        "06/01/2025,D,1.00,,POS",      # 9
    ]
    result = transform(extract(BytesIO(line_end.join(lines).encode())))
    assert result["description"].tolist() == ["A", "D"]
    assert result.attrs["left_out"] == [6, 8]


def test_lines_are_described_in_words():
    assert describe_lines([3]) == "line 3"
    assert describe_lines([3, 5]) == "lines 3 and 5"
    assert describe_lines([2, 3, 8]) == "lines 2, 3 and 8"


def test_a_long_list_of_lines_is_cut_short_but_still_counted():
    text = describe_lines([11, 12, 13, 14, 15, 16, 17, 18, 19])
    named = [n for n in range(11, 20) if str(n) in text]
    assert named == list(range(11, 11 + len(named))) and 0 < len(named) < 9
    assert f"{9 - len(named)} more" in text


# --- Files that are rejected -----------------------------------------------

@pytest.mark.parametrize("content", [
    pytest.param(b"", id="empty file"),
    pytest.param(b"\n\n", id="only blank lines"),
    pytest.param(b"Name,Age\nAnn,30\n", id="some other table"),
    pytest.param(b"Dear customer, thank you for banking with us.\n", id="a letter"),
    pytest.param(b"\x89PNG\r\n\x1a\n\x00\xff\xfe\x00", id="a picture"),
    pytest.param(statement("05/01/2025,SHOP,1.00,,POS,extra"), id="more cells than headings"),
])
def test_a_file_that_cannot_be_imported_is_rejected_with_a_reason(content):
    with pytest.raises(ValueError) as error:
        transform(extract(BytesIO(content)))
    assert str(error.value).strip()


@pytest.mark.parametrize("rows", [
    pytest.param([], id="heading but no rows"),
    pytest.param(["05/01/2025,SHOP,,,POS", ",,,,"], id="no row has an amount"),
])
def test_a_file_without_transactions_is_rejected_for_that_reason(rows):
    with pytest.raises(ValueError, match="(?i)no transactions"):
        read(*rows)


def test_a_missing_column_is_named():
    heading = "Transaction Date,Description,Withdrawal Amount,Transaction Code"
    with pytest.raises(ValueError, match="(?i)deposit"):
        read("05/01/2025,SHOP,1.00,POS", heading=heading)


def test_when_no_row_can_be_read_the_reason_names_the_lines():
    with pytest.raises(ValueError, match=r"\b2\b.*\b3\b"):
        read("bad,A,1.00,,POS", "05/01/2025,B,oops,,POS")


# --- Different kinds of file -----------------------------------------------

def test_a_file_on_disk_and_an_upload_give_the_same_result(tmp_path):
    content = statement("05/01/2025,SHOP,1.00,,POS", "bad,X,1.00,,POS")
    path = tmp_path / "export.csv"
    path.write_bytes(content)

    from_disk = transform(extract(str(path)))
    from_upload = transform(extract(BytesIO(content)))
    assert from_disk.to_dict("records") == from_upload.to_dict("records")
    assert from_disk.attrs["left_out"] == from_upload.attrs["left_out"] == [3]


def test_a_file_saved_by_excel_with_a_byte_order_mark_is_read():
    content = b"\xef\xbb\xbf" + statement("05/01/2025,SHOP,1.00,,POS")
    assert len(transform(extract(BytesIO(content)))) == 1


@pytest.mark.parametrize("heading", [
    pytest.param("Transaction Date,Description,Withdrawals,Deposits", id="OCBC"),
    pytest.param("Transaction Date,Transaction Desc,Withdrawal,Deposit", id="UOB"),
])
def test_statements_from_the_other_supported_banks(heading):
    result = read("05/02/2025,NETFLIX,15.98,", "06/02/2025,SALARY,,100.00", heading=heading)
    assert result["transaction_date"].tolist() == ["2025-02-05", "2025-02-06"]
    assert result["amount"].tolist() == pytest.approx([-15.98, 100.00])
    assert result["description"].tolist() == ["NETFLIX", "SALARY"]
    assert result["transaction_code"].isna().all()


# --- Descriptions and codes ------------------------------------------------

def test_descriptions_are_trimmed_and_upper_case():
    assert read("05/01/2025,  Kopi Shop ,1.00,,POS")["description"].tolist() == ["KOPI SHOP"]


@pytest.mark.parametrize("word", ["NA", "NULL", "NONE", "NAN", "N/A"])
def test_words_that_look_like_missing_data_are_kept_as_names(word):
    result = read(f"05/01/2025,{word},1.00,,POS")
    assert result["description"].tolist() == [word]
    assert result["merchant_name"].tolist() == [word]


def test_a_row_without_a_description_is_kept_under_a_stand_in_name():
    result = read("05/01/2025,,1.00,,POS")
    assert result["amount"].tolist() == [-1.00]
    assert result["description"].iloc[0].strip()
    assert result["merchant_name"].iloc[0].strip()


def test_codes_are_tidied_and_a_blank_code_means_no_code():
    result = read(
        "05/01/2025,A,1.00,, pos ",
        "05/01/2025,B,1.00,,007",
        "05/01/2025,C,1.00,,",
    )
    assert result["transaction_code"].tolist()[:2] == ["POS", "007"]
    assert result["transaction_code"].isna().tolist() == [False, False, True]


# --- Merchant names --------------------------------------------------------

@pytest.mark.parametrize("description, merchant", [
    # The three examples in ABOUT.md.
    ("GRAB* GPC-000000000000 SI SGP 25MAR 5264-7110-0000-0000", "GRAB"),
    ("GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000", "YOUTUBE PREMIUM"),
    ("FP*FOOD PANDA SINGAPORE SGP 22APR 5264-7110-0000-0000", "FOOD PANDA"),
    # Card and reference numbers.
    (f"GRAB* A-7XK29QWE SI SGP 01FEB {CARD}", "GRAB"),
    (f"GRAB*FOOD SI SGP 01FEB {CARD}", "GRAB FOOD"),
    (f"NETFLIX.COM SI SGP 09JAN {CARD} 000000", "NETFLIX.COM"),
    ("SHOPEE #12345", "SHOPEE"),
    ("LAZADA*REF99812", "LAZADA"),
    ("123456789 KOPITIAM", "KOPITIAM"),
    # Country, company endings and extra spaces.
    (f"WATSONS SINGAPORE SI SGP 08JAN {CARD}", "WATSONS"),
    ("UNIQLO SINGAPORE PTE LTD", "UNIQLO"),
    ("LAZADA SG", "LAZADA"),
    ("IKEA    ALEXANDRA", "IKEA ALEXANDRA"),
    # Different spellings of one merchant.
    ("NTUC FAIRPRICE BEDOK", "FAIRPRICE"),
    (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD}", "FAIRPRICE"),
    ("FAIRPRICE FINEST ORCHARD", "FAIRPRICE"),
    ("MCDONALDS JURONG", "MCDONALD'S"),
    ("MCDONALD S JURONG", "MCDONALD'S"),
    ("COMFORTDELGRO TAXI", "COMFORT DELGRO"),
    ("CDG TAXI", "COMFORT DELGRO"),
    ("COMFORT TAXI", "COMFORT DELGRO"),
    ("GRAB CAR", "GRAB TRANSPORT"),
    ("GRAB TAXI", "GRAB TRANSPORT"),
    ("GRAB RIDE", "GRAB TRANSPORT"),
    ("GRABFOOD", "GRAB FOOD"),
    ("SP SERVICES", "SINGAPORE POWER"),
    (f"APPLE.COM/BILL SI SGP 02FEB {CARD}", "APPLE.COM"),
    ("AMZNPRIME", "AMAZON PRIME"),
    # Nothing to remove.
    ("SINGAPORE POWER", "SINGAPORE POWER"),
    ("TOAST BOX", "TOAST BOX"),
])
def test_merchant_names_are_cleaned(description, merchant):
    assert read(f"05/01/2025,{description},1.00,,POS")["merchant_name"].tolist() == [merchant]


def test_one_shop_has_one_name_whatever_the_day_or_card():
    result = read(
        "08/01/2025,KOPI HOUSE SI SGP 08JAN 5264-7110-0000-0000 000000,1.00,,POS",
        "19/02/2025,KOPI HOUSE SI SGP 19FEB 4111-2222-3333-4444 123456,1.00,,POS",
        "20/02/2025,KOPI HOUSE SGP 20FEB 4111-2222-3333-4444,1.00,,POS",
        "21/02/2025,KOPI HOUSE,1.00,,POS",
    )
    assert set(result["merchant_name"]) == {"KOPI HOUSE"}


# --- Telling transactions apart --------------------------------------------

def test_every_transaction_in_a_file_can_be_told_apart():
    result = read(
        "05/01/2025,BUS,1.09,,POS",
        "05/01/2025,BUS,1.09,,POS",   # the same ride twice in one day
        "06/01/2025,BUS,1.09,,POS",
        "05/01/2025,BUS,1.19,,POS",
        "05/01/2025,BUS,,1.09,POS",
        "05/01/2025,MRT,1.09,,POS",
    )
    assert len(result) == 6
    assert result["transaction_hash"].is_unique


def test_a_transaction_is_recognised_wherever_it_is_in_a_file():
    alone = read("05/01/2025,BUS,1.09,,POS")
    among_others = read(
        "04/01/2025,MRT,2.00,,POS", "bad,X,1.00,,POS", "2025-01-05,bus,1.090,,POS",
    )
    assert alone["transaction_hash"].iloc[0] == among_others["transaction_hash"].iloc[1]
