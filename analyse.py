"""
analyse.py
==========
Turns the files in results/ into the numbers and the charts in the README.

    python analyse.py

scores.csv        all 34 suites, scored under the same conditions
scores_first.csv  an earlier scoring of the first 20 suites, used to see how
                  repeatable the scores are
findings.csv      the faults each agent reported in the app

Writes summary.md, bugs_caught.png and tests_vs_bugs.png to results/.
"""

import math
import random
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")  # draw to a file, without opening a window
import matplotlib.pyplot as plt  # noqa: E402

RESULTS = Path(__file__).resolve().parent / "results"
GROUPS = {"Known": "K", "Later": "L", "Random": "H"}
COLOURS = {"unaided": "#257de0", "with-plan": "#f47230", "with-checklist": "#00b894"}
MARKERS = {"unaided": "o", "with-plan": "s", "with-checklist": "D"}
LABELS = {"unaided": "No help", "with-plan": "Test plan", "with-checklist": "Risk checklist"}
ROUND_TWO = ["unaided-11", "unaided-12", "unaided-13", "unaided-14"]  # and all with a checklist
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


def together(group: pd.DataFrame, size: int) -> float:
    """
    How many of the 17 real bugs do that many suites catch together?

    The average over all possible teams from this group. A bug gets away from a
    team if every suite in it misses the bug, so for each bug it is enough to
    count the teams that can be made of the suites that miss it.
    """
    teams = math.comb(len(group), size)
    return sum(1 - math.comb(int((group[bug] == 0).sum()), size) / teams for bug in NAMES)


def gain_from_a_second(group: pd.DataFrame) -> tuple[float, float]:
    """
    How many more real bugs do two suites catch than one? Also returns the
    margin: two standard errors, which covers the true value about 95% of the time.

    The error comes from the jackknife: leave out one suite at a time, and see
    how much the answer moves.
    """
    def gain(suites: pd.DataFrame) -> float:
        return together(suites, 2) - together(suites, 1)

    without_one = [gain(group.drop(index)) for index in group.index]
    average, n = sum(without_one) / len(group), len(group)
    return gain(group), 2 * math.sqrt((n - 1) / n * sum((x - average) ** 2 for x in without_one))


def compare(a: list[int], b: list[int], what: str) -> str:
    """One line on the gap between suites without help (a) and with help (b)."""
    rng = random.Random(1)
    gaps = sorted(
        sum(rng.choices(b, k=len(b))) / len(b) - sum(rng.choices(a, k=len(a))) / len(a) for _ in range(10_000)
    )
    gap = sum(b) / len(b) - sum(a) / len(a)
    return (f"- {what}: {sum(a) / len(a):.1f} without, {sum(b) / len(b):.1f} with. "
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


def overview(scores: pd.DataFrame, groups: dict[str, pd.DataFrame]) -> list[str]:
    """A table with one row per group of suites."""
    sizes = {"Known": 8, "Later": 9, "Random": 8}
    lines = ["| Suites | Number | Tests per suite | False alarms | "
             + " | ".join(f"{g} bugs caught (of {n})" for g, n in sizes.items()) + " |",
             "| --- " * (4 + len(sizes)) + "|"]
    for name, group in groups.items():
        cells = [name, str(len(group)),
                 f"{group['tests'].min()} to {group['tests'].max()}", str(group["false_alarms"].sum())]
        for kind in sizes:
            low, high = interval(group[kind].tolist())
            cells.append(f"{group[kind].mean():.1f} (95% interval {low:.1f} to {high:.1f})")
        lines.append("| " + " | ".join(cells) + " |")
    return lines


def summary(scores: pd.DataFrame) -> str:
    alone, plan, checklist = (scores[scores["condition"] == c] for c in COLOURS)
    second = alone[alone["suite"].isin(ROUND_TWO)]
    first = alone[~alone["suite"].isin(ROUND_TWO)]
    lines = overview(scores, {
        "`unaided`, both rounds": alone, "`unaided`, first round": first, "`unaided`, second round": second,
        "`with-plan`": plan, "`with-checklist`": checklist,
    })

    lines += ["", "p is the chance of a gap at least this large if the help made no difference.", ""]
    measures = {"Known": "Known bugs caught", "Later": "Later bugs caught",
                "Real": "Real bugs caught, known and later", "tests": "Tests written"}
    for title, before, after in (
        ("Test plan, against the ten suites without help from the same round", first, plan),
        ("Risk checklist, against all 14 suites without help", alone, checklist),
        ("Risk checklist, against the four suites without help from the same round", second, checklist),
    ):
        lines += [f"**{title}**", ""]
        lines += [compare(before[name].tolist(), after[name].tolist(), what) for name, what in measures.items()]
        lines.append("")

    # The opening message differed between the rounds, so this is compared within each round.
    lines += ["**Faults in the app that the agent reported**", ""]
    lines.append(compare(first["Findings"].tolist(), plan["Findings"].tolist(), "Test plan"))
    lines.append(compare(second["Findings"].tolist(), checklist["Findings"].tolist(), "Risk checklist"))

    # One agent saw part of the output of two earlier runs. Does its suite matter?
    others = plan[plan["suite"] != "with-plan-05"]
    lines += ["", f"Without with-plan-05, the average with the plan is {others['Known'].mean():.1f} known "
                  f"and {others['Later'].mean():.1f} later bugs."]
    lines.append(f"Correlation between the number of tests and the real bugs caught, all {len(scores)} suites: "
                 f"{scores['tests'].corr(scores['Real']):+.2f}.")

    # Not planned before the experiment, but worked out afterwards from the same scores.
    lines += ["", "**Real bugs (of 17) that several suites catch together, on average over all possible teams**", "",
              "| Suites | One | Two | Three | Gain from the second |", "| --- | --- | --- | --- | --- |"]
    for name, group in zip(LABELS.values(), (alone, plan, checklist)):
        gain, margin = gain_from_a_second(group)
        lines.append(f"| {name} | " + " | ".join(f"{together(group, size):.1f}" for size in (1, 2, 3))
                     + f" | {gain:+.1f}, give or take {margin:.1f} |")

    lines += ["", "| Bug | " + " | ".join(LABELS.values()) + " |", "| --- | --- | --- | --- |"]
    for bug, name in NAMES.items():
        cells = [f"{group[bug].sum()} of {len(group)}" for group in (alone, plan, checklist)]
        lines.append(f"| {bug}: {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def chart_bugs(scores: pd.DataFrame, path: Path) -> None:
    """What share of the suites caught each real bug? Bugs that every suite caught are left out."""
    share = scores.groupby("condition")[list(NAMES)].mean() * 100
    order = [bug for bug in share.sum().sort_values(kind="stable").index if share[bug].min() < 100]
    fig, ax = plt.subplots(figsize=(7.6, 0.62 * len(order) + 1.2), dpi=200, facecolor="white")
    for y in range(len(order)):
        if y % 2 == 0:
            ax.axhspan(y - 0.5, y + 0.5, color="#f7f7f7", zorder=0)
    for condition, shift in zip(COLOURS, (0.25, 0, -0.25)):
        ax.scatter(share.loc[condition, order], [y + shift for y in range(len(order))], s=52,
                   color=COLOURS[condition], marker=MARKERS[condition], edgecolor="white", linewidth=1,
                   zorder=3, label=LABELS[condition], clip_on=False)
    ax.set_yticks(range(len(order)), [NAMES[b] for b in order])
    ax.set_xlim(-3, 103)
    ax.set_xticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.set_ylim(-0.5, len(order) - 0.5)
    ax.set_xlabel("Suites that caught the bug", color=MUTED, fontsize=9.5)
    ax.tick_params(axis="x", colors=MUTED, labelsize=9, length=0)
    ax.tick_params(axis="y", labelcolor=INK, labelsize=9, length=0)
    ax.grid(axis="x", color=LINE, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.legend(frameon=False, fontsize=9, labelcolor=INK,
              loc="lower left", bbox_to_anchor=(-0.02, 1.0), ncols=3, handletextpad=0.3, columnspacing=1.4)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def chart(scores: pd.DataFrame, path: Path) -> None:
    """Does a suite with more tests catch more real bugs?"""
    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=200, facecolor="white")
    for condition, shift in zip(COLOURS, (0.2, 0, -0.2)):  # so that equal suites do not hide each other
        group = scores[scores["condition"] == condition]
        ax.scatter(group["tests"], group["Real"] + shift, s=78, color=COLOURS[condition],
                   marker=MARKERS[condition], edgecolor="white", linewidth=1.3, zorder=3, label=LABELS[condition])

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
