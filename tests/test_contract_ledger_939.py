"""Contract spells, G League marks and the minutes test (#939)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]
import pytest

from bil.data import contract_ledger_939 as ledger
from bil.evaluation import contract_minutes_939 as study

TODAY = date(2026, 3, 1)


def row(day: str, what: str, text: str = "", team: int = 1, player: int = 7) -> dict[str, Any]:
    return {
        "TRANSACTION_DATE": f"{day}T00:00:00", "Transaction_Type": what, "TEAM_ID": float(team),
        "PLAYER_ID": float(player), "TRANSACTION_DESCRIPTION": text,
    }  # fmt: skip


def made(*rows: dict[str, Any]) -> list[tuple[int, str, str, str | None, str]]:
    found, _ = ledger.spells(reversed(rows), TODAY)  # the list has the newest first
    return [
        (s.team_id, s.kind, str(s.first), str(s.last) if s.last else None, s.ended) for s in found
    ]


def test_a_two_way_player_is_converted_and_traded() -> None:
    assert made(
        row("2025-10-01", "Signing", "A signed guard B to a Two-Way Contract."),
        row("2026-01-10", "ContractConverted", "A converted the contract of guard B to an NBA Contract."),
        row("2026-01-20", "Signing", "A re-signed guard B to a Veteran Extension."),
        row("2026-02-05", "Trade", "C received guard B from A.", team=2),
    ) == [
        (1, "two_way", "2025-10-01", "2026-01-10", "converted"),
        (1, "standard", "2026-01-10", "2026-02-05", "traded"),
        (2, "standard", "2026-02-05", None, "open"),
    ]  # fmt: skip


def test_contracts_that_run_out_end_by_themselves() -> None:
    ten = "A signed guard B to a 10-Day Contract."
    assert made(
        row("2025-01-06", "Signing", "A signed guard B to a Two-Way Contract."),
        row("2026-01-05", "Signing", ten),
        row("2026-01-14", "Signing", ten),
        row("2026-02-20", "Signing", ten),
    ) == [
        (1, "two_way", "2025-01-06", "2025-06-30", "season"),
        (1, "ten_day", "2026-01-05", "2026-01-14", "new contract"),
        (1, "ten_day", "2026-01-14", "2026-01-23", "ten days"),
        (1, "ten_day", "2026-02-20", None, "open"),
    ]


def test_waivers() -> None:
    signed = row("2025-07-10", "Signing", "A signed guard B to a Contract.")
    same_day = (
        row("2025-12-01", "Waive"),
        row("2025-12-01", "Signing", "a Two-Way Contract", team=2),
    )
    assert [m[1:] for m in made(signed, *same_day)] == [
        ("standard", "2025-07-10", "2025-12-01", "waived"),
        ("two_way", "2025-12-01", None, "open"),
    ]
    # A team that adds and waives him on one day waives him last.
    traded = row("2025-12-01", "Trade", team=2), row("2025-12-01", "Waive", team=2)
    assert (
        made(signed, *traded)
        == made(signed, *reversed(traded))
        == [
            (1, "standard", "2025-07-10", "2025-12-01", "traded"),
            (2, "standard", "2025-12-01", "2025-12-01", "waived"),
        ]
    )
    # Another team can only waive him if he had left the first one.
    assert made(signed, row("2025-10-12", "Waive", team=2)) == [
        (1, "standard", "2025-07-10", "2025-10-12", "unknown")
    ]
    _, odd = ledger.spells([row("2025-10-12", "Waive")], TODAY)
    assert sum(odd.values()) == 1


@pytest.mark.parametrize(("day", "kind"), [("2025-12-03", "two_way"), ("2025-12-20", "standard")])
def test_a_claim_takes_over_the_waived_contract(day: str, kind: str) -> None:
    signed = row("2025-07-10", "Signing", "A signed guard B to a Two-Way Contract.")
    waived = row("2025-12-01", "Waive")
    assert made(signed, waived, row(day, "AwardOnWaivers", team=2))[1] == (
        2,
        kind,
        day,
        None,
        "open",
    )


def test_a_contract_counts_from_the_next_day() -> None:
    found, _ = ledger.spells([row("2026-01-05", "Signing", "to a Two-Way Contract.")], TODAY)
    seen = [
        {"season_end": 2026, "game_date": date(2026, 1, d), "team_id": 1, "player_id": 7, "mark": "two_way"}
        for d in (5, 6)
    ]  # fmt: skip
    assert ledger.agreement(found, seen) == {"2026": {"no contract": 1, "two_way": 1}}


def test_the_newest_report_of_the_day_decides(tmp_path: Path) -> None:
    noon = datetime(2026, 1, 5, 17, tzinfo=UTC)

    def said(hours: float, reason: str | None, player: int) -> dict[str, Any]:
        return {
            "season_end": 2026, "game_id": "0022500500", "game_date": date(2026, 1, 5), "team_id": 1,
            "player_id": player, "reason": reason, "status": "out",
            "published_at": noon + timedelta(hours=hours),
        }  # fmt: skip

    path = tmp_path / "reports.parquet"
    pq.write_table(pa.Table.from_pylist([
        said(0, "G League - Two-Way", 7), said(5, "G League - On Assignment", 7),
        said(0, "G League - Two-Way", 8), said(5, "Injury/Illness - Knee; Sore", 8),
        said(0, "G League - Two-Way", 9), said(24, "Injury/Illness - Knee; Sore", 9),
    ]), path)  # fmt: skip
    found = ledger.marks(path).to_pylist()
    assert [(r["player_id"], r["mark"]) for r in found] == [(7, "assignment"), (9, "two_way")]


def test_cells() -> None:
    assert [study.cell(k, m) for k in ("two_way", "ten_day", "standard", None) for m in (True, False)] == [
        "two_way_back", "two_way_here", "ten_day", "ten_day", "assigned_back", None, "assigned_back", None,
    ]  # fmt: skip


def test_the_prior_holds_small_cells_at_v10() -> None:
    few = study.fit([("ten_day", 10.0, 20.0)])["ten_day"]
    assert few == pytest.approx((0.0, 1.0), abs=0.06)
    rows = [("ten_day", float(x), 2.0 + 0.5 * x) for x in range(20)] * 5000
    assert study.fit(rows)["ten_day"] == pytest.approx((2.0, 0.5), abs=0.06)


def test_a_team_keeps_its_minutes() -> None:
    base = {1: 100.0, 2: 100.0, 3: 40.0}
    new = study.adjust(base, {3: "ten_day", 4: "ten_day"}, {"ten_day": (5.0, 0.5)})
    assert new[3] == 25.0 and new[4] == 5.0 and new[1] == new[2]
    assert sum(new.values()) == pytest.approx(240.0)
    assert study.adjust(base, {3: "two_way_back"}, {}) == pytest.approx(base)
