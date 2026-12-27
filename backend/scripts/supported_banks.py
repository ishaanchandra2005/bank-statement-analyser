"""Writes config/supported_banks.json: for each bank, how many different statements of a
corpus run were read and how many of those were proven by their own balances.

    python -m scripts.supported_banks --run final5

Only counts are written: no file, customer or account is named.
"""

import argparse
import json
from collections import Counter

from app.settings import BACKEND_DIR, Settings
from scripts.run_corpus import read_results


def count(results: dict[str, dict[str, str]]) -> list[dict[str, str | int]]:
    tested: Counter[str] = Counter()
    verified: Counter[str] = Counter()
    for row in results.values():
        bank = row.get("bank") or ""
        # A file of several banks, or of a bank that was not recognised, counts for none.
        if row.get("duplicate_of") or not bank or ";" in bank or bank == "UNKNOWN BANK":
            continue
        tested[bank] += 1
        verified[bank] += row.get("status") == "VERIFIED"
    return [
        {"name": bank, "tested": tested[bank], "verified": verified[bank]}
        for bank in sorted(tested)
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, help="name of the corpus run")
    run = parser.parse_args().run
    banks = count(read_results(Settings().data_dir / "corpus" / f"{run}.csv"))
    path = BACKEND_DIR / "config" / "supported_banks.json"
    path.write_text(json.dumps({"banks": banks}, indent=1) + "\n")
    print(f"{len(banks)} banks written to {path.name}")


if __name__ == "__main__":
    main()
