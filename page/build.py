"""
build.py
========
Makes the web page docs/index.html from the results.

    python page/build.py

template.html  the page itself, with gaps such as {{two}} for the numbers
insects.svg    a drawing for every bug that was ever caught
"""

import base64
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from analyse import LABELS, NAMES, ROUND_TWO, load, together  # noqa: E402

PAGE = HERE.parent / "docs" / "index.html"


def build() -> str:
    scores = load()
    groups = {condition: scores[scores["condition"] == condition] for condition in LABELS}
    averages = {condition: [together(group, size) for size in (1, 2, 3)] for condition, group in groups.items()}
    data = {
        "bugs": [{"id": bug, "name": name, "caught": int(scores[bug].sum())} for bug, name in NAMES.items()],
        "suites": {
            condition: [{"tests": int(row["tests"]), "missed": [bug for bug in NAMES if not row[bug]]}
                        for _, row in group.iterrows()]
            for condition, group in groups.items()
        },
        "averages": averages,
    }
    rows = "".join(
        f'<tr><th scope="row">{LABELS[condition]}</th>'
        + "".join(f'<td><div class="bar" style="--v: {17 - n:.1f}"><i></i>{17 - n:.1f}</div></td>' for n in averages[condition])
        + "</tr>"
        for condition in LABELS
    )
    second = scores[scores["suite"].isin(ROUND_TWO)]
    parts = {
        "font": base64.b64encode((HERE / "alegreya.woff2").read_bytes()).decode(),
        "font_italic": base64.b64encode((HERE / "alegreya-italic.woff2").read_bytes()).decode(),
        "insects": (HERE / "insects.svg").read_text(encoding="utf-8").strip(),
        "one": f"{averages['unaided'][0]:.1f}",
        "two": f"{averages['unaided'][1]:.1f}",
        "plan": f"{averages['with-plan'][0]:.1f}",
        "checklist": f"{averages['with-checklist'][0]:.1f}",
        "found_with": f"{groups['with-checklist']['Findings'].mean():.0f}",
        "found_without": f"{second['Findings'].mean():.0f}",
        "rows": rows,
        "data": json.dumps(data, separators=(",", ":")),
    }
    page = (HERE / "template.html").read_text(encoding="utf-8")
    for name, value in parts.items():
        page = page.replace("{{" + name + "}}", value)
    return page


if __name__ == "__main__":
    PAGE.parent.mkdir(exist_ok=True)
    PAGE.write_text(build(), encoding="utf-8", newline="\n")
    print(f"Saved {PAGE}")
