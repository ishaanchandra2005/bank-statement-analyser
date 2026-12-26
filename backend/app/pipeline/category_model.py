"""Chooses categories the way Orchestrator does, learned from statements it has labelled.

Orchestrator does not publish how it picks a category. scripts/train_categories.py learns it
from its results and saves small neural networks, which run here with nothing but numpy.
The file is made from customer data, so it stays in data/ and is never committed.
"""

import re
import zlib
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from functools import lru_cache
from math import log2
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np

from app.pipeline.narration import additional_information, counterparty, party_name
from app.settings import BACKEND_DIR

MODEL_PATH = BACKEND_DIR / "data" / "category_model.npz"
SLOTS = 2**17
ROUND = (1000, 500, 100, 50, 10)


@dataclass(frozen=True)
class Row:
    description: str
    amount: float  # in rupees; negative for money going out


def features(rows: Sequence[Row], holder: str, aggregator: bool) -> Iterator[np.ndarray[Any, Any]]:
    """The numbered clues of each row. The rows are one whole account: repeats matter."""
    parties = [
        "^" + _masked(party_name(r.description, counterparty(r.description))) + "$" for r in rows
    ]
    texts = [_masked(row.description) for row in rows]
    keys = [
        (party if len(party) > 5 else text[:60], row.amount > 0)
        for row, party, text in zip(rows, parties, texts, strict=True)
    ]
    amounts = defaultdict(list)
    for key, row in zip(keys, rows, strict=True):
        amounts[key].append(abs(row.amount))
    names = [word[:6] for word in re.findall(r"[a-z]{3,}", holder.lower())]
    for row, party, text, key in zip(rows, parties, texts, keys, strict=True):
        facts = _facts(row, amounts[key], sum(name in text for name in names), aggregator)
        yield _numbered(text[:100], party, re.findall(r"[a-z]{3,}", row.description.lower()), facts)


def _masked(text: str) -> str:
    """Digits hidden and spaces dropped: banks break narrations anywhere."""
    return re.sub(r"\d", "0", re.sub(r"\s", "", text.lower()))


def _facts(row: Row, same_party: list[float], holder_words: int, aggregator: bool) -> list[str]:
    side, amount = "C" if row.amount > 0 else "D", abs(row.amount)
    mode = additional_information(row.description, "")[1:]
    usual, count = int(2 * log2(median(same_party) + 1)), len(same_party).bit_length()
    whole = next((step for step in ROUND if amount % step == 0), 0)
    fixed = len(same_party) > 2 and same_party.count(amount) == len(same_party)
    facts = [
        side,
        f"mode{mode}",
        f"size{int(2 * log2(amount + 1))}",
        f"usual{usual}",
        f"count{count}",
        f"usual{usual // 2}count{count}",
        f"whole{whole}",
        f"fixed{fixed}",
        f"holder{min(holder_words, 3)}",
        f"exact{round(amount) if amount < 1000 else 0}",
        f"aa{aggregator}",
    ]
    return [side + fact for fact in facts]


def _numbered(text: str, party: str, words: list[str], facts: list[str]) -> np.ndarray[Any, Any]:
    clues = [text[i : i + n] for n in (3, 4, 5) for i in range(len(text) - n + 1)]
    clues += ["p" + party[i : i + n] for n in (3, 5) for i in range(len(party) - n + 1)]
    clues += ["w" + word for word in words]
    clues += ["b" + a + b for a, b in zip(words, words[1:], strict=False)]
    clues += ["f" + fact for fact in facts] * 3
    return np.fromiter((zlib.crc32(clue.encode()) % SLOTS for clue in clues), np.int64)


class CategoryModel:
    def __init__(self, path: Path) -> None:
        with np.load(path) as saved:
            self.codes = [str(code) for code in saved["codes"]]
            self.trusted_rules = {str(code) for code in saved["trusted_rules"]}
            self.networks = [
                {
                    part: saved[f"{part}{i}"].astype(np.float32)
                    for part in ("embed", "scale", "shift", "w1", "b1", "w2", "b2")
                }
                for i in range(int(saved["networks"]))
            ]

    def categories(
        self, rows: Sequence[Row], holder: str, aggregator: bool
    ) -> list[tuple[str, float]]:
        """The code of each row and how sure the model is, from 0 to 1."""
        clues = list(features(rows, holder, aggregator))
        if not clues:
            return []
        chances = np.mean([_run(network, clues) for network in self.networks], axis=0)
        for i, row in enumerate(rows):
            if row.amount == 0:
                continue
            chances[i] *= [allowed(code, row.amount) for code in self.codes]
        best = chances.argmax(axis=1)
        return [(self.codes[b], float(chances[i, b])) for i, b in enumerate(best)]


def _run(network: dict[str, Any], clues: list[np.ndarray[Any, Any]]) -> Any:
    hidden = np.stack([network["embed"][numbers].mean(axis=0) for numbers in clues])
    hidden = hidden * network["scale"] + network["shift"]
    hidden = np.maximum(hidden @ network["w1"].T + network["b1"], 0)
    scores = hidden @ network["w2"].T + network["b2"]
    scores = np.exp(scores - scores.max(axis=1, keepdims=True))
    return scores / scores.sum(axis=1, keepdims=True)


def allowed(code: str, amount: float) -> bool:
    """Categories that by CRIF's definition only take money in, or only money out."""
    if code.startswith(("RE_", "II_")) or code in ("ZZ_98", "LO_05"):
        return amount > 0
    if code.startswith(("OO_", "IO_")) or code in ("ZZ_99", "LO_03", "FA_03"):
        return amount < 0
    return True


@lru_cache
def load_model() -> CategoryModel | None:
    return CategoryModel(MODEL_PATH) if MODEL_PATH.exists() else None
