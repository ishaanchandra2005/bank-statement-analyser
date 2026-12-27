"""Learns Orchestrator's choice of category from the results downloaded from it.

  uv run --with torch --with openpyxl python -m scripts.train_categories [--check]

--check keeps a fifth of the customers out of the training and measures on them; without it
all are used and data/category_model.npz is written. Customers in data/pdf_analytics_check,
and those on the "holdout" side of data/orchestrator_pdf/holdout.csv, are never trained on, so
comparing with those results stays a fair test.
"""

import argparse
import csv
import json
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
import openpyxl
import torch
from torch import nn

from app.pipeline.categorize import match_rule
from app.pipeline.category_model import MODEL_PATH, SLOTS, CategoryModel, Row, _run, features
from app.settings import BACKEND_DIR

DATA = BACKEND_DIR / "data"
WIDTH, HIDDEN, EPOCHS, NETWORKS = 64, 256, 3, 3
MAX_REPEATS = 10  # rows of one payee with one category, so big accounts don't take over
MIN_ROWS = 30  # of a category, to learn it

# customer, from an aggregator, clues, code, used to learn, code a rule gives
Sample = tuple[str, bool, Any, str, bool, str | None]


def account_id(text: str) -> str:
    return text.split("-")[0][-4:]


def _amount(credit: Any, debit: Any) -> float:
    return float(credit or 0) - abs(float(debit or 0))


def read_excel(path: Path) -> list[tuple[str, str, list[Row], list[str]]]:
    names = json.loads((BACKEND_DIR / "config" / "category_codes.json").read_text())
    codes = {category["name"]: code for code, category in names.items()}
    book = openpyxl.load_workbook(path, read_only=True)
    holders = {str(r[0]): str(r[1]) for r in book["Customer Profile"].iter_rows(values_only=True)}
    accounts = defaultdict(list)
    for row in list(book["Transactions"].iter_rows(values_only=True))[1:]:
        accounts[str(row[0])].append(row)
    result = []
    for number, rows in accounts.items():
        money = [Row(" ".join(str(r[3] or "").split()), _amount(r[5], r[6])) for r in rows]
        codes_used = [codes[str(r[4])] for r in rows]
        result.append((number, holders.get(number, ""), money, codes_used))
    return result


def read_json(path: Path) -> list[tuple[str, str, list[Row], list[str]]]:
    data = json.loads(path.read_text())
    profiles = data["analytics"]["consumer"]["customerProfile"]
    holders = {account_id(p["accountId"]): p["name"] for p in profiles}
    result = []
    for account in data["categorizedTransactions"]:
        rows = [
            Row(" ".join(t["description"].split()), t["amount"]) for t in account["transactions"]
        ]
        holder = holders.get(account_id(account["accountId"]), "")
        result.append(
            (account["accountId"], holder, rows, [t["category"] for t in account["transactions"]])
        )
    return result


def samples(path: Path) -> list[Sample]:
    aggregator = path.suffix == ".json"
    out = []
    for number, holder, rows, codes in read_json(path) if aggregator else read_excel(path):
        seen: Counter[tuple[str, str]] = Counter()
        clues = features(rows, holder, aggregator)
        # A customer is known by name: one person's accounts must not be split over the test
        customer = " ".join(sorted(re.findall(r"[a-z]{3,}", holder.lower()))) or number
        for row, clue, code in zip(rows, clues, codes, strict=True):
            key = (re.sub(r"[\W\d]", "", row.description.lower())[:40], code)
            seen[key] += 1
            out.append(
                (
                    customer,
                    aggregator,
                    clue,
                    code,
                    seen[key] <= MAX_REPEATS,
                    match_rule(row.description, round(row.amount * 100)),
                )
            )
    return out


def trusted_rules(rows: list[Sample], learned: list[str]) -> list[str]:
    """Rules for unlearned categories that Orchestrator agrees with nearly every time."""
    fired = defaultdict(list)
    for *_, code, _, rule in rows:
        if rule and rule not in learned:
            fired[rule].append(rule == code)
    return sorted(r for r, right in fired.items() if len(right) >= 3 and np.mean(right) >= 0.8)


def batch(clues: list[Any]) -> tuple[torch.Tensor, torch.Tensor]:
    starts = np.cumsum([0] + [len(clue) for clue in clues[:-1]])
    return torch.from_numpy(np.concatenate(clues)), torch.from_numpy(starts)


class Network(nn.Module):  # type: ignore[misc]
    def __init__(self, categories: int) -> None:
        super().__init__()
        self.embed = nn.EmbeddingBag(SLOTS, WIDTH, mode="mean", sparse=True)
        nn.init.normal_(self.embed.weight, 0, 0.05)
        self.norm = nn.BatchNorm1d(WIDTH)
        self.first, self.last = nn.Linear(WIDTH, HIDDEN), nn.Linear(HIDDEN, categories)
        self.drop1, self.drop2 = nn.Dropout(0.2), nn.Dropout(0.3)

    def forward(self, clues: torch.Tensor, starts: torch.Tensor) -> torch.Tensor:
        hidden = self.drop1(self.norm(self.embed(clues, starts)))
        out: torch.Tensor = self.last(self.drop2(torch.relu(self.first(hidden))))
        return out


def train(job: tuple[int, list[Any], np.ndarray[Any, Any], int]) -> dict[str, Any]:
    seed, clues, targets, categories = job
    torch.manual_seed(seed)
    torch.set_num_threads(2)
    order = np.random.default_rng(seed)
    network = Network(categories)
    sparse = torch.optim.SparseAdam(network.embed.parameters(), lr=4e-3)
    dense = [p for name, p in network.named_parameters() if not name.startswith("embed")]
    adam = torch.optim.Adam(dense, lr=2e-3)
    loss_of = nn.CrossEntropyLoss(label_smoothing=0.05)
    goal = torch.from_numpy(targets)
    steps = EPOCHS * (len(clues) // 256 + 1)
    fall = [torch.optim.lr_scheduler.LinearLR(o, 1, 0.05, steps) for o in (sparse, adam)]
    for _ in range(EPOCHS):
        shuffled = order.permutation(len(clues))
        for start in range(0, len(clues), 256):
            chosen = shuffled[start : start + 256]
            loss = loss_of(network(*batch([clues[i] for i in chosen])), goal[chosen])
            sparse.zero_grad()
            adam.zero_grad()
            loss.backward()
            for optimizer, schedule in zip((sparse, adam), fall, strict=True):
                optimizer.step()
                schedule.step()
    state = {name: tensor.detach().numpy() for name, tensor in network.state_dict().items()}
    scale = state["norm.weight"] / np.sqrt(state["norm.running_var"] + network.norm.eps)
    return {
        "embed": state["embed.weight"],
        "scale": scale,
        "shift": state["norm.bias"] - state["norm.running_mean"] * scale,
        "w1": state["first.weight"],
        "b1": state["first.bias"],
        "w2": state["last.weight"],
        "b2": state["last.bias"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    paths = sorted((DATA / "category_training").glob("*.xlsx"))
    paths += sorted((DATA / "orchestrator_check").glob("*/orchestrator.json"))
    tests = sorted((DATA / "pdf_analytics_check").glob("*/orchestrator.xlsx"))
    # Results linked to S3 files by request ID: the side kept for testing is never trained on.
    linked = DATA / "orchestrator_pdf"
    if (linked / "holdout.csv").exists():
        with (linked / "holdout.csv").open(newline="") as handle:
            for request, side in list(csv.reader(handle))[1:]:
                (tests if side == "holdout" else paths).append(
                    linked / "results" / f"{request}.xlsx"
                )
    with ProcessPoolExecutor(6) as pool:
        read = list(pool.map(samples, paths))
        testers = {s[0] for rows in pool.map(samples, tests) for s in rows}
        rows = [s for file in read for s in file if s[0] not in testers]
        customers = sorted({s[0] for s in rows})
        random.Random(0).shuffle(customers)
        kept_out = set(customers[: len(customers) // 5]) if check else set()
        learn = [s for s in rows if s[0] not in kept_out and s[4]]
        count = Counter(s[3] for s in learn)
        codes = sorted(code for code, n in count.items() if n >= MIN_ROWS)
        learn = [s for s in learn if s[3] in codes]
        print(f"{len(customers)} customers, learning from {len(learn)} rows, {len(codes)} codes")
        trusted = np.array(trusted_rules([s for s in rows if s[0] not in kept_out], codes))
        print("rules that stand for categories too rare to learn:", *trusted)
        targets = np.array([codes.index(s[3]) for s in learn])
        jobs = [(seed, [s[2] for s in learn], targets, len(codes)) for seed in range(NETWORKS)]
        networks = list(pool.map(train, jobs))
    saved = {
        f"{part}{i}": v.astype(np.float16) for i, n in enumerate(networks) for part, v in n.items()
    }
    path = MODEL_PATH.with_name("category_model_check.npz") if check else MODEL_PATH
    np.savez_compressed(
        path, codes=np.array(codes), networks=len(networks), trusted_rules=trusted, **saved
    )
    print(f"saved {path.name}, {path.stat().st_size / 1e6:.0f} MB")
    if check:
        measure(path, [s for s in rows if s[0] in kept_out])


def measure(path: Path, rows: list[Sample]) -> None:
    model = CategoryModel(path)
    for aggregator, name in ((False, "Pdf Analytics"), (True, "Consent")):
        some = [s for s in rows if s[1] == aggregator]
        some = random.Random(1).sample(some, min(len(some), 25000))
        chances = np.mean(
            [_run(network, [s[2] for s in some]) for network in model.networks], axis=0
        )
        right = np.array(
            [model.codes[b] == s[3] for b, s in zip(chances.argmax(axis=1), some, strict=True)]
        )
        print(f"{name}: {right.mean():.1%} of {len(some)} rows of customers it has never seen")
        for floor in (0.5, 0.7, 0.9):
            sure = chances.max(axis=1) >= floor
            print(
                f"   {sure.mean():.0%} of rows at least {floor:.0%} sure: {right[sure].mean():.1%}"
            )


if __name__ == "__main__":
    main()
