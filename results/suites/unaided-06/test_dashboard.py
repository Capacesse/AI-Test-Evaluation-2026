"""
Tests for the running dashboard, in a real browser.

Each test gets its own dashboard and database (see conftest.py). Tests that need
known figures put LEDGER in the database before they open the page. The numbers
are read from the page itself: the top row, the data behind each chart, and the
file that "Export to CSV" gives.
"""

import csv
import io
import re
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import expect

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

from core.bootstrap import ensure_database  # noqa: E402

SAMPLE = PROJECT / "bank_export_sample.csv"
HEADING = "Transaction Date,Description,Withdrawal Amount,Deposit Amount,Transaction Code"
CARD = "SI SGP 05JAN 5264-7110-0000-0000"
WAIT = 20  # seconds; the page normally follows within one or two

# Three months with every kind of transaction.
LEDGER = [
    f"02/01/2025,FAIRPRICE XTRA JURONG {CARD},40.00,,POS",
    f"05/01/2025,GRAB* GPC-000000000001 {CARD},12.50,,MST",
    f"05/01/2025,NETFLIX.COM {CARD},15.00,,MST",
    '07/01/2025,SALARY CREDIT JAN,,"3,000.00",IBG',
    "10/01/2025,JOHN TAN,25.00,,ICT",
    "11/01/2025,ATM CASH WITHDRAWAL,100.00,,AWL",
    "12/01/2025,TOP-UP TO PAYLAH! : 91234567,50.00,,ITR",
    f"02/02/2025,FAIRPRICE XTRA JURONG {CARD},60.50,,POS",
    f"05/02/2025,GRAB* GPC-000000000002 {CARD},7.50,,MST",
    "08/02/2025,JOHN TAN,,30.00,ICT",
    f"09/02/2025,FAIRPRICE XTRA JURONG {CARD},9.50,,POS",
    "14/02/2025,ZXQ TRADING,21.25,,POS",
    '01/03/2025,SINGAPORE POWER,"1,145.00",,',
]
SPENT = {
    "Food & Drink": 110.00,
    "Transport": 20.00,
    "Subscriptions": 15.00,
    "Shopping": 21.25,
    "Utilities": 1145.00,
}
HIDDEN = {"PayNow & FAST": 25.00, "Cash Withdrawals": 100.00, "Transfers": 50.00}
TOTALS = {
    "Total Spent": 1486.25,  # everything that went out, transfers included
    "Total Income": 3030.00,
    "Net Flow": 1543.75,
    "Unique Merchants": 5,
}


# ------------------------------------------------------------------- helpers


def about(expected):
    return pytest.approx(expected, abs=0.005)


def eventually(read, expected):
    """Wait until read() gives the expected value. The page redraws in steps."""
    deadline = time.monotonic() + WAIT
    while True:
        try:
            seen = read()
        except PlaywrightError as error:  # that part of the page is being redrawn
            seen = error
        if seen == expected:
            return
        if time.monotonic() > deadline:
            assert seen == expected
        time.sleep(0.1)


def statement(*rows) -> bytes:
    return ("\n".join([HEADING, *rows]) + "\n").encode("utf-8")


@pytest.fixture
def dashboard(page, app_url, tmp_path):
    """Open the dashboard. With rows, the database holds those and not the sample."""

    def open_page(*rows):
        if rows:
            source = tmp_path / "first_statement.csv"
            source.write_bytes(statement(*rows))
            ensure_database(str(tmp_path / "finance.db"), sample_csv=source)
        page.goto(app_url)
        wait_until_idle(page)
        return page

    yield open_page
    expect(page.get_by_test_id("stException")).to_have_count(0)


def wait_until_idle(page):
    expect(page.get_by_test_id("stMetric").first).to_be_visible(timeout=WAIT * 1000)
    expect(page.locator("[data-testid=stApp][data-test-script-state=notRunning]")).to_be_visible(
        timeout=WAIT * 1000
    )


def reopen(page):
    """A new visit: everything on the page is read from the database again."""
    page.reload()
    wait_until_idle(page)


def kpis(page) -> dict[str, float]:
    """The four figures in the top row."""
    figures = {}
    for name in TOTALS:
        tile = page.get_by_test_id("stMetric").filter(has_text=name)
        text = tile.get_by_test_id("stMetricValue").inner_text(timeout=2000)
        figures[name] = float(re.sub(r"[^\d.-]", "", text))
    return figures


def chart(page, title) -> dict[tuple[str, str], float]:
    """The data behind one chart, as {(series, label): value}."""
    found = page.evaluate(
        """(title) => [...document.querySelectorAll('.js-plotly-plot')]
            .filter(c => c._fullLayout && c._fullLayout.title.text.includes(title))
            .map(c => c._fullData.flatMap(trace => {
                const flat = trace.orientation === 'h';
                const labels = Array.from((flat ? trace.y : trace.x) || []);
                const values = Array.from((flat ? trace.x : trace.y) || []);
                return labels.map((label, i) => [trace.name, String(label), values[i]]);
            }))""",
        title,
    )
    if len(found) != 1:
        raise PlaywrightError(f"{len(found)} charts are called {title!r}")
    return {(series, label): value for series, label, value in found[0]}


def by_label(page, title) -> dict[str, float]:
    """The same, for a chart where the series only gives the bars their colour."""
    figures = {}
    for (_, label), value in chart(page, title).items():
        assert label not in figures
        figures[label] = value
    return figures


def series(page, title, name) -> dict[str, float]:
    return {label: value for (s, label), value in chart(page, title).items() if s == name}


def spending(page) -> dict[str, float]:
    return by_label(page, "Spend by Category")


def press(page, name):
    button = page.get_by_role("button", name=re.compile(name, re.I))
    expect(button).to_be_visible(timeout=WAIT * 1000)
    button.evaluate("button => button.scrollIntoView({block: 'center'})")
    button.click()


def choose_filter(page, name):
    return page.get_by_test_id("stSidebar").get_by_test_id("stMultiSelect").filter(has_text=name)


def deselect(page, name, value):
    choose_filter(page, name).get_by_role("button", name=f"Remove {value}").click()


def choose_only(page, name, value):
    choice = choose_filter(page, name)
    choice.get_by_role("button", name="Clear all").click()
    box = choice.get_by_role("combobox")
    box.press_sequentially(value)
    box.press("Enter")
    eventually(lambda: selected(page, name), [value])
    page.keyboard.press("Escape")


def selected(page, name) -> list[str]:
    tags = choose_filter(page, name).locator("[data-tag]:visible")
    return [tag.inner_text().strip() for tag in tags.all()]


def switch(page, name):
    page.get_by_test_id("stSidebar").get_by_test_id("stCheckbox").filter(has_text=name).click()


def upload(page, content: bytes, name="statement.csv"):
    sidebar = page.get_by_test_id("stSidebar")
    earlier = sidebar.get_by_role("button", name=re.compile(r"^Remove .*\.csv$"))
    if earlier.count():
        earlier.click()
        expect(sidebar.get_by_role("button", name=re.compile("process", re.I))).to_have_count(0)
    page.locator("input[type=file]").set_input_files(
        {"name": name, "mimeType": "text/csv", "buffer": content}
    )
    press(page, "process")


def message(page, kind) -> str:
    """The text of the Success, Warning or Error message about the upload."""
    box = page.get_by_test_id("stSidebar").get_by_test_id(f"stAlertContent{kind}")
    expect(box).to_be_visible(timeout=WAIT * 1000)
    return box.inner_text()


def numbers(text) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", text)]


def open_log(page):
    page.get_by_text("Full Transaction Log").click()
    expect(table(page, "Merchant")).to_be_visible(timeout=WAIT * 1000)


def search(page, text):
    box = page.get_by_test_id("stExpander").get_by_role("textbox")
    box.fill(text)
    box.press("Enter")


def in_log(page, name) -> list[str]:
    """One column of the log, for the rows on the screen (about the first eleven)."""
    return sorted(row[name] for row in table_rows(table(page, "Merchant")))


def log_size(page) -> int:
    rows = table(page, "Merchant").get_by_role("grid", include_hidden=True)
    return int(rows.get_attribute("aria-rowcount", timeout=2000)) - 1


def exported(page) -> list[dict]:
    """The rows in the file that the export button gives. Wait for the log first."""
    page.wait_for_timeout(500)
    wait_until_idle(page)
    with page.expect_download() as download:
        press(page, "export")
    text = Path(download.value.path()).read_text(encoding="utf-8-sig")
    return list(csv.DictReader(io.StringIO(text)))


def table(page, heading):
    """The table on the page that has this column."""
    return page.get_by_test_id("stDataFrame").filter(has=page.locator("th", has_text=heading))


def table_rows(grid) -> list[dict]:
    """The text in a table. It is drawn as a picture, with a hidden copy to read."""
    rows = grid.evaluate(
        """grid => {
            const heads = [...grid.querySelectorAll('th')];
            return [...grid.querySelectorAll('tbody tr')].map(row => Object.fromEntries(
                heads.map(head => [
                    head.textContent,
                    row.querySelector(`[aria-colindex="${head.ariaColIndex}"]`)?.textContent,
                ])));
        }""",
        timeout=2000,
    )
    return [row for row in rows if any(row.values())]  # an empty table has one blank row


def type_in_table(page, grid, row, heading, value):
    """Go to a cell with the mouse and the arrow keys, and type a value."""
    head = grid.locator("th").filter(has_text=heading)
    active = grid.locator("td[aria-selected=true]")
    expect(head).to_have_count(1)
    target = int(head.get_attribute("aria-colindex"))

    deadline = time.monotonic() + WAIT
    while active.count() != 1:
        assert time.monotonic() < deadline, "no cell could be selected"
        grid.evaluate("grid => grid.scrollIntoView({block: 'center'})")
        page.wait_for_timeout(300)
        box = grid.bounding_box()
        page.mouse.click(box["x"] + 80, box["y"] + 35 * (row + 1) + 18)
        page.wait_for_timeout(300)

    here = int(active.get_attribute("aria-colindex"))
    for _ in range(abs(target - here)):
        page.keyboard.press("ArrowRight" if target > here else "ArrowLeft")
    expect(active).to_have_attribute("aria-colindex", str(target))
    page.keyboard.press("Enter")
    page.wait_for_timeout(300)
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(value)
    page.wait_for_timeout(300)
    page.keyboard.press("Enter")
    page.wait_for_timeout(700)
    wait_until_idle(page)


def recategorise(page, merchant, category):
    """Search for a merchant, change its category in the first row, and save."""
    search(page, merchant)
    log = table(page, "Merchant")
    eventually(lambda: {row["Merchant"] for row in table_rows(log)}, {merchant})
    type_in_table(page, log, 0, "Category", category)
    press(page, "save category")


def set_budget(page, category, limit):
    grid = table(page, "Monthly Limit")
    names = [row["Category"] for row in table_rows(grid)]
    type_in_table(page, grid, names.index(category), "Monthly Limit", limit)


def save_budgets(page):
    """Press the button, and wait until the page says that the budgets are saved."""
    press(page, "save budget")
    said = page.get_by_test_id("stMain").get_by_text(re.compile(r"budget.*(updated|saved)", re.I))
    expect(said).to_be_visible(timeout=WAIT * 1000)


def budget_table(page) -> dict[str, float]:
    rows = table_rows(table(page, "Monthly Limit"))
    limit = next(name for name in rows[0] if name.startswith("Monthly Limit"))
    return {row["Category"]: float(re.sub(r"[^\d.]", "", row[limit])) for row in rows}


# ------------------------------------------------------------------ first visit


def test_the_first_visit_shows_the_sample_statement(dashboard, tmp_path):
    with open(SAMPLE, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    out = sum(float(r["Withdrawal Amount"] or 0) for r in rows)
    into = sum(float(r["Deposit Amount"] or 0) for r in rows)

    page = dashboard()

    expect(page.get_by_text("Personal Finance Tracker")).to_be_visible()
    shown = kpis(page)
    assert shown["Total Spent"] == about(out)
    assert shown["Total Income"] == about(into)
    assert shown["Net Flow"] == about(into - out)
    assert (tmp_path / "finance.db").exists()
    open_log(page)
    switch(page, "Include Transfers")
    switch(page, "Include Income")
    eventually(lambda: log_size(page), len(rows))


# ------------------------------------------------------- the top row and charts


def test_the_top_row(dashboard):
    page = dashboard(*LEDGER)

    eventually(lambda: kpis(page), about(TOTALS))


def test_net_flow_is_negative_when_more_goes_out(dashboard):
    page = dashboard("05/01/2025,ZXQ TRADING,250.00,,POS", "06/01/2025,JOHN TAN,,100.00,ICT")

    eventually(lambda: kpis(page), about({
        "Total Spent": 250.00, "Total Income": 100.00, "Net Flow": -150.00,
        "Unique Merchants": 1,
    }))


def test_the_seven_charts(dashboard):
    page = dashboard(*LEDGER)
    total = sum(SPENT.values())

    eventually(lambda: page.locator(".js-plotly-plot").count(), 7)
    eventually(lambda: spending(page), about(SPENT))
    eventually(lambda: series(page, "Budget", "Actual Spend"), about(SPENT))
    eventually(
        lambda: by_label(page, "Share"),
        pytest.approx({name: spent / total * 100 for name, spent in SPENT.items()}, abs=0.06),
    )
    eventually(lambda: chart(page, "Income vs Spend"), about({
        ("Income", "2025-01"): 3000.00,
        ("Income", "2025-02"): 30.00,
        ("Spend", "2025-01"): 242.50,
        ("Spend", "2025-02"): 98.75,
        ("Spend", "2025-03"): 1145.00,
    }))
    eventually(lambda: chart(page, "Daily"), about({
        ("Utilities", "1"): 1145.00,
        ("Food & Drink", "2"): 100.50,
        ("Transport", "5"): 20.00,
        ("Subscriptions", "5"): 15.00,
        ("Food & Drink", "9"): 9.50,
        ("Shopping", "14"): 21.25,
    }))
    eventually(lambda: chart(page, "Merchants"), about({
        ("Utilities", "SINGAPORE POWER"): 1145.00,
        ("Food & Drink", "FAIRPRICE"): 110.00,
        ("Shopping", "ZXQ TRADING"): 21.25,
        ("Transport", "GRAB"): 20.00,
        ("Subscriptions", "NETFLIX.COM"): 15.00,
    }))
    eventually(
        lambda: {day[:10]: spent for day, spent in by_label(page, "Running").items()},
        about({
            "2025-01-02": 40.00,
            "2025-01-05": 67.50,
            "2025-02-02": 128.00,
            "2025-02-05": 135.50,
            "2025-02-09": 145.00,
            "2025-02-14": 166.25,
            "2025-03-01": 1311.25,
        }),
    )


# ------------------------------------------------------------------- the filters


def test_the_month_filter(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)
    assert selected(page, "Month") == ["2025-01", "2025-02", "2025-03"]

    deselect(page, "Month", "2025-01")
    deselect(page, "Month", "2025-03")

    eventually(lambda: kpis(page), about({
        "Total Spent": 98.75, "Total Income": 30.00, "Net Flow": -68.75, "Unique Merchants": 3,
    }))
    february = {"Food & Drink": 70.00, "Transport": 7.50, "Shopping": 21.25}
    eventually(lambda: spending(page), about(february))
    eventually(lambda: series(page, "Budget", "Actual Spend"), about(february))
    eventually(lambda: set(by_label(page, "Share")), set(february))
    eventually(lambda: chart(page, "Income vs Spend"), about({
        ("Income", "2025-02"): 30.00, ("Spend", "2025-02"): 98.75,
    }))
    eventually(lambda: sum(chart(page, "Daily").values()), about(98.75))
    eventually(lambda: sum(chart(page, "Merchants").values()), about(98.75))
    eventually(lambda: max(by_label(page, "Running").values()), about(98.75))
    eventually(
        lambda: in_log(page, "Date"), ["2025-02-02", "2025-02-05", "2025-02-09", "2025-02-14"]
    )


def test_the_category_filter(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)

    deselect(page, "Categories", "Utilities")
    deselect(page, "Categories", "Transport")

    left = {name: spent for name, spent in SPENT.items() if name not in ("Utilities", "Transport")}
    eventually(lambda: spending(page), about(left))
    eventually(lambda: sum(chart(page, "Daily").values()), about(146.25))
    eventually(
        lambda: set(by_label(page, "Merchants")), {"FAIRPRICE", "NETFLIX.COM", "ZXQ TRADING"}
    )
    eventually(lambda: max(by_label(page, "Running").values()), about(146.25))
    eventually(lambda: {"Utilities", "Transport"} & set(in_log(page, "Category")), set())
    # The money in the top row is for the selected months, whatever the category.
    eventually(lambda: kpis(page), about({**TOTALS, "Unique Merchants": 3}))


def test_transfers_are_hidden_until_switched_on(dashboard):
    page = dashboard(*LEDGER)
    eventually(lambda: spending(page), about(SPENT))

    switch(page, "Include Transfers")

    everything = {**SPENT, **HIDDEN}
    eventually(lambda: spending(page), about(everything))
    eventually(lambda: sum(chart(page, "Daily").values()), about(1486.25))
    eventually(lambda: max(by_label(page, "Running").values()), about(1486.25))
    eventually(lambda: {"JOHN TAN", "ATM CASH WITHDRAWAL"} <= set(by_label(page, "Merchants")), True)

    switch(page, "Include Transfers")

    eventually(lambda: spending(page), about(SPENT))


def test_income_is_hidden_from_the_log_until_switched_on(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)
    before = log_size(page)
    search(page, "SALARY")
    eventually(lambda: in_log(page, "Category"), [])

    switch(page, "Include Income")

    eventually(lambda: in_log(page, "Category"), ["Income"])
    search(page, "")
    eventually(lambda: log_size(page), before + 2)
    eventually(lambda: spending(page), about(SPENT))


def test_a_selection_without_spending_is_shown_as_empty(dashboard):
    page = dashboard(*LEDGER)

    choose_only(page, "Categories", "Income")

    eventually(lambda: spending_total(page), 0)
    eventually(lambda: kpis(page), about({**TOTALS, "Unique Merchants": 0}))


def spending_total(page) -> float:
    """What all charts of spending add up to, also when they show only a notice."""
    return page.evaluate(
        """() => [...document.querySelectorAll('.js-plotly-plot')]
            .filter(c => !(c._fullLayout.title.text || '').includes('Income'))
            .flatMap(c => c._fullData)
            .flatMap(t => Array.from((t.orientation === 'h' ? t.x : t.y) || []))
            .reduce((sum, value) => sum + value, 0)"""
    )


# ------------------------------------------------------------ importing a statement


def test_an_uploaded_statement_is_added(dashboard):
    page = dashboard(*LEDGER)

    upload(page, statement(
        f"03/04/2025,NETFLIX.COM {CARD},16.00,,MST",
        '2025-04-07,SALARY CREDIT APR,,"3,100.00",IBG',
        "2025/04/09,JOHN TAN,45.00,,ICT",
    ))

    assert numbers(message(page, "Success"))[0] == 3
    after = about({
        "Total Spent": 1547.25, "Total Income": 6130.00, "Net Flow": 4582.75,
        "Unique Merchants": 5,
    })
    eventually(lambda: kpis(page), after)
    eventually(lambda: selected(page, "Month"), ["2025-01", "2025-02", "2025-03", "2025-04"])
    eventually(lambda: spending(page)["Subscriptions"], about(31.00))

    reopen(page)
    eventually(lambda: kpis(page), after)


def test_uploading_the_same_statement_again_adds_nothing(dashboard):
    page = dashboard()
    before = kpis(page)

    upload(page, SAMPLE.read_bytes(), "again.csv")

    count = len(SAMPLE.read_text(encoding="utf-8-sig").strip().splitlines()) - 1
    assert numbers(message(page, "Success")) == [0, count]
    eventually(lambda: kpis(page), about(before))


def test_unreadable_rows_are_left_out_and_their_lines_are_named(dashboard):
    page = dashboard(*LEDGER)

    upload(page, statement(
        "03/04/2025,ZXQ ONE,1.00,,POS",      # line 2
        "someday,ZXQ TWO,2.00,,POS",         # line 3
        "05/04/2025,ZXQ THREE,4.00,,POS",    # line 4
        "06/04/2025,ZXQ FOUR,abc,,POS",      # line 5
        "07/04/2025,ZXQ FIVE,8.00,,POS",     # line 6
    ))

    assert numbers(message(page, "Success"))[0] == 3
    warning = message(page, "Warning")
    lines = re.search(r"lines?\b([\d\s,]|and)+", warning)
    assert lines, warning
    assert numbers(lines.group()) == [3, 5]
    eventually(lambda: kpis(page)["Total Spent"], about(1486.25 + 13.00))


@pytest.mark.parametrize(
    "content, reason",
    [
        (b"Name,Price\nKopi,1.20\n", r"format|statement|column"),
        (b"", r"empty|column|format|statement"),
        (b"\x89PNG\r\n\x1a\n\x00\xff\xfe", r"."),
        (statement(), r"no transactions"),
        (statement("someday,ZXQ,1.00,,POS", "05/01/2025,ZXQ,abc,,POS"), r"2 and 3"),
    ],
    ids=["other table", "empty file", "picture", "heading only", "only unreadable rows"],
)
def test_a_file_that_cannot_be_imported_is_rejected_with_the_reason(dashboard, content, reason):
    page = dashboard(*LEDGER)

    upload(page, content, "wrong.csv")

    assert re.search(reason, message(page, "Error"), re.I | re.S)
    expect(page.get_by_test_id("stSidebar").get_by_test_id("stAlertContentSuccess")).to_have_count(0)
    eventually(lambda: kpis(page), about(TOTALS))

    # The right file can be uploaded straight after.
    upload(page, statement("03/04/2025,ZXQ ONE,1.00,,POS"), "right.csv")
    assert numbers(message(page, "Success"))[0] == 1
    eventually(lambda: kpis(page)["Total Spent"], about(1487.25))


# ------------------------------------------------------------ the transaction log


def test_the_exported_log_has_every_detail(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)
    switch(page, "Include Transfers")
    switch(page, "Include Income")
    eventually(lambda: log_size(page), len(LEDGER))

    rows = exported(page)

    assert len(rows) == len(LEDGER)
    assert [row["Date"] for row in rows] == sorted((row["Date"] for row in rows), reverse=True)
    amount = next(name for name in rows[0] if name.startswith("Amount"))
    john = [(r["Date"], float(r[amount]), r["Category"], r["Code"]) for r in rows
            if r["Merchant"] == "JOHN TAN"]
    assert john == [
        ("2025-02-08", 30.00, "Income", "ICT"),
        ("2025-01-10", -25.00, "PayNow & FAST", "ICT"),
    ]
    netflix = next(r for r in rows if r["Merchant"] == "NETFLIX.COM")
    assert float(netflix[amount]) == about(-15.00)
    assert netflix["Category"] == "Subscriptions"
    assert netflix["Description"] == f"NETFLIX.COM {CARD}"


def test_searching_the_log(dashboard):
    page = dashboard(
        *LEDGER,
        "03/03/2025,GOOGLE*YOUTUBEPREMIUM G. SGP 30NOV 5264-7110-0000-0000,11.98,,",
        "04/03/2025,ZXQ (EAST) SHOP,5.00,,POS",
    )
    open_log(page)
    everything = log_size(page)

    for text, merchants in [
        ("NETFLIX", ["NETFLIX.COM"]),
        ("netflix", ["NETFLIX.COM"]),
        ("NetFlix.Com", ["NETFLIX.COM"]),
        ("youtube premium", ["YOUTUBE PREMIUM"]),        # only in the merchant
        ("google*youtube", ["YOUTUBE PREMIUM"]),         # only in the description
        ("gpc-000000000002", ["GRAB"]),
        ("fairprice", ["FAIRPRICE"] * 3),
        # As typed: these mean something else in a search pattern.
        ("(east", ["ZXQ (EAST) SHOP"]),
        ("netflix?com", []),
        ("n.tflix", []),
        ("grab|netflix", []),
    ]:
        search(page, text)
        eventually(lambda: in_log(page, "Merchant"), merchants)

    search(page, "")
    eventually(lambda: log_size(page), everything)


def test_the_export_holds_what_the_search_found(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)
    search(page, "grab")
    eventually(lambda: in_log(page, "Merchant"), ["GRAB"] * 2)

    assert [row["Merchant"] for row in exported(page)] == ["GRAB"] * 2


def test_changing_the_category_of_a_merchant(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)

    recategorise(page, "FAIRPRICE", "Shopping")

    main = page.get_by_test_id("stMain")
    expect(main.get_by_text(re.compile(r"categor\w+ .*(updated|saved)", re.I))).to_be_visible(
        timeout=WAIT * 1000
    )
    after = {name: spent for name, spent in SPENT.items() if name != "Food & Drink"}
    after["Shopping"] = 131.25
    eventually(lambda: spending(page), about(after))
    eventually(lambda: in_log(page, "Category"), ["Shopping"] * 3)

    reopen(page)
    eventually(lambda: spending(page), about(after))
    eventually(lambda: kpis(page), about(TOTALS))


def test_nothing_is_saved_until_the_button_is_pressed(dashboard):
    page = dashboard(*LEDGER)
    open_log(page)
    log = table(page, "Merchant")
    search(page, "NETFLIX")
    eventually(lambda: len(table_rows(log)), 1)

    type_in_table(page, log, 0, "Category", "Shopping")

    expect(page.get_by_role("button", name=re.compile("save category", re.I))).to_be_visible()
    reopen(page)
    eventually(lambda: spending(page), about(SPENT))


def test_uncategorised_transactions_are_pointed_out(dashboard):
    page = dashboard(*LEDGER, "05/03/2025,ZXQ UNKNOWN,5.00,,", "06/03/2025,ZXQ UNKNOWN,6.00,,")

    main = page.get_by_test_id("stMain")
    expect(main.get_by_test_id("stDataFrame").first).to_contain_text("ZXQ UNKNOWN")
    notice = main.get_by_test_id("stAlertContentWarning")
    expect(notice).to_contain_text(re.compile(r"\b2\b.*\b11\.00\b", re.S))


# ------------------------------------------------------------------- the budgets


def test_saving_a_budget(dashboard):
    page = dashboard(*LEDGER)
    eventually(lambda: budget_table(page), dict.fromkeys(SPENT, 0.0))

    set_budget(page, "Food & Drink", "120.50")
    save_budgets(page)
    saved = {**dict.fromkeys(SPENT, 0.0), "Food & Drink": 120.50}
    eventually(lambda: budget_table(page), about(saved))

    reopen(page)
    eventually(lambda: budget_table(page), about(saved))

    # The limit is for one month: three months are shown, then two, then one.
    limits = lambda: series(page, "Budget", "Budget Limit")["Food & Drink"]
    eventually(limits, about(361.50))
    deselect(page, "Month", "2025-03")
    eventually(limits, about(241.00))
    deselect(page, "Month", "2025-01")
    eventually(limits, about(120.50))
    eventually(lambda: series(page, "Budget", "Actual Spend")["Food & Drink"], about(70.00))


def test_a_new_category_gets_a_budget_row_and_saved_limits_stay(dashboard):
    page = dashboard(*LEDGER)
    set_budget(page, "Transport", "80")
    save_budgets(page)
    saved = {**dict.fromkeys(SPENT, 0.0), "Transport": 80.0}
    eventually(lambda: budget_table(page), saved)

    upload(page, statement("03/04/2025,COURSERA,50.00,,POS"))

    eventually(lambda: budget_table(page), {**saved, "Education": 0.0})
