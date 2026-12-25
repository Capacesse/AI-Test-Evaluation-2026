"""
analyse.py
==========
Turns the files in results/ into the numbers and the charts in the README.

    python analyse.py

scores.csv        all 20 suites, scored under the same conditions
scores_first.csv  an earlier scoring of the same suites, used to see how
                  repeatable the scores are
findings.csv      the faults each agent reported in the app

Writes summary.md, bugs_caught.png and tests_vs_bugs.png to results/.
"""

import random
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")  # draw to a file, without opening a window
import matplotlib.pyplot as plt  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"
GROUPS = {"Known": "K", "Later": "L", "Random": "H"}
COLOURS = {"unaided": "#257de0", "with-plan": "#f47230"}
LABELS = {"unaided": "Without a plan", "with-plan": "With the plan"}
NAMES = {
    "K1": "2025-01-02 read as 1 February",
    "K2": "Upload error replaced by a success message",
    "K3": "New transactions not shown after an upload",
    "K4": "Uploaded statement left on disk",
    "K5": "Two identical purchases stored as one",
    "K6": "App unusable without a database",
    "K7": "\"Budget saved\" message vanishes",
    "K8": "Crash for a second visitor on first start",
    "L1": "Crash when there is no spending to show",
    "L2": "Crash when searching for a bracket",
    "L3": "New category cannot get a budget",
    "L4": "Log closes and hides the \"saved\" message",
    "L5": "2025/01/05 read as 1 May",
    "L6": "GRAB*FOOD filed under Transport",
    "L7": "182 bank codes not recognised",
    "L8": "One month's budget against several months",
    "L9": "First transfer decides all later categories",
}
INK, MUTED, LINE = "#191919", "#666666", "#e3e3e3"


def load(file: str = "scores.csv") -> pd.DataFrame:
    """One row per suite, with the number of bugs caught in each group."""
    scores = pd.read_csv(RESULTS / file).sort_values("suite", ignore_index=True)
    for group, letter in GROUPS.items():
        scores[group] = scores[[c for c in scores if c[0] == letter and c[1:].isdigit()]].sum(axis=1)
    scores["Real"] = scores["Known"] + scores["Later"]
    reported = pd.read_csv(RESULTS / "findings.csv").groupby("suite").size()
    scores["Findings"] = scores["suite"].map(reported).fillna(0).astype(int)
    return scores


def interval(values: list[int], repeats: int = 10_000) -> tuple[float, float]:
    """
    95% bootstrap interval for the average.

    Draw as many suites as there are, with replacement, and note their
    average. Repeat many times. The middle 95% of the averages is the interval.
    """
    rng = random.Random(1)
    averages = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(repeats))
    return averages[int(0.025 * repeats)], averages[int(0.975 * repeats) - 1]


def chance_of_difference(a: list[int], b: list[int], repeats: int = 20_000) -> float:
    """
    Permutation test for two conditions.

    If the condition made no difference, the labels could be shuffled freely.
    Returns how often shuffled labels give a gap at least as large as the real one.
    """
    rng, pool = random.Random(1), a + b
    gap = abs(sum(a) / len(a) - sum(b) / len(b))
    hits = 0
    for _ in range(repeats):
        rng.shuffle(pool)
        x, y = pool[: len(a)], pool[len(a):]
        hits += abs(sum(x) / len(x) - sum(y) / len(y)) >= gap - 1e-9
    return (hits + 1) / (repeats + 1)


def compare(a: list[int], b: list[int], what: str) -> str:
    """One line on the gap between two conditions."""
    rng = random.Random(1)
    gaps = sorted(
        sum(rng.choices(b, k=len(b))) / len(b) - sum(rng.choices(a, k=len(a))) / len(a) for _ in range(10_000)
    )
    gap = sum(b) / len(b) - sum(a) / len(a)
    return (f"- {what}: {sum(a) / len(a):.1f} without the plan, {sum(b) / len(b):.1f} with it. "
            f"Difference {gap:+.1f} (95% interval {gaps[249]:+.1f} to {gaps[9_749]:+.1f}), "
            f"p = {chance_of_difference(a, b):.2g}.")


def repeatability(scores: pd.DataFrame, first: pd.DataFrame) -> str:
    """Compare two scorings of the same suites, bug by bug."""
    a, b = scores.set_index("suite"), first.set_index("suite")
    bugs = [c for c in scores if c[1:].isdigit()]
    both = a.index.intersection(b.index)
    differs = a.loc[both, bugs] != b.loc[both, bugs]
    lines = [f"{len(both)} suites were scored twice. The verdict differed in {int(differs.sum().sum())} of {differs.size} checks:"]
    lines += [f"- {suite}, {bug}: {'caught' if b.at[suite, bug] else 'missed'} the first time, "
              f"{'caught' if a.at[suite, bug] else 'missed'} the second"
              for suite in both for bug in bugs if differs.at[suite, bug]]
    lines += ["", "Averages in the first scoring (known, later, random, false alarms in all):"]
    for condition, group in first.groupby("condition"):
        lines.append(f"- {LABELS[condition]}: {group['Known'].mean():.1f}, {group['Later'].mean():.1f}, "
                     f"{group['Random'].mean():.1f}, {group['false_alarms'].sum()}")
    return "\n".join(lines) + "\n"


def summary(scores: pd.DataFrame) -> str:
    sizes = {"Known": 8, "Later": 9, "Random": 8}
    lines = ["| Condition | Suites | Tests per suite | False alarms | "
             + " | ".join(f"{g} bugs caught (of {n})" for g, n in sizes.items()) + " |",
             "| --- " * (4 + len(sizes)) + "|"]
    for condition, group in scores.groupby("condition", sort=False):
        cells = [f"`{condition}`", str(len(group)),
                 f"{group['tests'].min()} to {group['tests'].max()}", str(group["false_alarms"].sum())]
        for name in sizes:
            low, high = interval(group[name].tolist())
            cells.append(f"{group[name].mean():.1f} (95% interval {low:.1f} to {high:.1f})")
        lines.append("| " + " | ".join(cells) + " |")

    without, with_plan = (scores[scores["condition"] == c] for c in COLOURS)
    lines += ["", "p is the chance of a gap at least this large if the plan made no difference.", ""]
    for name, what in (("Known", "Known bugs caught"), ("Later", "Later bugs caught"), ("Real", "Real bugs caught, known and later")):
        lines.append(compare(without[name].tolist(), with_plan[name].tolist(), what))
    lines.append(compare(without["tests"].tolist(), with_plan["tests"].tolist(), "Tests written"))
    lines.append(compare(without["Findings"].tolist(), with_plan["Findings"].tolist(), "Faults in the app that the agent reported"))

    # One agent saw part of the output of two earlier runs. Does its suite matter?
    others = with_plan[with_plan["suite"] != "with-plan-05"]
    lines += ["", f"Without with-plan-05, the average with the plan is {others['Known'].mean():.1f} known "
                  f"and {others['Later'].mean():.1f} later bugs."]
    lines.append(f"Correlation between the number of tests and the real bugs caught: "
                 f"{scores['tests'].corr(scores['Real']):+.2f}.")

    lines += ["", "| Bug | Without the plan | With the plan |", "| --- | --- | --- |"]
    for bug, name in NAMES.items():
        lines.append(f"| {bug}: {name} | {without[bug].sum()} of {len(without)} | {with_plan[bug].sum()} of {len(with_plan)} |")
    return "\n".join(lines) + "\n"


def chart_bugs(scores: pd.DataFrame, path: Path) -> None:
    """How many suites caught each real bug, with and without the plan?"""
    share = scores.groupby("condition")[list(NAMES)].mean() * 10
    order = share.sum().sort_values(kind="stable").index
    fig, ax = plt.subplots(figsize=(7.6, 6.4), dpi=200, facecolor="white")
    for y, bug in enumerate(order):
        a, b = share.loc["unaided", bug], share.loc["with-plan", bug]
        if a != b:
            ax.plot([a, b], [y, y], color="#c9c9c9", linewidth=3, zorder=2, solid_capstyle="round")
        nudge = 0.21 if a == b else 0  # side by side instead of on top of each other
        for value, condition, side in ((a, "unaided", 1), (b, "with-plan", -1)):
            ax.scatter(value, y + side * nudge, s=62, color=COLOURS[condition], edgecolor="white", linewidth=1.2,
                       zorder=3, label=LABELS[condition] if y == 0 else None)
    ax.set_yticks(range(len(order)), [NAMES[b] for b in order])
    ax.set_xlim(-0.4, 10.4)
    ax.set_xticks([0, 2, 4, 6, 8, 10])
    ax.set_ylim(-0.7, len(order) - 0.3)
    ax.set_xlabel("Suites that caught the bug (of 10)", color=MUTED, fontsize=9.5)
    ax.tick_params(axis="x", colors=MUTED, labelsize=9, length=0)
    ax.tick_params(axis="y", labelcolor=INK, labelsize=9, length=0)
    ax.grid(axis="x", color=LINE, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK,
              loc="lower left", bbox_to_anchor=(-0.02, 1.0), ncols=2, handletextpad=0.3, columnspacing=1.4)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def chart(scores: pd.DataFrame, path: Path) -> None:
    """Does a suite with more tests catch more real bugs?"""
    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=200, facecolor="white")
    for condition, group in scores.groupby("condition", sort=False):
        shift = 0.14 if condition == "unaided" else -0.14  # so that equal suites do not hide each other
        ax.scatter(group["tests"], group["Real"] + shift, s=95, color=COLOURS[condition],
                   edgecolor="white", linewidth=1.5, zorder=3, label=LABELS[condition])
    # Label only the largest and the smallest suite
    for index, offset in ((scores["tests"].idxmax(), -24), (scores["tests"].idxmin(), -24)):
        row = scores.loc[index]
        ax.annotate(f"{row['tests']} tests, {row['Real']} bugs", (row["tests"], row["Real"]),
                    xytext=(0, offset), textcoords="offset points", ha="center", fontsize=9, color=INK)

    ax.set_ylim(0, 17.9)
    ax.set_yticks([0, 5, 10, 15, 17])
    ax.set_xlim(max(0, scores["tests"].min() - 45), scores["tests"].max() + 45)
    ax.set_xlabel("Tests in the suite", color=MUTED, fontsize=9.5)
    ax.set_ylabel("Real bugs caught (of 17)", color=MUTED, fontsize=9.5)
    ax.tick_params(colors=MUTED, labelsize=9, length=0)
    ax.grid(axis="y", color=LINE, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(LINE)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK, loc="lower right")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def main() -> None:
    scores = load()
    text = summary(scores) + "\n" + repeatability(scores, load("scores_first.csv"))
    (RESULTS / "summary.md").write_text(text, encoding="utf-8")
    chart_bugs(scores, RESULTS / "bugs_caught.png")
    chart(scores, RESULTS / "tests_vs_bugs.png")
    print(text)
    print(f"Saved to {RESULTS}")


if __name__ == "__main__":
    main()
