"""
bench.py
========
Measures how many bugs a test suite would catch.

    python bench.py check               prove that every broken copy is really broken
    python bench.py new unaided         make a folder for Claude to write tests in
    python bench.py new with-plan       the same, with the test plan included
    python bench.py new with-checklist  the same, with the risk checklist included
    python bench.py score unaided-01    score the tests written in that folder

How a suite is scored
---------------------
1. Run it twice on the correct app. A test that fails here is a false alarm,
   and is ignored from then on.
2. Run it on each broken copy. The bug counts as caught if at least one of the
   remaining tests fails, and fails again on a second, fresh copy. Scoring stops
   at the first such test, because one is enough.
"""

import argparse
import ast
import base64
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bugs import KNOWN_BUGS, LATER_BUGS

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
WORKSPACE = ROOT / "workspace"
RESULTS = ROOT / "results"
TEST_PLAN = ROOT / "test_plan.md"
RISK_CHECKLIST = ROOT / "risk_checklist.md"

# Outside this project on purpose: Claude must not be able to see bugs.py.
TRIALS = ROOT.parent / "ai-test-trials"

CONDITIONS = ("unaided", "with-plan", "with-checklist")
TIMEOUT_SECONDS = 30 * 60
SKIP = shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.db", "*.pyc")


# ── Broken copies ─────────────────────────────────────────────────────────────

def load_hidden_bugs() -> list[dict]:
    """
    The eight random bugs. They are packed, not encrypted: the point is only
    that nobody reads them by accident before the test plan is finished.
    """
    packed = (ROOT / "hidden_bugs.dat").read_text(encoding="ascii")
    return json.loads(zlib.decompress(base64.b64decode(packed)))


def make_copy(dest: Path, bug: dict | None = None) -> None:
    """Copy the app, then put one bug back (or none, for the correct app)."""
    shutil.copytree(APP, dest, ignore=SKIP)
    for file, correct, buggy in (bug["edits"] if bug else []):
        path = dest / file
        text = path.read_text(encoding="utf-8")
        if text.count(correct) != 1:
            raise SystemExit(f"{bug['id']}: cannot find the code to change in {file}")
        path.write_text(text.replace(correct, buggy), encoding="utf-8")


# ── Running tests ─────────────────────────────────────────────────────────────

def _test_name(folder: Path, case: ET.Element) -> str:
    """Turn a report entry into 'tests/test_x.py::test_name'."""
    parts = case.get("classname", "").split(".")
    for i in range(len(parts), 0, -1):
        file = Path(*parts[:i]).as_posix() + ".py"
        if (folder / file).exists():
            return "::".join([file, *parts[i:], case.get("name")])
    return case.get("name")


def run_suite(
    folder: Path, files: list[str] | None = None, name_has: str = "", stop_at_first: bool = False
) -> dict[str, bool]:
    """
    Run the tests in folder/tests. Returns {test name: did it pass?}.

    files          only these test files, in this order
    name_has       only tests with this text in their name
    stop_at_first  tests after the first failure are not run or returned
    """
    report = folder / "report.xml"
    command = [
        sys.executable, "-m", "pytest", *(files or ["tests"]),
        "-q", "-p", "no:cacheprovider", f"--junitxml={report}",
        f"--rootdir={folder}",  # a suite may bring its own pytest.ini
        *(["-k", name_has] if name_has else []), *(["-x"] if stop_at_first else []),
    ]
    try:
        subprocess.run(command, cwd=folder, capture_output=True, timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        print(f"  {folder.name}: stopped after {TIMEOUT_SECONDS // 60} minutes")
    if not report.exists():
        return {}

    outcome: dict[str, bool] = {}
    for case in ET.parse(report).getroot().iter("testcase"):
        if case.find("skipped") is not None:
            continue
        passed = case.find("failure") is None and case.find("error") is None
        name = _test_name(folder, case)
        outcome[name] = outcome.get(name, True) and passed
    return outcome


def fastest_first(folder: Path) -> list[str]:
    """The test files in order of speed, going by the run just made there."""
    seconds: dict[str, float] = {}
    for case in ET.parse(folder / "report.xml").getroot().iter("testcase"):
        file = _test_name(folder, case).split("::")[0]
        seconds[file] = seconds.get(file, 0.0) + float(case.get("time") or 0)
    return sorted(seconds, key=lambda file: seconds[file])


# ── Scoring ───────────────────────────────────────────────────────────────────

def score_suite(tests: Path, bugs: list[dict], jobs: int, own_test: bool = False) -> dict:
    """
    Score one test suite.

    Returns the number of tests, the false alarms, and for each bug the test
    that caught it first (an empty list means it was missed).

    With own_test, each bug is only tried with the test named after it, such
    as test_k1_… for K1.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:

        def fresh_copy(name: str, bug: dict | None = None) -> Path:
            folder = Path(tmp) / name
            make_copy(folder, bug)
            shutil.copytree(tests, folder / "tests", ignore=SKIP)
            if not (folder / "tests" / "conftest.py").exists():
                shutil.copy(WORKSPACE / "conftest.py", folder / "tests")
            return folder

        # Step 1: the correct app, twice. The second run uses the file order
        # that the broken copies get, so a test that depends on the order also
        # counts as a false alarm.
        folder = fresh_copy("correct-1")
        first = run_suite(folder)
        if not first:
            raise SystemExit("No tests ran on the correct app. Is the tests folder empty?")
        files = fastest_first(folder)
        second = run_suite(fresh_copy("correct-2"), files)
        reliable = {t for t, passed in first.items() if passed and second.get(t)}
        false_alarms = sorted(set(first) - reliable)

        # Step 2: each broken copy. A failure only counts if it happens again
        # on a fresh copy, so one unlucky timing problem is not a catch.
        def fails_again(bug: dict, failed: set[str], name: str) -> set[str]:
            if not failed:
                return set()
            again = run_suite(fresh_copy(name, bug), sorted({t.split("::")[0] for t in failed}))
            return {t for t in failed if not again.get(t, False)}

        def try_bug(bug: dict) -> tuple[str, list[str]]:
            name_has = f"test_{bug['id'].lower()}_" if own_test else ""
            expected = {t for t in reliable if name_has in t}

            # One failing test is enough, so stop there.
            result = run_suite(fresh_copy(bug["id"], bug), files, name_has, stop_at_first=True)
            failed = {t for t in expected if result.get(t) is False}
            caught = fails_again(bug, failed, f"{bug['id']}-again")

            if not caught and not expected <= set(result):
                # It stopped early, but not for a test that counts. Run them all.
                result = run_suite(fresh_copy(f"{bug['id']}-full", bug), files, name_has)
                failed = {t for t in expected if not result.get(t, False)}
                caught = fails_again(bug, failed, f"{bug['id']}-full-again")

            print(f"  {bug['id']} done", flush=True)
            return bug["id"], sorted(caught)

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            caught_by = dict(pool.map(try_bug, bugs))

    return {"tests": len(first), "false_alarms": false_alarms, "caught_by": caught_by}


# ── Preparing the copy Claude works on ────────────────────────────────────────

def strip_python_comments(source: str) -> str:
    """
    Remove comments and docstrings, and leave the code alone.

    Several comments explain bugs that were fixed ("a message shown here would
    be wiped by the rerun"). Leaving them in would give the answers away.
    """
    lines = source.splitlines(keepends=True)

    drop: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)):
            if ast.get_docstring(node, clean=False) is not None and len(node.body) > 1:
                doc = node.body[0]
                drop.update(range(doc.lineno, doc.end_lineno + 1))

    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start
            kept = lines[row - 1][:col].rstrip()
            if kept:
                lines[row - 1] = kept + "\n"
            else:
                drop.add(row)

    text = "".join(line for number, line in enumerate(lines, 1) if number not in drop)
    return re.sub(r"\n{4,}", "\n\n\n", text).lstrip("\n")


def make_workspace(dest: Path, condition: str) -> None:
    """The folder Claude works in: the correct app, a task, and no hints."""
    make_copy(dest)
    for path in dest.rglob("*.py"):
        path.write_text(strip_python_comments(path.read_text(encoding="utf-8")), encoding="utf-8")
    for path in dest.rglob("*.sql"):
        text = re.sub(r"[ \t]*--[^\n]*", "", path.read_text(encoding="utf-8"))
        path.write_text(text, encoding="utf-8")

    (dest / "tests").mkdir()
    shutil.copy(WORKSPACE / "conftest.py", dest / "tests")
    shutil.copy(WORKSPACE / "ABOUT.md", dest)

    task = (WORKSPACE / "TASK.md").read_text(encoding="utf-8")
    if condition == "with-plan":
        # Without the note under the title, because it mentions the trials.
        plan = TEST_PLAN.read_text(encoding="utf-8")
        title, sections = plan.splitlines()[0], plan[plan.index("\n## "):]
        (dest / "TEST_PLAN.md").write_text(f"{title}\n{sections}", encoding="utf-8")
        task += (WORKSPACE / "TASK_WITH_PLAN.md").read_text(encoding="utf-8")
    if condition == "with-checklist":
        shutil.copy(RISK_CHECKLIST, dest / "RISK_CHECKLIST.md")
        task += (WORKSPACE / "TASK_WITH_CHECKLIST.md").read_text(encoding="utf-8")
    (dest / "TASK.md").write_text(task, encoding="utf-8")


# ── Commands ──────────────────────────────────────────────────────────────────

def command_check(jobs: int) -> None:
    print("Real bugs: each must be caught by the test written for it.")
    known = score_suite(ROOT / "reference_tests", KNOWN_BUGS + LATER_BUGS, jobs, own_test=True)
    print("\nHidden bugs: each must be noticed by at least one control test.")
    hidden = score_suite(ROOT / "control_tests", load_hidden_bugs(), jobs)

    print()
    problems = len(known["false_alarms"]) + len(hidden["false_alarms"])
    for bug in KNOWN_BUGS + LATER_BUGS:
        ok = bool(known["caught_by"][bug["id"]])
        problems += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {bug['id']}  {bug['title']}")
    for bug_id, tests in hidden["caught_by"].items():
        problems += not tests
        print(f"{'ok  ' if tests else 'FAIL'} {bug_id}  sealed")
    print(f"\nFalse alarms on the correct app: "
          f"{len(known['false_alarms']) + len(hidden['false_alarms'])}")
    print("Everything works." if not problems else f"{problems} problem(s) found.")


def command_new(condition: str) -> None:
    if condition == "with-plan" and "NOT REVIEWED YET" in TEST_PLAN.read_text(encoding="utf-8"):
        raise SystemExit("Review test_plan.md first, then delete its 'NOT REVIEWED YET' line.")
    TRIALS.mkdir(exist_ok=True)
    # Go on after the published suites, so that scoring does not overwrite them.
    names = [p.name for folder in (TRIALS, RESULTS / "suites") for p in folder.glob(f"{condition}-[0-9]*")]
    taken = [int(name.rsplit("-", 1)[1]) for name in names]
    dest = TRIALS / f"{condition}-{max(taken, default=0) + 1:02d}"
    make_workspace(dest, condition)
    print(f"Created {dest}")
    print("Open that folder in Claude and ask it to follow TASK.md.")
    print(f"Then come back here and run:  python bench.py score {dest.name}")


def command_score(name: str, jobs: int) -> None:
    tests = TRIALS / name / "tests"
    if not tests.exists():
        raise SystemExit(f"There is no tests folder in {TRIALS / name}")
    bugs = KNOWN_BUGS + LATER_BUGS + load_hidden_bugs()
    print(f"Scoring {name} against {len(bugs)} broken copies. This takes a while.")
    result = score_suite(tests, bugs, jobs)
    save_result(name, tests, result)

    caught = {bug_id for bug_id, tests_ in result["caught_by"].items() if tests_}
    print(f"\n{name}: {result['tests']} tests, {len(result['false_alarms'])} false alarm(s)")
    for letter, label in (("K", "Known bugs"), ("L", "Later bugs"), ("H", "Random bugs")):
        ids = [b["id"] for b in bugs if b["id"].startswith(letter)]
        hits = [i for i in ids if i in caught]
        print(f"{label:<12} caught {len(hits)} of {len(ids)}   missed: "
              f"{', '.join(i for i in ids if i not in caught) or 'none'}")
    print(f"\nSaved to {RESULTS / 'scores.csv'}")


def save_result(name: str, tests: Path, result: dict) -> None:
    """Keep the suite itself, one row of scores, and which test caught what."""
    RESULTS.mkdir(exist_ok=True)
    shutil.rmtree(RESULTS / "suites" / name, ignore_errors=True)
    shutil.copytree(tests, RESULTS / "suites" / name, ignore=SKIP)

    row = {
        "suite": name,
        "condition": name.rsplit("-", 1)[0],
        "tests": result["tests"],
        "false_alarms": len(result["false_alarms"]),
        **{bug_id: int(bool(t)) for bug_id, t in result["caught_by"].items()},
    }
    evidence = [
        {"suite": name, "bug": bug_id, "test": t}
        for bug_id, tests_ in result["caught_by"].items() for t in tests_
    ]
    _replace_rows(RESULTS / "scores.csv", name, [row], list(row))
    _replace_rows(RESULTS / "caught_by.csv", name, evidence, ["suite", "bug", "test"])


def _replace_rows(path: Path, suite: str, rows: list[dict], columns: list[str]) -> None:
    """Write rows for one suite, replacing any it already had."""
    kept = []
    if path.exists():
        with path.open(newline="", encoding="utf-8") as f:
            kept = [r for r in csv.DictReader(f) if r["suite"] != suite]
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(sorted(kept + rows, key=lambda r: r["suite"]))


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure how many bugs a test suite catches.")
    default_jobs = max(1, min(4, (os.cpu_count() or 2) // 2))
    parser.add_argument("--jobs", type=int, default=default_jobs,
                        help=f"broken copies to test at the same time (default {default_jobs})")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("new").add_argument("condition", choices=CONDITIONS)
    commands.add_parser("score").add_argument("name", help="for example unaided-01")
    args = parser.parse_args()

    if args.command == "check":
        command_check(args.jobs)
    elif args.command == "new":
        command_new(args.condition)
    else:
        command_score(args.name, args.jobs)


if __name__ == "__main__":
    main()
