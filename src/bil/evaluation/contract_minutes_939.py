"""Do two-way and 10-day contracts and G League marks improve v10's minutes? (#939)

Protocol: docs/research/contract-ledger-939-protocol.md. ``retrospective_exposed``.
"""

from __future__ import annotations

import argparse
import json
import pickle
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.evaluation import preseason_938 as pre

CELLS = ("two_way_back", "two_way_here", "ten_day", "assigned_back")
PRIOR = 200.0  # player-games at v10's own minutes
JUDGE, LATER = (2019, 2020, 2021, 2022), (2023, 2024, 2025)
SCORED = (2018, *JUDGE, *LATER)
MISSING, REGULAR = 3, 15.0  # an injury wave: this many out who had this many projected minutes
Minutes = Mapping[int, float]
Coefficients = dict[str, tuple[float, float]]


def cell(kind: str | None, marked: bool) -> str | None:
    if kind == "two_way":
        return "two_way_back" if marked else "two_way_here"
    if kind == "ten_day":
        return "ten_day"
    return "assigned_back" if marked else None


def fit(rows: Sequence[tuple[str, float, float]]) -> Coefficients:
    """Per cell ``a + b * projected``, with ``PRIOR`` player-games at ``a = 0, b = 1``.

    The prior's games have the cell's own mean square of projected minutes, so both numbers are
    held back alike."""
    out: Coefficients = {}
    for c in CELLS:
        mine = np.array([(p, m) for k, p, m in rows if k == c], np.float64).reshape(-1, 2)
        if not len(mine):
            continue
        x = np.column_stack([np.ones(len(mine)), mine[:, 0]])
        hold = PRIOR * np.diag([1.0, max(float(np.mean(mine[:, 0] ** 2)), 1.0)])
        a, b = np.linalg.solve(x.T @ x + hold, x.T @ mine[:, 1] + hold @ np.array([0.0, 1.0]))
        out[c] = (float(a), float(b))
    return out


def adjust(projected: Minutes, cells: Mapping[int, str], learned: Coefficients) -> dict[int, float]:
    """New minutes for the players in a cell. The others keep the rest of the team's total."""
    total = sum(projected.values())
    new = {}
    for p, c in cells.items():
        a, b = learned.get(c, (0.0, 1.0))
        new[p] = max(0.0, a + b * projected.get(p, 0.0))
    rest = sum(m for p, m in projected.items() if p not in new)
    if rest <= 0 or sum(new.values()) >= total:
        return dict(projected)
    scale = (total - sum(new.values())) / rest
    return {p: m * scale for p, m in projected.items() if p not in new} | new


def contracts(path: Path) -> dict[int, dict[int, list[tuple[date, date | None, str]]]]:
    """Team to player to his spells."""
    out: dict[int, dict[int, list[Any]]] = defaultdict(lambda: defaultdict(list))
    for r in pq.read_table(path).to_pylist():
        out[r["team_id"]][r["player_id"]].append((r["first"], r["last"], r["kind"]))
    return out


def score(args: argparse.Namespace) -> dict[str, Any]:
    seasons = pre.load(args.box)
    pre.order(seasons, args.dates, args.schedule)
    with args.kept.open("rb") as stream:
        reports = pickle.load(stream)["kept"]["reports"]  # noqa: S301 - the harness's own inputs
    with args.known.open("rb") as stream:
        base = pickle.load(stream)["projected"]["base"]  # noqa: S301 - #835's own output
    ledger = contracts(args.ledger / "spells.parquet")
    marked: dict[tuple[int, int], set[int]] = defaultdict(set)
    for r in pq.read_table(args.ledger / "marks.parquet").to_pylist():
        marked[int(r["game_id"]), r["team_id"]].add(r["player_id"])

    games: list[dict[str, Any]] = []
    for s in SCORED:
        for team, played in seasons[s].regular.items():
            before: tuple[int, Minutes] | None = None
            for name, share in played:
                game, key = int(name), (int(name), str(team))
                if key not in base:
                    continue
                day = date.fromisoformat(str(seasons[s].day[name])[:10])
                status = reports[game].team_statuses(str(team)) if game in reports else {}
                out = {p for p, said in (status or {}).items() if said == "out"}
                last_marked = marked[before[0], team] if before else set()
                kinds = {
                    p: kind for p, mine in ledger[team].items() for first, last, kind in mine
                    if first < day and (last is None or day <= last)
                }  # fmt: skip
                found = {
                    p: cell(kinds.get(p), p in last_marked) for p in {*kinds, *last_marked} - out
                }
                cells = {p: c for p, c in found.items() if c}
                wave = sum(before[1].get(p, 0.0) >= REGULAR for p in out) if before else 0
                games.append({
                    "season": s, "team": team, "month": day.month, "cells": cells, "wave": wave,
                    "base": base[key], "real": share,
                })  # fmt: skip
                before = game, base[key]

    learned: dict[int, Coefficients] = {}
    for s in (*JUDGE, *LATER):
        learned[s] = fit([
            (c, g["base"].get(p, 0.0), g["real"].get(p, 0.0))
            for g in games if g["season"] < s for p, c in g["cells"].items()
        ])  # fmt: skip
    use = [g for g in games if g["season"] in learned and g["cells"]]
    lost = {
        "v10": np.array([pre.misplaced(g["base"], g["real"]) for g in use]),
        "contract": np.array([
            pre.misplaced(adjust(g["base"], g["cells"], learned[g["season"]]), g["real"]) for g in use
        ]),
    }  # fmt: skip
    year = np.array([g["season"] for g in use])
    cluster = np.array([g["team"] * 10_000 + g["season"] for g in use])
    slices = {
        "all": np.ones(len(use), bool),
        "april": np.array([g["month"] == 4 for g in use]) & (year != 2020),
        "injury_wave": np.array([g["wave"] >= MISSING for g in use]),
        **{c: np.array([c in g["cells"].values() for g in use]) for c in CELLS},
    }
    report: dict[str, Any] = {"coefficients": {s: c for s, c in learned.items()}}
    for label, years in (("judge", JUDGE), ("later", LATER)):
        report[label] = {}
        for name, at in slices.items():
            some = at & np.isin(year, years)
            report[label][name] = {
                "team_games": int(some.sum()),
                **{a: float(v[some].mean()) for a, v in lost.items()},
                "contract_minus_v10": pre.gap(lost["contract"][some], lost["v10"][some], cluster[some]),
            }  # fmt: skip
        rows = [(c, g["base"].get(p, 0.0), g["real"].get(p, 0.0)) for g in use if g["season"] in years for p, c in g["cells"].items()]  # noqa: E501  # fmt: skip
        report[label]["players"] = {
            c: {"n": len(m := np.array([r[1:] for r in rows if r[0] == c])),
                "v10_minutes": float(m[:, 0].mean()), "real_minutes": float(m[:, 1].mean())}
            for c in CELLS
        }  # fmt: skip
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in ("box", "dates", "schedule", "kept", "known", "ledger", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    result = score(args)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
