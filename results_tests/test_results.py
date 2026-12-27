"""
Do the README and the web page say the same as the scores?

    python -m pytest results_tests
"""

import json
import re
import sys
from itertools import combinations
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "page")]
import analyse  # noqa: E402
import build  # noqa: E402

README = (ROOT / "README.md").read_text(encoding="utf-8")
# The same text on one line, without bullets and bold, so that a sentence is found however the README is laid out.
SENTENCES = " ".join(re.sub(r"^\s*- |\*\*", "", README, flags=re.M).split())
PAGE = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
SCORES = analyse.load()
GROUPS = [SCORES[SCORES["condition"] == condition] for condition in analyse.LABELS]
ALONE, PLAN, CHECKLIST = GROUPS


def row(first_cell: str) -> list[str]:
    """The other cells of the README's table row that starts with this text."""
    found = re.findall(rf"^\| {re.escape(first_cell)} *\|(.*)\|$", README, flags=re.M)
    assert len(found) == 1, f"{len(found)} rows start with {first_cell!r}"
    return [cell.strip() for cell in found[0].split("|")]


@pytest.mark.parametrize("cell, column, digits", [
    ("Random code changes caught (of 8)", "Random", 1), ("Real bugs caught (of 17)", "Real", 1), ("Tests written", "tests", 0)])
def test_averages_in_the_results_table(cell, column, digits):
    assert row(cell) == [f"{group[column].mean():.{digits}f}" for group in GROUPS]


def test_numbers_in_the_text():
    smallest, largest = SCORES.loc[SCORES["tests"].idxmin()], SCORES.loc[SCORES["tests"].idxmax()]
    missed = 17 - SCORES["Real"]
    second = ALONE[ALONE["suite"].isin(analyse.ROUND_TWO)]
    for text in (
        f"with {smallest['tests']} tests, caught {smallest['Real']} real bugs. The largest, with {largest['tests']}, caught {largest['Real']}.",
        f"{(SCORES['Random'] == 8).sum()} of the {len(SCORES)} suites were perfect",
        f"those with the checklist reported {CHECKLIST['Findings'].mean():.1f} on average and those without {second['Findings'].mean():.1f}",
        {(1, 6): "each of them missed between one and six of the 17 real bugs"}[missed.min(), missed.max()],
    ):
        assert text in SENTENCES


@pytest.mark.parametrize("bug", [bug for bug in analyse.NAMES if SCORES[bug].min() == 0])
def test_table_of_bugs_that_got_through(bug):
    kind = "Known" if bug[0] == "K" else "Later"
    assert row(analyse.NAMES[bug]) == [kind] + [f"{group[bug].sum()} of {len(group)}" for group in GROUPS]


def every_team(group, size: int) -> list[int]:
    """What each possible team catches together, counted one by one. This is slower than analyse.together, but simpler."""
    caught = [{bug for bug in analyse.NAMES if suite[bug]} for _, suite in group.iterrows()]
    return [len(set().union(*team)) for team in combinations(caught, size)]


def test_what_several_suites_catch_together():
    for label, group in zip(("No help", "Test plan", "Risk checklist"), GROUPS):
        teams = [every_team(group, size) for size in (1, 2, 3)]
        averages = [sum(caught) / len(caught) for caught in teams]
        assert [analyse.together(group, size) for size in (1, 2, 3)] == pytest.approx(averages)
        assert row(label) == [f"{average:.1f}" for average in averages]


def test_pairs_that_are_no_better_than_the_better_suite():
    alone = ALONE["Real"].tolist()
    better = [max(pair) for pair in combinations(alone, 2)]
    no_gain = sum(both == best for both, best in zip(every_team(ALONE, 2), better))
    assert f"in {no_gain} of the {len(better)} pairs without help" in SENTENCES


def test_summary_is_up_to_date():
    text = analyse.summary(SCORES) + "\n" + analyse.repeatability(SCORES, analyse.load("scores_first.csv"))
    assert (ROOT / "results" / "summary.md").read_text(encoding="utf-8") == text


def test_page_is_up_to_date():
    assert build.build() == PAGE, "Run: python page/build.py"
    assert not re.search(r"{{\w+}}", PAGE)


def test_page_has_every_suite_and_every_real_bug():
    data = json.loads(re.search(r"const DATA = (\{.*\});", PAGE)[1])
    assert sorted(17 - len(suite["missed"]) for suites in data["suites"].values() for suite in suites) == sorted(SCORES["Real"])
    assert [bug["id"] for bug in data["bugs"]] == list(analyse.NAMES)
    drawn = set(re.findall(r'<symbol id="(\w+)"', PAGE))
    assert drawn == {bug["id"] for bug in data["bugs"] if bug["caught"]}, "every bug that was ever caught needs a drawing"
