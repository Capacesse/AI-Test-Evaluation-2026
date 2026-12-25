"""
The bank's list of transaction codes, as read from the reference file.
"""

import pytest

from core.categoriser import categorise
from tests.conftest import CODES_TXT
from transaction_codes_loader import parse_codes_file


@pytest.fixture(scope="module")
def codes() -> dict[str, str]:
    return parse_codes_file(str(CODES_TXT))


def test_codes_listed_together_are_each_recognised(codes, code_cache):
    """Defect 18: a line such as "ACO / ACOE" was read as one long code."""
    assert codes["ACO"] == codes["ACOE"] == "Cashier's Order Equivalent"
    assert not [code for code in codes if " / " in code]
    assert categorise("TTSH", "PAYMENT 123", -80.0, code_cache) == "Health & Wellness"


def test_a_code_with_its_own_line_keeps_its_own_description(codes):
    # The file has a line for SUT, and another for "SUT / SUTD"
    assert codes["SUT"] == "Donation to SUTD"
    assert codes["SUTD"].startswith("Bill Payment to SUTD")


def test_number_of_codes_matches_the_readme(codes):
    assert len(codes) == 928
