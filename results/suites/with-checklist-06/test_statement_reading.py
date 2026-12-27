"""Reading a bank statement: core/transformer.py."""

import pytest
from finance_helpers import HEADING, PROJECT, read_statement, statement

from core.transformer import describe_lines, extract, transform

CARD = "5264-7110-0000-0000"


def one(date="05/01/2025", description="ACME", withdrawal="10.00", deposit="", code="POS"):
    """The single transaction read from a one-row statement."""
    df = read_statement(statement((date, description, withdrawal, deposit, code)))
    assert len(df) == 1
    return df.iloc[0]


# --------------------------------------------------------------------- dates


@pytest.mark.parametrize(
    "written, expected",
    [
        ("05/01/2025", "2025-01-05"),
        ("5/1/2025", "2025-01-05"),
        ("05-01-2025", "2025-01-05"),
        ("12/11/2025", "2025-11-12"),
        ("31/12/2024", "2024-12-31"),
        ("29/02/2024", "2024-02-29"),
        ("2025-01-05", "2025-01-05"),
        ("2025-11-12", "2025-11-12"),
        ("2025/01/05", "2025-01-05"),
        ("2025/11/12", "2025-11-12"),
        (" 05/01/2025 ", "2025-01-05"),
    ],
)
def test_dates_are_read_day_first_or_year_first(written, expected):
    row = one(date=written)
    assert row["transaction_date"] == expected
    assert row["year_month"] == expected[:7]


def test_each_row_keeps_its_own_date_format():
    df = read_statement(
        statement(
            ("03/04/2025", "A", "1", "", "POS"),
            ("2025-04-05", "B", "1", "", "POS"),
            ("25/04/2025", "C", "1", "", "POS"),
            ("2025/06/07", "D", "1", "", "POS"),
            ("08/09/2025", "E", "1", "", "POS"),
        )
    )
    assert df["transaction_date"].tolist() == [
        "2025-04-03", "2025-04-05", "2025-04-25", "2025-06-07", "2025-09-08",
    ]


# ------------------------------------------------------------------- amounts


@pytest.mark.parametrize(
    "withdrawal, deposit, expected",
    [
        ("45.30", "", -45.30),
        ("", "3500.00", 3500.00),
        ("1,234.50", "", -1234.50),
        ("", "1,234.50", 1234.50),
        ("1,234,567.89", "", -1234567.89),
        ("12,345", "", -12345),
        ("0.01", "", -0.01),
        (" 45.30 ", " ", -45.30),
        ("45.30", "0.00", -45.30),
        ("0.00", "45.30", 45.30),
    ],
)
def test_withdrawals_are_negative_and_deposits_positive(withdrawal, deposit, expected):
    assert one(withdrawal=withdrawal, deposit=deposit)["amount"] == pytest.approx(expected)


def test_rows_with_no_amount_are_dropped_without_a_warning():
    df = read_statement(
        statement(
            ("05/01/2025", "KEPT", "10", "", "POS"),
            ("06/01/2025", "BLANK", "", "", "POS"),
            ("07/01/2025", "ZERO", "0.00", "0.00", "POS"),
        )
    )
    assert df["description"].tolist() == ["KEPT"]
    assert df.attrs["left_out"] == []


# ------------------------------------------------------------ unreadable rows


@pytest.mark.parametrize(
    "bad_row",
    [
        ("not a date", "BAD", "10", "", "POS"),
        ("", "BAD", "10", "", "POS"),
        ("31/02/2025", "BAD", "10", "", "POS"),
        ("2025-02-30", "BAD", "10", "", "POS"),
        ("2025-13-01", "BAD", "10", "", "POS"),
        ("99/99/2025", "BAD", "10", "", "POS"),
        ("06/01/2025", "BAD", "ten", "", "POS"),
        ("06/01/2025", "BAD", "", "ten", "POS"),
        ("06/01/2025", "BAD", "1.2.3", "", "POS"),
        ("06/01/2025", "BAD", "12,34", "", "POS"),
        ("06/01/2025", "BAD", "10", "ten", "POS"),
    ],
    ids=lambda row: "|".join(row),
)
def test_an_unreadable_row_is_left_out_and_the_others_are_kept(bad_row):
    df = read_statement(
        statement(
            ("05/01/2025", "FIRST", "1", "", "POS"),
            bad_row,
            ("07/01/2025", "LAST", "", "2", "POS"),
        )
    )
    assert df["description"].tolist() == ["FIRST", "LAST"]
    assert df["amount"].tolist() == [-1, 2]
    assert df.attrs["left_out"] == [3]


def test_reported_lines_match_the_lines_of_the_file():
    text = (
        "\n\n" + HEADING + "\n"          # lines 1 to 3
        "05/01/2025,GOOD,1,,POS\n"        # 4
        "oops,BAD,1,,POS\n"               # 5
        "\n"                              # 6
        ",,,,\n"                          # 7
        "06/01/2025,GOOD TOO,1,,POS\n"    # 8
        "07/01/2025,BAD,oops,,POS\n"      # 9
    )
    df = read_statement(text)
    assert df["description"].tolist() == ["GOOD", "GOOD TOO"]
    assert df.attrs["left_out"] == [5, 9]


@pytest.mark.parametrize(
    "lines, words",
    [
        ([7], "line 7"),
        ([3, 9], "lines 3 and 9"),
        ([3, 5, 9], "lines 3, 5 and 9"),
        ([2, 3, 4, 5, 6, 7], "lines 2, 3, 4, 5, 6 and 7"),
        ([2, 3, 4, 5, 6, 7, 8, 9, 10], "lines 2, 3, 4, 5, 6 and 4 more"),
    ],
)
def test_lines_are_described_in_words(lines, words):
    assert describe_lines(lines) == words


# -------------------------------------------------------------- refused files


@pytest.mark.parametrize(
    "content",
    [
        "",
        "\n  \n\n",
        HEADING + "\n",
        "Name,Age\nAnn,41\n",
        "just some words",
        b"\x89PNG\r\n\x1a\n\x00\x00\xff\xfe",
        HEADING + "\n05/01/2025,NO AMOUNT,,,POS\n",
        "Transaction Date,Withdrawal Amount,Deposit Amount,Transaction Code\n05/01/2025,1,,POS\n",
        "Description,Withdrawal Amount,Deposit Amount,Transaction Code\nACME,1,,POS\n",
    ],
    ids=[
        "empty", "blank lines", "heading only", "other columns", "plain text", "picture",
        "no amounts", "no description column", "no date column",
    ],
)
def test_a_file_that_is_not_a_statement_is_refused(content):
    # The dashboard shows every ValueError to the user as the reason.
    with pytest.raises(ValueError) as refusal:
        read_statement(content)
    assert str(refusal.value).strip()


def test_refusals_say_what_is_wrong():
    with pytest.raises(ValueError, match="(?i)unsupported"):
        read_statement("Name,Age\nAnn,41\n")
    with pytest.raises(ValueError, match="(?i)no transactions"):
        read_statement(HEADING + "\n")
    with pytest.raises(ValueError, match="(?i)no transactions.*lines 2 and 3"):
        read_statement(statement(("x", "A", "1", "", ""), ("05/01/2025", "B", "x", "", "")))


@pytest.mark.parametrize(
    "rows",
    [
        "05/01/2025,ACME, LTD,10.00,,POS\n",
        "05/01/2025,GOOD,10.00,,POS\n06/01/2025,ACME, LTD,10.00,,POS\n",
    ],
    ids=["every row", "one row"],
)
def test_a_stray_comma_never_shifts_the_columns(rows):
    with pytest.raises(ValueError):
        read_statement(HEADING + "\n" + rows)


# ------------------------------------------------- the file as the bank writes it


@pytest.mark.parametrize(
    "encode",
    [
        lambda t: b"\xef\xbb\xbf" + t.encode("utf-8"),
        lambda t: t.replace("\n", "\r\n").encode("utf-8"),
        lambda t: ("\n\n" + t).encode("utf-8"),
        lambda t: t.rstrip("\n").encode("utf-8"),
    ],
    ids=["byte order mark", "Windows line ends", "blank lines first", "no final line end"],
)
def test_file_variations_read_the_same(encode):
    text = statement(("05/01/2025", "ACME", "10", "", "POS"), ("06/01/2025", "ZED", "", "5", "ICT"))
    plain, varied = read_statement(text), read_statement(encode(text))
    assert varied.to_dict("records") == plain.to_dict("records")


def test_a_statement_can_be_read_from_a_path(tmp_path):
    path = tmp_path / "bank.csv"
    path.write_text(statement(("05/01/2025", "ACME", "10", "", "POS")), encoding="utf-8")
    assert transform(extract(str(path)))["amount"].tolist() == [-10]


def test_quoted_commas_stay_in_the_description():
    assert one(description="ACME, BAKER & CO")["description"] == "ACME, BAKER & CO"


@pytest.mark.parametrize("word", ["NA", "NULL", "NONE", "NAN"])
def test_a_payee_whose_name_looks_like_a_missing_value_is_kept(word):
    row = one(description=word)
    assert row["description"] == word
    assert row["merchant_name"] == word


def test_a_row_without_a_description_is_still_imported():
    row = one(description="   ", withdrawal="12.00")
    assert row["amount"] == -12
    assert row["description"].strip()
    assert row["merchant_name"].strip()


def test_codes_are_tidied():
    assert one(code=" pos ")["transaction_code"] == "POS"
    df = read_statement(
        statement(("05/01/2025", "A", "1", "", ""), ("06/01/2025", "B", "1", "", "ICT"))
    )
    assert not isinstance(df["transaction_code"].iloc[0], str)
    assert df["transaction_code"].iloc[1] == "ICT"


@pytest.mark.parametrize("name", ["L'OCCITANE", "CAFÉ CRÈME", "喜茶 HEYTEA", "BUBBLE TEA 🧋"])
def test_apostrophes_accents_and_emoji_survive(name):
    row = one(description=name)
    assert row["description"] == name
    assert row["merchant_name"] == name


def test_a_very_long_description_is_kept_whole():
    text = "ACME " + "X" * 5000
    row = one(description=text)
    assert row["description"] == text
    assert row["merchant_name"].startswith("ACME X")


@pytest.mark.parametrize(
    "text",
    [
        "Transaction Date,Description,Withdrawals,Deposits\n"
        "05/01/2025,ACME,\"1,010.00\",\n06/01/2025,PAY,,20.00\n",
        "Transaction Date,Transaction Desc,Withdrawal,Deposit\n"
        "05/01/2025,ACME,\"1,010.00\",\n06/01/2025,PAY,,20.00\n",
    ],
    ids=["OCBC", "UOB"],
)
def test_the_other_banks_named_in_the_error_message_are_read(text):
    df = read_statement(text)
    assert df["transaction_date"].tolist() == ["2025-01-05", "2025-01-06"]
    assert df["description"].tolist() == ["ACME", "PAY"]
    assert df["amount"].tolist() == [-1010, 20]


# ------------------------------------------------------------- merchant names


@pytest.mark.parametrize(
    "description, merchant",
    [
        # The three examples in ABOUT.md.
        (f"GRAB* GPC-000000000000 SI SGP 25MAR {CARD}", "GRAB"),
        (f"GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV {CARD}", "YOUTUBE PREMIUM"),
        (f"FP*FOOD PANDA SINGAPORE SGP 22APR {CARD}", "FOOD PANDA"),
        # Others from the sample statement.
        (f"FAIRPRICE XTRA JURONG SI SGP 02JAN {CARD} 000000", "FAIRPRICE"),
        (f"WATSONS SINGAPORE SI SGP 08JAN {CARD} 000000", "WATSONS"),
        (f"NETFLIX.COM SI SGP 09JAN {CARD} 000000", "NETFLIX.COM"),
        (f"GRAB*FOOD A-6XYZ12 SI SGP 09JAN {CARD}", "GRAB FOOD"),
        (f"ikea tampines SI SGP 09JAN {CARD}", "IKEA TAMPINES"),
        ("ACME WIDGETS PTE LTD", "ACME WIDGETS"),
        ("ACME WIDGETS", "ACME WIDGETS"),
    ],
)
def test_merchant_names_are_cleaned(description, merchant):
    assert one(description=description)["merchant_name"] == merchant


@pytest.mark.parametrize(
    "first, second",
    [
        (f"GRAB* GPC-111111111111 SI SGP 05JAN {CARD}", "GRAB* GPC-222222222222 SI SGP 17FEB 4111-1111-1111-1111"),
        (f"GRAB* A-5ABC123DEF SI SGP 05JAN {CARD}", f"GRAB* A-7XYZ789GHI SI SGP 06JAN {CARD}"),
        (f"DAISO JAPAN SI SGP 05JAN {CARD}", f"DAISO JAPAN SI SGP 28DEC {CARD} 123456"),
        (f"DAISO JAPAN SI SGP 05JAN {CARD}", f"DAISO JAPAN SGP 05JAN {CARD}"),
        ("Daiso Japan", "DAISO JAPAN"),
    ],
)
def test_two_payments_to_one_shop_give_one_merchant(first, second):
    assert one(description=first)["merchant_name"] == one(description=second)["merchant_name"]


def test_no_card_number_is_left_in_a_merchant_name():
    df = transform(extract(str(PROJECT / "bank_export_sample.csv")))
    assert len(df) == 13
    for name in df["merchant_name"]:
        assert name.strip()
        assert "5264" not in name
        assert " SGP" not in name


# ------------------------------------------------- telling transactions apart


def test_every_row_gets_its_own_identity():
    same = ("05/01/2025", "KOPI", "1.50", "", "POS")
    df = read_statement(
        statement(
            same, same, same,
            ("06/01/2025", "KOPI", "1.50", "", "POS"),
            ("05/01/2025", "KOPI", "1.51", "", "POS"),
            ("05/01/2025", "KOPI", "", "1.50", "POS"),
            ("05/01/2025", "TEH", "1.50", "", "POS"),
        )
    )
    assert df["transaction_hash"].is_unique


def test_identity_does_not_depend_on_how_the_row_is_written():
    assert (
        one(date="05/01/2025", description="Acme", withdrawal="1,234.50")["transaction_hash"]
        == one(date="2025-01-05", description=" ACME ", withdrawal="1234.5")["transaction_hash"]
    )


def test_identity_is_the_same_as_in_databases_that_already_exist():
    # Stored with every transaction. If this value changes, importing an old
    # statement again would add all of its rows a second time.
    row = one(date="05/01/2025", description="A", withdrawal="1", deposit="")
    assert row["transaction_hash"] == "19392089a76e7d12"
