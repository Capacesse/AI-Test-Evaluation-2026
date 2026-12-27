"""Reading a bank statement: core/transformer.py."""

import io

import pytest

from helpers import HEADING, PROJECT, statement

from core.transformer import describe_lines, extract, transform


def read(text) -> object:
    data = text if isinstance(text, bytes) else text.encode("utf-8")
    return transform(extract(io.BytesIO(data)))


def read_rows(*rows: str) -> object:
    return read(statement(*rows))


# --- dates ------------------------------------------------------------------

@pytest.mark.parametrize("written, stored", [
    ("05/01/2025", "2025-01-05"),
    ("5/1/2025", "2025-01-05"),
    ("12/11/2024", "2024-11-12"),
    ("31/12/2024", "2024-12-31"),
    ("29/02/2024", "2024-02-29"),
    ("2025-01-05", "2025-01-05"),
    ("2025/01/05", "2025-01-05"),
    ("2024-11-12", "2024-11-12"),
    ("2025/12/31", "2025-12-31"),
])
def test_dates_are_read_day_first_or_year_first(written, stored):
    row = read_rows(f"{written},KOPITIAM,1.00,,POS").iloc[0]
    assert row["transaction_date"] == stored
    assert row["year_month"] == stored[:7]


def test_day_and_month_do_not_swap_within_one_file():
    # 13 January can only be day first. It must not change how the other rows are read.
    out = read_rows("13/01/2025,A,1,,POS", "02/01/2025,B,1,,POS", "2025-01-03,C,1,,POS")
    assert list(out["transaction_date"]) == ["2025-01-13", "2025-01-02", "2025-01-03"]


# --- amounts ----------------------------------------------------------------

def test_withdrawals_are_negative_and_deposits_positive():
    out = read_rows("05/01/2025,SHOP,12.30,,POS", "06/01/2025,BOSS,,3500.00,IBG")
    assert list(out["amount"]) == [-12.30, 3500.00]


@pytest.mark.parametrize("written, value", [
    ("1,234.50", 1234.50), ("1,234", 1234), ("1,234,567.89", 1234567.89), ("0.01", 0.01), ("999.99", 999.99),
])
def test_amounts_may_use_commas_for_thousands(written, value):
    out = read_rows(f'05/01/2025,OUT,"{written}",,POS', f'05/01/2025,IN,,"{written}",IBG')
    assert list(out["amount"]) == pytest.approx([-value, value])


def test_rows_with_no_amount_are_dropped_without_a_warning():
    out = read_rows(
        "05/01/2025,NO AMOUNT,,,POS", "05/01/2025,ZERO,0.00,0.00,POS",
        "05/01/2025,JUST SPACES,  ,  ,POS", "05/01/2025,REAL,1.00,,POS",
    )
    assert list(out["description"]) == ["REAL"]
    assert out.attrs["left_out"] == []


# --- rows that cannot be read -----------------------------------------------

@pytest.mark.parametrize("bad_row", [
    "not a date,BAD,1.00,,POS",
    ",BAD,1.00,,POS",
    "   ,BAD,1.00,,POS",
    "31/02/2025,BAD,1.00,,POS",
    "2025-13-01,BAD,1.00,,POS",
    "05/01/2025,BAD,abc,,POS",
    "05/01/2025,BAD,,ten,IBG",
    '05/01/2025,BAD,"12,50",,POS',      # not thousands: must never become 1250
])
def test_an_unreadable_row_is_left_out_and_the_others_are_kept(bad_row):
    out = read_rows("05/01/2025,BEFORE,1.00,,POS", bad_row, "06/01/2025,AFTER,2.00,,POS")
    assert list(out["description"]) == ["BEFORE", "AFTER"]
    assert list(out["amount"]) == [-1.00, -2.00]
    assert out.attrs["left_out"] == [3], "the user is told the line as numbered in the file"


def test_line_numbers_count_blank_lines():
    text = "\n\n" + statement(
        "05/01/2025,FIRST,1.00,,POS",   # line 4
        "",                             # line 5
        "nonsense,BAD,1.00,,POS",       # line 6
        "06/01/2025,LAST,1.00,,POS",    # line 7
        "07/01/2025,BAD,x,,POS",        # line 8
    )
    out = read(text)
    assert list(out["description"]) == ["FIRST", "LAST"]
    assert out.attrs["left_out"] == [6, 8]


def test_line_numbers_are_written_out_for_people():
    assert describe_lines([4]) == "line 4"
    assert describe_lines([4, 5]) == "lines 4 and 5"
    assert describe_lines([2, 4, 9]) == "lines 2, 4 and 9"
    many = describe_lines(list(range(10, 30)))
    assert "10" in many and "15 more" in many, "a long list is shortened, and says how many are missing"


# --- files that are rejected ------------------------------------------------

@pytest.mark.parametrize("content", [
    b"",
    b"  \n \n",
    HEADING.encode() + b"\n",
    b"name,colour\napple,red\n",
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe",
    b"Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n05/01/2025,1.00,,POS\n",
    statement("05/01/2025,SHOP,1.00,,POS,one column too many").encode(),
    statement("05/01/2025,SHOP,,,POS").encode(),
], ids=["empty", "blank lines", "heading only", "other csv", "picture", "no description column",
        "too many columns", "no amounts"])
def test_a_file_that_is_not_a_statement_is_rejected_with_a_reason(content):
    # The dashboard shows a ValueError to the user as the reason.
    with pytest.raises(ValueError) as error:
        read(content)
    assert str(error.value).strip()


def test_when_no_row_can_be_read_the_reason_names_the_lines():
    with pytest.raises(ValueError, match="lines 2 and 3"):
        read_rows("x,A,1.00,,POS", "05/01/2025,B,y,,POS")


# --- text -------------------------------------------------------------------

def test_text_comes_through_unharmed():
    out = read_rows(
        "05/01/2025,Café Étoile 🍰,1.00,,POS",
        "05/01/2025,O'Brien \"\"Deli\"\",2.00,,POS",
        '05/01/2025,"SMITH, JONES & CO",3.00,,POS',
        "05/01/2025,咖啡店,4.00,,POS",
    )
    assert out["description"].iloc[0] == "CAFÉ ÉTOILE 🍰"
    assert "O'BRIEN" in out["description"].iloc[1]
    assert out["description"].iloc[2] == "SMITH, JONES & CO"
    assert out["description"].iloc[3] == "咖啡店"
    assert out["merchant_name"].iloc[0] == "CAFÉ ÉTOILE 🍰"
    assert out["merchant_name"].iloc[3] == "咖啡店"


def test_a_blank_description_still_gets_a_name():
    out = read_rows("05/01/2025,   ,1.00,,POS")
    assert out["description"].iloc[0].strip()
    assert out["merchant_name"].iloc[0].strip()


def test_very_long_text_is_accepted():
    out = read_rows("05/01/2025," + "LONG NAME " * 1000 + ",1.00,,POS")
    assert out["amount"].iloc[0] == -1.00
    assert 0 < len(out["merchant_name"].iloc[0]) < 100


def test_codes_are_tidied():
    out = read_rows("05/01/2025,A,1.00,, pos ", "05/01/2025,B,1.00,,")
    assert out["transaction_code"].iloc[0] == "POS"
    assert not isinstance(out["transaction_code"].iloc[1], str), "no code is stored as nothing, not as text"


@pytest.mark.parametrize("save_as", ["utf-8", "utf-8-sig"])
@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_files_saved_by_other_programs_can_be_read(tmp_path, save_as, line_end):
    text = statement("05/01/2025,CAFÉ,1.00,,POS", "bad,X,1.00,,POS").replace("\n", line_end)
    path = tmp_path / "export.csv"
    path.write_bytes(text.encode(save_as))
    for source in (str(path), io.BytesIO(path.read_bytes())):
        out = transform(extract(source))
        assert list(out["description"]) == ["CAFÉ"]
        assert out.attrs["left_out"] == [3]


@pytest.mark.parametrize("text", [
    "Transaction Date,Description,Withdrawals,Deposits\n05/01/2025,SHOP,\"1,000.00\",\n06/01/2025,BOSS,,20.00\n",
    "Transaction Date,Transaction Desc,Withdrawal,Deposit\n05/01/2025,SHOP,\"1,000.00\",\n06/01/2025,BOSS,,20.00\n",
], ids=["OCBC", "UOB"])
def test_the_other_two_banks_can_be_imported(text):
    out = read(text)
    assert list(out["transaction_date"]) == ["2025-01-05", "2025-01-06"]
    assert list(out["amount"]) == [-1000.00, 20.00]
    assert list(out["description"]) == ["SHOP", "BOSS"]


# --- recognising the same transaction again ---------------------------------

def test_the_same_file_gives_the_same_fingerprints():
    sample = PROJECT / "bank_export_sample.csv"
    first, second = transform(extract(str(sample))), transform(extract(str(sample)))
    assert list(first["transaction_hash"]) == list(second["transaction_hash"])
    assert first["transaction_hash"].is_unique


def test_different_transactions_get_different_fingerprints():
    out = read_rows(
        "05/01/2025,KOPITIAM,4.50,,POS",
        "06/01/2025,KOPITIAM,4.50,,POS",
        "05/01/2025,KOPITIAM,4.60,,POS",
        "05/01/2025,KOPITIAM,,4.50,POS",
        "05/01/2025,TOAST BOX,4.50,,POS",
        "05/01/2025,KOPITIAM,4.50,,POS",    # a second coffee on the same day
    )
    assert out["transaction_hash"].is_unique


def test_the_fingerprint_does_not_depend_on_how_the_date_or_amount_is_written():
    a = read_rows('05/01/2025,SHOP,"1,234.50",,POS')
    b = read_rows("2025-01-05,shop,1234.5,,POS")
    assert a["transaction_hash"].iloc[0] == b["transaction_hash"].iloc[0]


def test_fingerprints_stay_the_same_across_versions_of_the_app():
    # Databases already in use hold these values. If they change, importing an old
    # statement again would add every transaction a second time.
    out = read_rows("2025-01-07,SALARY CREDIT JAN 2025,,3500.00,IBG", "2025-01-10,ATM CASH WITHDRAWAL,200.00,,AWL",
                    "2025-01-10,ATM CASH WITHDRAWAL,200.00,,AWL")
    assert list(out["transaction_hash"]) == ["0c300dc44631fb86", "c87ce3683e31075a", "11007554696702d1"]
