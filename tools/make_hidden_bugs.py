"""
Creates hidden_bugs.dat: eight random one-line bugs that nobody has read.

Why they exist: the author of the test plan already knows the eight real bugs,
so a plan could be written around them without meaning to. These give the plan
a fair test.

How they are picked
-------------------
1. List every small change that could be made to the data code: flip a
   comparison, swap + and -, swap "and" and "or", swap & and |, flip True and
   False, change a whole number by one, or drop a "not".
2. Shuffle the list with a fixed seed.
3. Keep a change if at least one control test notices it, and at most 15% of
   them. None means it may not change what the app does. More than 15% means it
   breaks so much that catching it proves nothing.
4. Stop at eight, with at most one per function and three per file.

The script prints totals only, never the changes themselves.
"""

import ast
import base64
import json
import random
import sys
import tempfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bench  # noqa: E402
import shutil  # noqa: E402

SEED = 20261223
WANTED, PER_FILE, TOO_EASY = 8, 3, 0.15
FILES = ["core/transformer.py", "core/categoriser.py", "core/loader.py", "dashboard/data.py"]

COMPARE = {ast.Lt: ("<", "<="), ast.LtE: ("<=", "<"), ast.Gt: (">", ">="), ast.GtE: (">=", ">"),
           ast.Eq: ("==", "!="), ast.NotEq: ("!=", "=="), ast.In: ("in", "not in"), ast.NotIn: ("not in", "in"),
           ast.Is: ("is", "is not"), ast.IsNot: ("is not", "is")}
BINARY = {ast.Add: ("+", "-"), ast.Sub: ("-", "+"), ast.BitAnd: ("&", "|"), ast.BitOr: ("|", "&")}
BOOLEAN = {ast.And: ("and", "or"), ast.Or: ("or", "and")}


def offsets(source: bytes):
    starts = [0]
    for line in source.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    return lambda line, col: starts[line - 1] + col


def is_text(node) -> bool:
    return isinstance(node, ast.JoinedStr) or (isinstance(node, ast.Constant) and isinstance(node.value, str))


def candidates(file: str):
    """Yield (function, changed source) for every possible small change."""
    source = (bench.APP / file).read_text(encoding="utf-8").encode()
    at = offsets(source)
    tree = ast.parse(source)

    def between(left, right, pair):
        start, end = at(left.end_lineno, left.end_col_offset), at(right.lineno, right.col_offset)
        gap, (old, new) = source[start:end], pair
        if gap.count(old.encode()) == 1:
            return source[:start] + gap.replace(old.encode(), new.encode()) + source[end:]

    def visit(node, function):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            function = node.name
            children = node.body            # skips decorators and default values
        elif isinstance(node, ast.Call) and ast.unparse(node.func).startswith("log."):
            return                          # log messages do not matter here
        else:
            children = ast.iter_child_nodes(node)

        changed = None
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
            changed = between(node.left, node.comparators[0], COMPARE[type(node.ops[0])])
        elif isinstance(node, ast.BinOp) and type(node.op) in BINARY and not (is_text(node.left) or is_text(node.right)):
            changed = between(node.left, node.right, BINARY[type(node.op)])
        elif isinstance(node, ast.BoolOp):
            changed = between(node.values[0], node.values[1], BOOLEAN[type(node.op)])
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.Invert)):
            start, end = at(node.lineno, node.col_offset), at(node.operand.lineno, node.operand.col_offset)
            changed = source[:start] + source[end:]
        elif isinstance(node, ast.Constant) and type(node.value) in (bool, int):
            start, end = at(node.lineno, node.col_offset), at(node.end_lineno, node.end_col_offset)
            value = (not node.value) if isinstance(node.value, bool) else node.value + 1
            changed = source[:start] + repr(value).encode() + source[end:]
        if changed and function:
            yield function, changed.decode()
        for child in children:
            yield from visit(child, function)

    for top in tree.body:
        yield from visit(top, None)


def as_edit(file: str, changed: str) -> list[str]:
    """Store the change as (file, correct lines, buggy lines), unique in the file."""
    old, new = (bench.APP / file).read_text(encoding="utf-8").splitlines(True), changed.splitlines(True)
    first = next(i for i, (a, b) in enumerate(zip(old, new)) if a != b)
    last = next(i for i, (a, b) in enumerate(zip(reversed(old), reversed(new))) if a != b)
    end = len(old) - last
    while "".join(old).count("".join(old[first:end])) != 1:
        first, end = max(0, first - 1), min(len(old), end + 1)
    return [file, "".join(old[first:end]), "".join(new[first:end + len(new) - len(old)])]


def main() -> None:
    pool = [(file, function, changed) for file in FILES for function, changed in candidates(file)]
    random.Random(SEED).shuffle(pool)
    print(f"{len(pool)} possible changes")

    chosen, functions, per_file, tried, too_easy, unnoticed = [], set(), {}, 0, 0, 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for file, function, changed in pool:
            if len(chosen) == WANTED:
                break
            if (file, function) in functions or per_file.get(file, 0) == PER_FILE:
                continue
            try:
                ast.parse(changed)
            except SyntaxError:
                continue
            tried += 1
            bug = {"id": f"H{len(chosen) + 1}", "title": "sealed", "edits": [as_edit(file, changed)]}
            folder = Path(tmp) / str(tried)
            bench.make_copy(folder, bug)
            shutil.copytree(ROOT / "control_tests", folder / "tests", ignore=bench.SKIP)
            outcome = bench.run_suite(folder)
            noticed = sum(not passed for passed in outcome.values())
            if noticed == 0 and outcome:
                unnoticed += 1
            elif not outcome or noticed > TOO_EASY * len(outcome):
                too_easy += 1
            else:
                chosen.append(bug)
                functions.add((file, function))
                per_file[file] = per_file.get(file, 0) + 1
    if len(chosen) < WANTED:
        raise SystemExit(f"Only found {len(chosen)}")
    packed = base64.b64encode(zlib.compress(json.dumps(chosen).encode(), 9)).decode()
    (ROOT / "hidden_bugs.dat").write_text(packed + "\n", encoding="ascii")
    print(f"tried {tried}: {len(chosen)} kept, {unnoticed} unnoticed, {too_easy} too easy")


if __name__ == "__main__":
    main()
