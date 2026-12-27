"""An estimate of CRIF's transaction score (300 to 900).

CRIF does not publish its formula. The estimate is learned from scores in its own files by
scripts/train_score.py: small decision trees over the monthly figures of the Cash Flow sheet.
"""

import json
from functools import lru_cache
from math import copysign, log1p
from pathlib import Path
from statistics import mean

from app.settings import BACKEND_DIR
from app.workbook.cash_flow import cash_flow
from app.workbook.rows import AccountData, Json

MODEL_PATH = BACKEND_DIR / "data" / "score_model.json"
# Two things CRIF does by fixed rule, as seen in 750 of its results without an exception:
# no score for a statement of 61 days or fewer, and these edges between the risk areas.
MIN_DAYS = 62
BANDS = [(645, "Very High", 1), (661, "High", 2), (684, "Medium", 3), (705, "Low", 4)]
NO_SCORE: Json = {"score": 0, "area": "No Score", "tranche": 0, "estimated": True}


def _scaled(value: float) -> float:
    return copysign(log1p(abs(value)), value)


def features(account: AccountData) -> list[float]:
    """The average and the latest month of each measure, then the size of the statement."""
    result: list[float] = []
    for _, values, _ in cash_flow(account):
        result += [_scaled(mean(values)), _scaled(values[-1])]
    return [*result, float(len(account.rows)), float(len(account.balances))]


@lru_cache
def _load(path: Path, _changed: float) -> Json:
    model: Json = json.loads(path.read_text())
    return model


def _predict(model: Json, values: list[float]) -> float:
    result = float(model["start"])
    for tree in model["trees"]:
        node = 0
        while tree["left"][node] >= 0:
            below = values[tree["feature"][node]] <= tree["threshold"][node]
            node = tree["left"][node] if below else tree["right"][node]
        result += model["rate"] * tree["value"][node]
    return result


def band(score: int) -> tuple[str, int]:
    return next(((area, rank) for top, area, rank in BANDS if score <= top), ("Very Low", 5))


def estimate_score(accounts: list[AccountData]) -> Json:
    """The score of the busiest account; none for a short statement or without a model."""
    account = max(accounts, key=lambda item: len(item.rows))
    if len(account.balances) < MIN_DAYS or not MODEL_PATH.exists():
        return NO_SCORE
    model = _load(MODEL_PATH, MODEL_PATH.stat().st_mtime)
    score = min(900, max(300, round(_predict(model, features(account)))))
    area, tranche = band(score)
    return {"score": score, "area": area, "tranche": tranche, "estimated": True}
