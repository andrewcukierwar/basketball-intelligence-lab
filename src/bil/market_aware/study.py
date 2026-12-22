"""Score market-implied ratings and build the disagreement monitor (#785).

Each forecast day refreshes at 6:00 a.m. Eastern. It learns from lines and results of games
finished before then, so no arm sees a price or result for the game it forecasts.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from statistics import NormalDist
from typing import Any

import numpy as np

from bil.market_aware import contract as c
from bil.market_aware import importer, monitor
from bil.market_aware.ratings import Filter, Settings, choose

WARMUP, DECIDING, LATER = (2020,), (2021, 2022), (2023, 2024, 2025)
PURE_MODEL = "v10"
MIN_SIGMA_GAMES = 200
DRAWS, SEED = 10_000, 535
MIN_COVERAGE = 0.95
PELICANS = "1610612740"
GAMES_SHA256 = "4b6640cbacff7dcb8a4d69452d701605fe1b7b89b832e44c63f920170249aa3f"  # reviewed export
CODE = ("contract.py", "importer.py", "ratings.py", "monitor.py", "study.py")


def load_games(path: Path) -> list[dict[str, Any]]:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != GAMES_SHA256:
        raise c.ContractError("game export digest mismatch")
    body = json.loads(raw)
    if body.get("lineage") != c.PURE:
        raise c.ContractError("not a Pure export")
    games = sorted(body["games"], key=lambda g: (g["game_date"], g["game_id"]))
    for g in games:
        g["ordinal"] = date.fromisoformat(g["game_date"]).toordinal()
    return games


def schedule(games: Sequence[Mapping[str, Any]]) -> dict[str, c.Game]:
    at = datetime.fromisoformat
    return {
        g["game_id"]: c.Game(
            g["game_id"], date.fromisoformat(g["game_date"]), at(g["tip_at"]), at(g["final_at"]),
            g["margin"],
        )
        for g in games
    }  # fmt: skip


def pure_rows(games: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "game_id": g["game_id"],
            "game_date": g["game_date"],
            "origin": g["origin"],
            "margin": g["forecasts"][PURE_MODEL][0],
            "probability": g["forecasts"][PURE_MODEL][1],
        }
        for g in games
        if PURE_MODEL in g["forecasts"]
    ]


def refresh(day: date) -> datetime:
    return datetime.combine(day, time(6), tzinfo=c.ET)


def replay(
    games: Sequence[Mapping[str, Any]],
    lines: Sequence[c.Line],
    settings: Mapping[str, Settings],
) -> dict[str, Any]:
    """Forecast each day from earlier days' eligible lines and results.

    Each refresh checks the lines of games played since the last one; ``run`` confirms that the
    union equals one check over everything.
    """
    table = schedule(games)
    teams = sorted({g["home"] for g in games} | {g["away"] for g in games})
    filters = {k: Filter(teams, s) for k, s in settings.items()}
    by_game: dict[str, list[c.Line]] = {}
    for line in lines:
        by_game.setdefault(line.game_id, []).append(line)
    days = sorted({g["game_date"] for g in games})
    by_day: dict[str, list[Mapping[str, Any]]] = {d: [] for d in days}
    for g in games:
        by_day[g["game_date"]].append(g)
    errors: dict[str, list[float]] = {k: [] for k in filters}
    out: dict[str, dict[str, Any]] = {}
    used: dict[str, c.Line] = {}
    chain, snapshots = "", []
    learned: list[Mapping[str, Any]] = []
    last = (date.fromisoformat(days[-1]) + timedelta(days=1)).isoformat()
    for d in [*days, last]:
        day = date.fromisoformat(d)
        new = [x for g in learned for x in by_game.get(g["game_id"], [])]
        eligible = c.eligible_lines(
            new, table, target_day=day, refresh_at=refresh(day), tier="retrospective"
        )
        chain = sha256((chain + eligible.digest).encode()).hexdigest()
        used.update(eligible.lines)
        for g in learned:
            if table[g["game_id"]].final_at >= refresh(day):  # type: ignore[operator]
                raise c.ContractError(f"{g['game_id']} was not final by the next refresh")
            for name, state in filters.items():
                quote = eligible.lines.get(g["game_id"])
                seen = g["margin"] if name == "results" else -quote.home_spread if quote else None
                state.advance(g["ordinal"], g["season"])
                state.update(g, seen)
                errors[name].append(g["margin"] - out[g["game_id"]][name][0])
        learned = by_day.get(d, [])
        if not learned:
            break
        for name, state in filters.items():
            state.advance(day.toordinal(), learned[0]["season"])
        for g in learned:
            row: dict[str, Any] = {"lines_chain": chain}
            for name, state in filters.items():
                mean, sd = state.predict(g)
                past = errors[name]
                sigma = math.sqrt(float(np.mean(np.square(past)))) if len(past) >= MIN_SIGMA_GAMES else 14.0  # noqa: E501  # fmt: skip
                row[name] = (mean, NormalDist().cdf(mean / sigma), sd)
            out[g["game_id"]] = row
        if d in {max(x["game_date"] for x in games if x["season"] == learned[0]["season"])}:
            snapshots.append({"season": learned[0]["season"], "before": d, **{
                name: {"ratings": s.ratings(), "effects": s.effects()} for name, s in filters.items()
            }})  # fmt: skip
    return {"forecasts": out, "lines": used, "chain": chain, "season_end": snapshots}


def metrics(
    margin: np.ndarray, p: np.ndarray, y: np.ndarray, digits: int | None = 4
) -> dict[str, float]:
    q = np.clip(p, 1e-6, 1 - 1e-6)
    won = y > 0
    return {
        "rmse": _round(float(np.sqrt(np.mean((margin - y) ** 2))), digits),
        "mae": _round(float(np.mean(np.abs(margin - y))), digits),
        "log_loss": _round(
            float(-np.mean(np.where(won, np.log(q), np.log(1 - q)))), digits and digits + 1
        ),
    }


def _round(value: float, digits: int | None) -> float:
    return value if digits is None else round(value, digits)


def paired(
    a: np.ndarray, b: np.ndarray, y: np.ndarray, weeks: np.ndarray, digits: int | None = 4
) -> dict[str, Any]:
    """RMSE of ``a`` minus ``b`` on the same games, resampling whole weeks."""
    names, codes = np.unique(weeks, return_inverse=True)
    k = len(names)
    sums = [np.bincount(codes, w, k) for w in ((a - y) ** 2, (b - y) ** 2, np.ones(len(y)))]
    pick = np.random.default_rng(SEED).multinomial(k, np.full(k, 1 / k), size=DRAWS)
    sa, sb, n = (pick @ s for s in sums)
    draws = np.sqrt(sa / n) - np.sqrt(sb / n)
    point = math.sqrt(sums[0].sum() / len(y)) - math.sqrt(sums[1].sum() / len(y))
    return {"delta_rmse": _round(point, digits), "ci95": [_round(float(v), digits) for v in np.quantile(draws, (0.025, 0.975))]}  # noqa: E501  # fmt: skip


def score(games: Sequence[Mapping[str, Any]], fc: Mapping[str, Any]) -> dict[str, Any]:
    """Every arm on the same games. Seasons without Pure forecasts are not scored."""
    out: dict[str, Any] = {}
    groups = {"deciding": DECIDING, "later": LATER} | {str(s): (s,) for s in (*DECIDING, *LATER)}
    arms = {a for g in games for a in g["forecasts"]}
    for name, seasons in groups.items():
        rows = [g for g in games if g["season"] in seasons]
        if not rows:
            continue
        y = np.array([g["margin"] for g in rows])
        weeks = np.array([(g["ordinal"] - 1) // 7 for g in rows])
        values = {a: np.array([g["forecasts"][a] for g in rows]) for a in sorted(arms)}
        for a in ("market", "results"):
            values[a] = np.array([fc[g["game_id"]][a][:2] for g in rows])
        out[name] = {
            "games": len(rows),
            "arms": {a: metrics(v[:, 0], v[:, 1], y) for a, v in values.items()},
            "paired": {
                f"{a} - {b}": paired(values[a][:, 0], values[b][:, 0], y, weeks)
                for a, b in (
                    ("market", "results"),
                    *((a, "v10") for a in sorted(values) if a != "v10"),
                )
            },
        }
    return out


def monitor_rows(
    games: Sequence[Mapping[str, Any]], matured: Sequence[Mapping[str, Any]], fc: Mapping[str, Any]
) -> list[dict[str, Any]]:
    by_id = {g["game_id"]: g for g in games}
    out = []
    for r in matured:
        g = by_id[r["game_id"]]
        pure, implied = g["forecasts"][PURE_MODEL][0], fc[r["game_id"]]["market"][0]
        standing = pure - implied
        out.append(
            {
                **{k: r[k] for k in ("game_id", "game_date", "pure_error", "market_error")},
                **{k: g[k] for k in ("season", "home", "away")},
                "gap": r["pure_minus_market"],
                "standing": standing,
                "news": r["pure_minus_market"] - standing,
                "lineup_news": g["news"],
            }
        )
    return out


def run(
    games: Sequence[Mapping[str, Any]],
    lines: Sequence[c.Line],
    pure: c.PureSnapshot,
    dropped: Mapping[str, int],
    root: Path,
) -> dict[str, Any]:
    if {g["game_id"]: g for g in pure_rows(games)} != {k: dict(v) for k, v in pure.rows.items()}:
        raise c.ContractError("the export and the sealed Pure snapshot disagree")
    table = schedule(games)
    warm = [g for g in games if g["season"] in WARMUP]
    end = date.fromisoformat(max(g["game_date"] for g in games)) + timedelta(days=1)
    whole = c.eligible_lines(
        lines, table, target_day=end, refresh_at=refresh(end), tier="retrospective"
    )
    coverage = {}
    for s in sorted({g["season"] for g in games}):
        ids = [g["game_id"] for g in games if g["season"] == s]
        coverage[str(s)] = [sum(i in whole.lines for i in ids), len(ids)]
        if coverage[str(s)][0] < MIN_COVERAGE * len(ids):
            raise c.ContractError(f"{s}: too few usable lines {coverage[str(s)]}")
    market_margin = {k: -v.home_spread for k, v in whole.lines.items()}
    pairs = [(market_margin[g["game_id"]], g["margin"]) for g in warm if g["game_id"] in market_margin]  # noqa: E501  # fmt: skip
    if np.corrcoef(np.array(pairs).T)[0, 1] <= 0.2:
        raise c.ContractError("closing spreads look mis-signed")
    settings, density = {}, {}
    settings["market"], density["market"] = choose(warm, market_margin, "market")
    settings["results"], density["results"] = choose(
        warm, {g["game_id"]: g["margin"] for g in warm}, "results"
    )
    result = replay(games, lines, settings)
    if dict(result["lines"]) != dict(whole.lines):
        raise c.ContractError("daily and whole-history eligibility differ")
    fc = result["forecasts"]
    rows = monitor_rows(games, c.matured_rows(pure, whole, table), fc)
    code = sha256(b"".join((Path(__file__).parent / n).read_bytes() for n in CODE)).hexdigest()
    forecasts = [
        {"game_id": g["game_id"], "game_date": g["game_date"], **{
            k: v for k, v in fc[g["game_id"]].items()
        }}
        for g in games
        if g["season"] not in WARMUP  # its settings saw the whole warm-up season
    ]  # fmt: skip
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    _, digest = c.write_output(
        root, "forecasts.json", forecasts, eligible=whole, pure=pure, games=table, code_sha256=code
    )
    _write_monitor(root / "monitor.csv", rows)
    # How far the next line lands from the implied margin, against the filter's own stated error.
    late = [g for g in games if g["season"] not in WARMUP and g["game_id"] in market_margin]
    miss = np.array([market_margin[g["game_id"]] - fc[g["game_id"]]["market"][0] for g in late])
    stated = np.array([math.hypot(fc[g["game_id"]]["market"][2], settings["market"].noise) for g in late])  # noqa: E501  # fmt: skip
    team = monitor.team_seasons(rows)
    periods = {"deciding": DECIDING, "later": LATER}
    record = {
        "issue": 785,
        "contract": c.VERSION,
        "lineage": c.MARKET,
        "tier": "retrospective",
        "prospective_claim": False,
        "pure_sha256": pure.sha256,
        "games_sha256": GAMES_SHA256,
        "lines_sha256": whole.digest,
        "lines_chain": result["chain"],
        "forecasts_sha256": digest,
        "code_sha256": code,
        "coverage": coverage,
        "dropped_by_importer": dict(dropped),
        "rejected_by_contract": dict(whole.rejected),
        "settings": {k: vars(v) for k, v in settings.items()},
        "warmup_log_density": {k: round(v, 2) for k, v in density.items()},
        "next_line": {
            "rmse": round(float(np.sqrt(np.mean(miss**2))), 3),
            "inside_80": round(float(np.mean(np.abs(miss) < 1.2816 * stated)), 4),
            "inside_95": round(float(np.mean(np.abs(miss) < 1.96 * stated)), 4),
        },
        "scores": score(games, fc),
        "persistence": {p: monitor.persistence([r for r in rows if r["season"] in s]) for p, s in periods.items()},  # noqa: E501
        "misses": {p: monitor.misses([r for r in rows if r["season"] in s]) for p, s in periods.items()},  # noqa: E501
        "news_vs_lineup": {
            p: monitor._corr(
                [r["lineup_news"] for r in rows if r["season"] in s],
                [r["news"] for r in rows if r["season"] in s],
            )
            for p, s in periods.items()
        },
        "team_seasons": team,
        "pelicans": [r for r in team if r["team"] == PELICANS],
        "season_end": result["season_end"],
    }  # fmt: skip
    c._write_once(root / "results.json", json.dumps(record, indent=1, sort_keys=True).encode())
    return record


def _write_monitor(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """One row per team, date and window, as known after that game. Private: never published."""
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", newline="", encoding="utf-8") as stream:
        writer: csv.DictWriter[str] | None = None
        for (season, team), games in sorted(monitor.team_games(rows).items()):
            for i, g in enumerate(games, 1):
                for name, span in monitor.spans(games[:i]).items():
                    line = {"season": season, "team": team, "after": g["game_date"], "window": name, **span}  # noqa: E501  # fmt: skip
                    if writer is None:
                        writer = csv.DictWriter(stream, list(line))
                        writer.writeheader()
                    writer.writerow(line)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pin", help="copy the approved closing-spread file into this store")
    p.add_argument("--source", type=Path, required=True)
    p.add_argument("--data", type=Path, required=True)
    s = sub.add_parser("seal", help="seal v10's forecasts; reads no line")
    r = sub.add_parser("run", help="score the study once")
    for q in (s, r):
        q.add_argument("--games", type=Path, required=True)
        q.add_argument("--pure", type=Path, required=True)
    r.add_argument("--pure-sha256", required=True)
    r.add_argument("--data", type=Path, required=True)
    r.add_argument("--output", type=Path, required=True)
    a = parser.parse_args(argv)
    if a.command == "pin":
        print(importer.pin(a.source, a.data))
        return 0
    games = load_games(a.games)
    if a.command == "seal":
        print(c.seal_pure(a.pure, pure_rows(games), model=PURE_MODEL))
        return 0
    pure = c.load_pure(a.pure, a.pure_sha256)
    lines, dropped = importer.load_lines(a.data, {g["event_id"]: g["game_id"] for g in games})
    record = run(games, lines, pure, dropped, a.output)
    print(json.dumps({k: record[k] for k in ("coverage", "rejected_by_contract", "settings", "next_line")}))  # noqa: E501  # fmt: skip
    for name in ("deciding", "later"):
        print(name, json.dumps(record["scores"][name]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
