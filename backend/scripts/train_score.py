"""Learns the score estimate from Orchestrator's own Excel files.

    uv run --with scikit-learn python -m scripts.train_score

It first reports how close it gets on customers it has not seen, then saves the model. Both the
files and the model come from customer data, so they stay in data/, which git ignores.
"""

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import openpyxl
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.model_selection import GroupKFold, cross_val_predict

from app.settings import BACKEND_DIR
from app.workbook.rows import AccountData, Row, category_names
from app.workbook.score import MODEL_PATH, band, features

FOLDERS = ("category_training", "pdf_analytics_check")
CODES = {name: code for code, name in category_names().items()}


def read(path: Path) -> tuple[AccountData, int] | None:
    book = openpyxl.load_workbook(path, read_only=True)
    score = list(book["Score"].iter_rows(values_only=True))[1][1]
    if not isinstance(score, int | float) or not score:
        return None
    rows: dict[str, list[Row]] = defaultdict(list)
    for r in book["Transactions"].iter_rows(min_row=2, values_only=True):
        assert isinstance(r[2], datetime)
        amount = round((float(r[5] or 0) - abs(float(r[6] or 0))) * 100)  # type: ignore[arg-type]
        held = None if r[7] is None else round(float(r[7]) * 100)  # type: ignore[arg-type]
        text, party = str(r[3] or ""), str(r[9] or "")
        row = Row(str(r[1]), r[2].date(), amount, held, text, CODES[str(r[4])], str(r[8]), party)
        rows[str(r[0])].append(row)
    number, busiest = max(rows.items(), key=lambda item: len(item[1]))
    return AccountData(number, "", {"accountType": ""}, busiest, {}), int(score)


def model() -> GradientBoostingRegressor:
    return GradientBoostingRegressor(
        n_estimators=250, max_depth=2, learning_rate=0.05, subsample=0.6, random_state=0
    )


def main() -> None:
    paths = [p for folder in FOLDERS for p in (BACKEND_DIR / "data" / folder).rglob("*.xlsx")]
    found = [item for path in sorted(paths) if (item := read(path))]
    x = np.array([features(account) for account, _ in found])
    y = np.array([score for _, score in found])
    groups = np.array([account.number for account, _ in found])
    guess: Any = cross_val_predict(model(), x, y, groups=groups, cv=GroupKFold(8))
    same = np.mean([band(round(a)) == band(b) for a, b in zip(guess, y, strict=True)])
    near = np.mean(
        [abs(band(round(a))[1] - band(b)[1]) <= 1 for a, b in zip(guess, y, strict=True)]
    )
    print(f"{len(y)} scores; average miss {abs(guess - y).mean():.1f} points,")
    print(f"same risk area {same:.0%}, at most one area away {near:.0%} (unseen customers)")

    fitted = model().fit(x, y)
    trees = [
        {
            "feature": tree.tree_.feature.tolist(),
            "threshold": tree.tree_.threshold.tolist(),
            "left": tree.tree_.children_left.tolist(),
            "right": tree.tree_.children_right.tolist(),
            "value": tree.tree_.value.ravel().tolist(),
        }
        for tree in fitted.estimators_.ravel()
    ]
    saved = {"start": float(y.mean()), "rate": 0.05, "trees": trees}
    MODEL_PATH.write_text(json.dumps(saved))


if __name__ == "__main__":
    main()
