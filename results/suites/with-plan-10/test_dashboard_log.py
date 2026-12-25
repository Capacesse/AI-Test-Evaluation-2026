"""Test plan 5 and 7 in the running dashboard: the transaction log."""

import pytest

from helpers import (
    THREE_MONTHS, Dashboard, categories_of, new_database, running_dashboard,
)


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    """One dashboard on the sample data for the tests that only look."""
    with running_dashboard(tmp_path_factory.mktemp("log") / "finance.db") as url:
        yield url


@pytest.fixture
def log(page, sample):
    app = Dashboard(page, sample)
    app.open_log()
    yield app
    app.assert_no_errors()


@pytest.fixture(scope="module")
def open_log(browser, sample):
    """One open log for the searches: each types over the one before."""
    context = browser.new_context(viewport={"width": 1400, "height": 1000})
    app = Dashboard(context.new_page(), sample)
    app.open_log()
    yield app
    context.close()


# ── searching ─────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text, found",
    [
        pytest.param("panda", ["FOOD PANDA"], id="part of a merchant name"),
        pytest.param("SpOtIfY", ["SPOTIFY P1D2E3F4"], id="another case"),
        # The bank wrote GOOGLE*YOUTUBEPREMIUM, so only the merchant name matches.
        pytest.param("youtube prem", ["YOUTUBE PREMIUM"], id="only in the merchant name"),
        # The merchant is GRAB, so only the bank's description matches.
        pytest.param("gpc-0000", ["GRAB"], id="only in the description"),
        # Symbols are matched as typed. As patterns, these would match far more.
        pytest.param("fp*", ["FOOD PANDA"], id="a star"),
        pytest.param(".", ["NETFLIX.COM"], id="a full stop"),
        pytest.param("(", [], id="a bracket"),
        pytest.param("no such shop", [], id="no match"),
    ],
)
def test_search(open_log, text, found):
    open_log.search(text)
    assert open_log.merchants_in_log() == found
    open_log.assert_no_errors()


def test_clearing_the_search_brings_every_row_back(log):
    before = log.log_rows()
    log.search("panda")
    assert len(log.log_rows()) == 1
    log.search("")
    assert log.log_rows() == before


# ── exporting ─────────────────────────────────────────────────────────────────

def comparable(rows: list[dict[str, str]]) -> list[tuple]:
    return sorted(
        (r["Date"], float(r["Amount (SGD)"]), r["Code"], r["Merchant"], r["Category"],
         r["Description"])
        for r in rows
    )


def test_the_export_holds_the_rows_on_screen(log):
    shown = comparable(log.log_rows())
    assert len(shown) >= 9  # the nine purchases in the sample, at least
    assert comparable(log.export()) == shown


def test_the_export_follows_the_search(log):
    log.search("comfort")
    exported = log.export()
    assert comparable(exported) == comparable(log.log_rows()) == [(
        "2025-01-04", -14.20, "BAT", "COMFORT DELGRO TAXI", "Transport",
        "COMFORT DELGRO TAXI SI SGP 04JAN 5264-7110-0000-0000 000000",
    )]


def test_the_export_follows_the_filters(log):
    log.clear("Categories")
    log.add("Categories", "Income")
    log.tick("Include Income")
    assert comparable(log.export()) == comparable(log.log_rows()) == [
        ("2025-01-07", 3500.00, "IBG", "SALARY CREDIT JAN 2025", "Income",
         "SALARY CREDIT JAN 2025"),
        ("2025-01-20", 1.20, "INT", "INTEREST CREDIT", "Income", "INTEREST CREDIT"),
    ]


def test_an_empty_search_result_exports_no_rows(log):
    log.search("no such shop")
    assert log.export() == []


# ── changing a category ───────────────────────────────────────────────────────

def test_changing_a_category_moves_the_merchant_and_stays(page, tmp_path):
    db = new_database(tmp_path, THREE_MONTHS)
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        # This also checks that the user is told that the change was saved.
        app.change_category("KOPITIAM", "Entertainment")

        def check():
            app.assert_no_errors()
            # KOPITIAM was the only Food & Drink: 10.10 + 20.25 + 5.45.
            assert app.bars("category_chart") == {
                "Entertainment": 35.80, "Shopping": 59.90, "Subscriptions": 9.99,
                "Transport": 12.30,
            }
            assert "Entertainment" in app.chosen("Categories")
            app.open_log()
            shown = {(r["Merchant"], r["Category"]) for r in app.log_rows()}
            assert ("UNIQLO", "Shopping") in shown
            app.search("kopitiam")
            assert [r["Category"] for r in app.log_rows()] == ["Entertainment"] * 3

        check()
        app.reload()
        check()
    assert categories_of(db)["KOPITIAM"] == ["Entertainment"] * 3
    assert categories_of(db)["UNIQLO"] == ["Shopping"]


def test_moving_a_merchant_to_transfers_takes_it_out_of_spending(page, tmp_path):
    db = new_database(tmp_path, THREE_MONTHS)
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        assert app.top_row()["merchants"] == "4"
        app.change_category("UNIQLO", "Internal Transfers")
        assert app.top_row()["merchants"] == "3"
        assert app.bars("category_chart") == {
            "Food & Drink": 35.80, "Subscriptions": 9.99, "Transport": 12.30,
        }


def test_a_change_that_is_not_saved_is_not_kept(page, tmp_path):
    db = new_database(tmp_path, THREE_MONTHS)
    with running_dashboard(db) as url:
        app = Dashboard(page, url)
        app.change_category("UNIQLO", "Entertainment", save=False)
        assert "success" not in app.messages().lower()
        app.reload()
        assert app.bars("category_chart")["Shopping"] == 59.90
    assert categories_of(db)["UNIQLO"] == ["Shopping"]
