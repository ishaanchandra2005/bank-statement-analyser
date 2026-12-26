"""Linking files to Orchestrator results, with made-up accounts."""

from scripts import link_orchestrator as lo


def _result(accounts: list[lo.Period], hashes: list[str] | None = None) -> lo.OrchestratorResult:
    return lo.OrchestratorResult("r", "set", "r.xlsx", accounts, hashes or [])


def test_a_result_is_linked_only_when_that_is_certain() -> None:
    first: lo.Period = ("aaa", "2026-01-01", "2026-03-31", 40)
    second: lo.Period = ("bbb", "2026-01-01", "2026-03-31", 12)
    periods = {first: ["f1"], second: ["f2", "f3"]}
    assert lo.link(_result([first]), {}, periods) == ("account+period", ["f1"])
    assert lo.link(_result([first], ["h1"]), {"h1": "f9"}, periods) == ("sha256", ["f9"])
    # two different files fit, one account is masked, or a period differs: no link
    assert lo.link(_result([first, second]), {}, periods) == ("", [])
    assert lo.link(_result([first, ("masked", "2026-01-01", "2026-03-31", 5)]), {}, periods) == (
        "",
        [],
    )
    assert lo.link(_result([("aaa", "2026-01-01", "2026-03-30", 40)]), {}, periods) == ("", [])
    assert lo.link(_result([first], ["h1", "h2"]), {"h1": "f9"}, {}) == ("", [])


def test_periods_come_from_original_files_that_were_read() -> None:
    corpus = {
        "f1": {"status": "VERIFIED", "account_periods": "aaa:2026-01-01:2026-03-31:40;bbb:x:y:2"},
        "f2": {
            "status": "VERIFIED",
            "account_periods": "aaa:2026-01-01:2026-03-31:40",
            "duplicate_of": "f1",
        },
        "f3": {"status": "SCANNED", "account_periods": ""},
    }
    assert lo.file_periods(corpus) == {
        ("aaa", "2026-01-01", "2026-03-31", 40): ["f1"],
        ("bbb", "x", "y", 2): ["f1"],
    }


def test_files_without_a_result_start_with_one_of_each_bank_and_layout() -> None:
    def row(file_id: str, bank: str, status: str = "VERIFIED") -> lo.Json:
        return {"file_id": file_id, "bank": bank, "layout_id": "l", "status": status}

    corpus = {
        "a1": row("a1", "A", "NEEDS_FIX"),
        "a2": row("a2", "A"),
        "a3": row("a3", "A"),
        "b1": row("b1", "B"),
        "c1": row("c1", "C", "SCANNED"),
        "d1": row("d1", "A"),
    }
    order = [item["file_id"] for item in lo.no_result_order(corpus, linked={"d1"})]
    assert order == ["a2", "b1", "a3", "a1"]
