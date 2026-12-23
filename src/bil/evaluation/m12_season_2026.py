"""Freeze the M12 candidates, then score them once on 2026-27 to date (#864).

Protocol: docs/research/m12-season-2026-protocol.md. ``freeze`` writes the manifest. ``score`` and
``players`` refuse to run unless the manifest and protocol are committed, and the code and inputs
still match them. No betting line is read here; see ``m12_season_2026_market``.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data import season_extension as extension
from bil.data.pilot_sources import sha256_file
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_player_scorecard as player
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.m12_panels import paired_bootstrap
from bil.evaluation.m12_totals import mean_difference, point_scores
from bil.evaluation.sub13_baseline import Forecast
from bil.evaluation.sub13_consensus_eval import _load_m11_adapters, _paired_week_boot
from bil.evaluation.sub13_development import metrics, subset, write
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN, _load_silver_season
from bil.models.rapm.multiseason import SEASON_PINS, SeasonPin, assemble, load_season

YEAR = live.YEAR
PROTOCOL = "docs/research/m12-season-2026-protocol.md"
MANIFEST = "docs/research/m12-season-2026-freeze.json"
SEAL = "docs/research/m12-season-2026-sealed.json"
CANDIDATES = ("joint_context", "joint", "v10")  # in order of preference before this season
OTHERS = ("pure", "v10_two_families", "plain")
CONTRASTS = (
    ("joint_context", "v10"), ("joint", "v10"), ("joint_context", "joint"), ("joint", "pure"),
    *((k, "plain") for k in (*CANDIDATES, "pure")),
)  # fmt: skip
HISTORY = tuple(range(2018, YEAR))
FORECASTS = ("v10.json", "joint.json", "pure.json")
MIN_MINUTES = 500.0


# --- freeze -------------------------------------------------------------------


def freeze(a: argparse.Namespace) -> dict[str, Any]:
    from bil.evaluation import m12_strength, m12_totals, m12_totals_v2
    from bil.models import bil_joint, sub13_v10

    return {
        "issue": 864,
        "source_tree": weekly.source_tree(),
        "protocol_sha256": sha256_file(weekly.ROOT / PROTOCOL),
        "inputs": live.input_hashes(a),
        "season": {
            "start_year": YEAR,
            "through": json.loads((a.season / "extension.json").read_text())["through"],
            "games_with_a_home_team": live.regular_games(a.season / "data"),
        },
        "candidates": list(CANDIDATES),
        "references": list(OTHERS),
        "totals": ["full", "scorers"],
        "settings": {
            "v10_family_weights": pure.FAMILY_WEIGHTS,
            "v10_families_in_2026_27": ["xrapm", "sdv"],
            "v10_player_solver": vars(m12_strength.Settings()),
            "v10_current_impact_weight_in_side_features": sub13_v10.V10_CI_OD_WEIGHT,
            "joint": {k: repr(v) for k, v in vars(bil_joint.SETTINGS).items()},
            "joint_context": {"pressure": 2.5, "uncertainty": -6, "workload": -0.05, "logit": 0.12},
            "totals_ridge_penalties": m12_totals.PENALTIES,
            "totals_half_life_days": m12_totals.HALF_LIFE_DAYS,
            "totals_versions_available": m12_totals_v2.ARMS,
        },
        "metrics": {
            "primary": "margin RMSE, paired by game, 10,000 week-clustered draws, seed 535",
            "secondary": ["margin MAE", "win log loss", "win Brier", "calibration slope",
                          "margin bias", "win bias", "total RMSE and MAE",
                          "possession RMSE with actual lineups"],
        },
    }  # fmt: skip


def check_freeze(a: argparse.Namespace) -> dict[str, Any]:
    """The committed manifest, once the code, protocol and every input still match it."""
    manifest: dict[str, Any] = json.loads(weekly.committed(MANIFEST))
    if (weekly.ROOT / PROTOCOL).read_bytes() != weekly.committed(PROTOCOL):
        raise ValueError("commit the protocol before scoring")
    same = {
        "source_tree": weekly.source_tree(),
        "protocol_sha256": sha256_file(weekly.ROOT / PROTOCOL),
        "inputs": live.input_hashes(a),
    }
    changed = [k for k, v in same.items() if manifest[k] != v]
    if changed:
        raise ValueError(f"changed since the freeze: {changed}")
    return manifest


def seal(output: Path, manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Hashes of every file the frozen build made, from its stages' receipts. Shows no forecast."""
    files: dict[str, str] = {}
    checks = {}
    for stage in live.STAGES:
        receipt = json.loads((output / f"{stage}-receipt.json").read_text())
        parts = receipt["stage"], set(receipt["read"]), set(receipt["files"])
        if parts != (stage, set(live.READS[stage]), set(live.WRITES[stage])):
            raise ValueError(f"the {stage} receipt is incomplete or belongs to another stage")
        for key in ("source_tree", "inputs"):
            if receipt[key] != manifest[key]:
                raise ValueError(f"{stage} was built from a different {key}")
        if any(files.get(f) != h for f, h in receipt["read"].items()):
            raise ValueError(f"{stage} read a file from another build")
        files |= receipt["files"]
        checks[stage] = receipt["checks"]
    check_files(output, files)
    return {"manifest_sha256": manifest_hash(), "files": files, "checks": checks}


def check_files(output: Path, files: Mapping[str, str]) -> None:
    changed = [f for f, h in files.items() if sha256_file(output / f) != h]
    if changed:
        raise ValueError(f"changed since the build: {changed}")


def manifest_hash() -> str:
    return sha256(weekly.committed(MANIFEST)).hexdigest()


def check_seal(output: Path) -> dict[str, Any]:
    """The committed seal, once the manifest and every built file still match it."""
    sealed: dict[str, Any] = json.loads(weekly.committed(SEAL))
    if sealed["manifest_sha256"] != manifest_hash():
        raise ValueError("the seal belongs to another freeze")
    if set(sealed["files"]) != {f for names in live.WRITES.values() for f in names}:
        raise ValueError("the seal does not cover every built file")
    check_files(output, sealed["files"])
    return sealed


# --- games --------------------------------------------------------------------


def through(games: Sequence[Any], season: int, last: date) -> list[Any]:
    """A season's games up to the same calendar day as ``last``."""
    end = date(season, last.month, last.day)
    return [g for g in games if g.season == season and g.day <= end]


def losses(games: Sequence[Any], made: Mapping[int, Forecast]) -> Any:
    p = np.array([made[g.game_id].probability for g in games])
    won = np.array([g.margin > 0 for g in games])
    return -np.log(np.where(won, p, 1 - p))


def card(games: Sequence[Any], made: Mapping[str, Mapping[int, Forecast]]) -> dict[str, Any]:
    won = np.array([g.margin > 0 for g in games], dtype=np.float64)
    weeks = np.array([g.week_monday_ord for g in games], dtype=np.int64)
    arms = {}
    for name, f in made.items():
        p = np.array([f[g.game_id].probability for g in games])
        arms[name] = {**metrics(games, subset(games, f)),
                      "calibration_slope": fr.calibration_slope(won, p)}  # fmt: skip
    return {
        "games": len(games),
        "arms": arms,
        "paired": {
            f"{x}_minus_{y}": {
                **_paired_week_boot(games, made[x], made[y]),
                "log_loss": mean_difference(losses(games, made[x]) - losses(games, made[y]), weeks),
            }
            for x, y in CONTRASTS
        },
    }


def choose(now: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the preferred candidate unless this season shows it is worse than a later one.

    Worse means the whole 95% interval of its RMSE or log loss difference is above zero.
    """

    def worse(name: str, other: str) -> bool:
        pair = now["paired"][f"{name}_minus_{other}"]
        return bool(pair["ci95"][0] > 0 or pair["log_loss"]["ci95"][0] > 0)

    beaten = {
        name: [o for o in CANDIDATES[i + 1 :] if worse(name, o)]
        for i, name in enumerate(CANDIDATES)
    }
    return {"beaten_by": beaten, "selected": next(k for k in CANDIDATES if not beaten[k])}


def overfitting(now: Mapping[str, Any], early: Mapping[str, Any]) -> dict[str, Any]:
    """Each candidate's RMSE gain over ``plain``, now and in earlier seasons to the same day."""
    out = {}
    for name in CANDIDATES:
        pair = f"{name}_minus_plain"
        past = {s: -c["paired"][pair]["delta_rmse"] for s, c in early.items()}
        gain = -now["paired"][pair]["delta_rmse"]
        out[name] = {
            "gain": gain,
            "earlier_gains": past,
            "below_every_earlier_season": gain < min(past.values()),
            "clearly_worse_than_plain": now["paired"][pair]["ci95"][0] > 0,
        }
    return out


def subgroups(shared: fr.Shared, games: Sequence[Any]) -> dict[str, list[Any]]:
    return {
        **{f"{m:%Y-%m}": [g for g in games if (g.day.year, g.day.month) == (m.year, m.month)]
           for m in sorted({g.day.replace(day=1) for g in games})},
        "first_10_games": [g for g in games if shared.gnum_map[g.game_id] <= 10],
        "after_10_games": [g for g in games if shared.gnum_map[g.game_id] > 10],
        "back_to_back": [g for g in games if g.b2b_home or g.b2b_away],
    }  # fmt: skip


def totals_cohort(shared: fr.Shared, made: Mapping[str, Mapping[str, float]]) -> list[Any]:
    """Games both totals heads forecast: all but the first 400 or so of 2018-19, their warm-up."""
    games = [g for g in shared.pool if g.season >= HISTORY[0]]
    kept = [g for g in games if g.game_id_str in made["full"]]
    ids = {g.game_id_str for g in kept}
    if any(set(v) != ids or not np.isfinite(list(v.values())).all() for v in made.values()):
        raise ValueError("the totals heads forecast different games")
    if any(g.season > HISTORY[0] for g in games if g.game_id_str not in ids):
        raise ValueError("a totals forecast is missing after the first season")
    return kept


def total_scores(shared: fr.Shared, made: Mapping[str, Mapping[str, float]], data: Path, last: date) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """#791's totals head against #843's, by season and pooled."""
    games = totals_cohort(shared, made)
    with duckdb.connect() as db:
        files = [str(data / p) for p in _team_logs()]
        rows = db.execute(
            "SELECT game_id, sum(pts) FROM read_parquet(?, union_by_name = true) GROUP BY 1",
            [files],
        ).fetchall()
    points = {str(g): float(p) for g, p in rows}

    def block(some: Sequence[Any]) -> dict[str, Any]:
        y = np.array([points[g.game_id_str] for g in some])
        p = {k: np.array([v[g.game_id_str] for g in some]) for k, v in made.items()}
        weeks = np.array([g.week_monday_ord for g in some], dtype=np.int64)
        return {
            "games": len(some),
            "scores": {k: point_scores(y, v) for k, v in p.items()},
            "scorers_minus_full": dict(paired_bootstrap(y, p["scorers"], p["full"], weeks)),
        }

    out: dict[str, Any] = {str(s): block([g for g in games if g.season == s]) for s in (*HISTORY, YEAR)}  # noqa: E501  # fmt: skip
    out["same_dates"] = {str(s): block(through(games, s, last)) for s in HISTORY if s != 2020}
    out["all_seasons"] = block(games)
    gain, pooled = out[str(YEAR)]["scorers_minus_full"], out["all_seasons"]["scorers_minus_full"]
    out["selected"] = "scorers" if gain["delta_rmse"] < 0 and pooled["ci95"][1] < 0 else "full"
    return out


def _team_logs() -> list[str]:
    from bil.evaluation.sub13_shotquality import TEAM_LOG_PATHS

    return [TEAM_LOG_PATHS[y] for y in (*HISTORY, YEAR)]


def load_forecasts(folder: Path) -> tuple[dict[str, dict[int, Forecast]], dict[str, Any]]:
    made: dict[str, dict[int, Forecast]] = {}
    for name in FORECASTS:
        stored = json.loads((folder / name).read_text())
        made |= {k: {int(i): Forecast(*v) for i, v in f.items()} for k, f in stored.items()}
    return made, json.loads((folder / "totals.json").read_text())


def score(a: argparse.Namespace, manifest: Mapping[str, Any], sealed: Mapping[str, Any]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    shared: fr.Shared = live.load(a.output / "shared.pkl")
    made, totals = load_forecasts(a.output)
    names = (*CANDIDATES, *OTHERS)
    made = {k: made[k] for k in names}
    now = [g for g in shared.pool if g.season == YEAR]
    if len(now) != manifest["season"]["games_with_a_home_team"]:
        raise ValueError("the games differ from the freeze")
    last = max(g.day for g in now)
    cards = {str(YEAR): card(now, made)}
    # 2020-21 began on December 22, so it has no games on these dates.
    early = {str(s): card(through(shared.pool, s, last), made) for s in HISTORY if s != 2020}
    past = {
        **{str(s): card([g for g in shared.pool if g.season == s], made) for s in HISTORY},
        "all": card([g for g in shared.pool if g.season in HISTORY], made),
    }
    return {
        "issue": 864,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "source_tree": manifest["source_tree"],
        **sealed,
        "through": last.isoformat(),
        "season": cards[str(YEAR)],
        "decision": choose(cards[str(YEAR)]),
        "overfitting": overfitting(cards[str(YEAR)], early),
        "subgroups": {k: card(v, made) for k, v in subgroups(shared, now).items() if len(v) >= 50},
        "same_dates": early,
        "history": past,
        "totals": total_scores(shared, totals, a.data, last),
    }


# --- players ------------------------------------------------------------------


class BySeason:
    """One adapter through 2025-26 and another from 2026-27 on."""

    def __init__(self, name: str, before: Any, after: Any) -> None:
        self.model_id, self.config_hash = name, "0" * 64
        self.parts = before, after
        for part in self.parts:
            part.model_id, part.config_hash = name, self.config_hash

    def snapshot(self, season: int, day: date) -> Any:
        return self.parts[season >= YEAR].snapshot(season, day)


def joint_players(path: Path) -> pure.WeeklyPlayers:
    with duckdb.connect() as db:
        table = db.execute(
            "SELECT before_games_on, player_id, offense, defense FROM read_parquet(?) "
            "ORDER BY 1, 2", [str(path)],
        ).fetchnumpy()  # fmt: skip
    days, first = np.unique(table["before_games_on"], return_index=True)
    rows, cold = [], []
    for day, a, b in zip(days, first, [*first[1:], len(table["player_id"])], strict=True):
        ids, o, d = (table[k][a:b] for k in ("player_id", "offense", "defense"))
        rows.append((date.fromisoformat(str(day)[:10]), dict(zip(ids.tolist(), o.tolist(), strict=True)), dict(zip(ids.tolist(), d.tolist(), strict=True))))  # noqa: E501  # fmt: skip
        cold.append((float(np.percentile(o, 15)), float(np.percentile(d, 15))))
    return pure.WeeklyPlayers("joint", rows, cold)


def load_rows(processed: Path, seasons: Sequence[int], temp: Path) -> Any:
    """``m11_inputs.load_rows`` with the new season read the way it reads 2025-26."""
    source = extension.season_source(processed.parent)
    new = SeasonPin(source.label, source.row_manifest_sha256, source.pilot_build, source.pilot_manifest_sha256, source.row_set)  # noqa: E501  # fmt: skip
    silver = {2025: SILVER_2025_PIN, YEAR: new}
    return assemble([
        _load_silver_season(processed, y, silver[y], temp) if y in silver
        else load_season(processed, y, [s for s in seasons if s not in silver], temp, SEASON_PINS)
        for y in seasons
    ])  # fmt: skip


def december(panel: player.Panel, adapter: Any, last: date) -> dict[str, dict[str, float]]:
    """Each season's ratings on this date against the previous season's final ones."""
    out = {}
    for season in player.SCORED:
        end = adapter.snapshot(season - 1, panel.last_day[season - 1])
        now = adapter.snapshot(season, date(season, last.month, last.day))
        before, after = (dict(zip(s.player_id.tolist(), s.total_impact.tolist(), strict=True)) for s in (end, now))  # noqa: E501  # fmt: skip
        both = [p for p in before.keys() & after.keys() if panel.season_minutes.get((season - 1, p), 0) >= MIN_MINUTES]  # noqa: E501  # fmt: skip
        x, y = (np.array([v[p] for p in both]) for v in (before, after))
        out[str(season)] = {
            "players": len(both),
            "correlation": float(np.corrcoef(x, y)[0, 1]),
            "sd_of_change": float(np.std(y - x)),
        }
    return out


def players(a: argparse.Namespace, manifest: Mapping[str, Any], sealed: Mapping[str, Any]) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    seasons = (*player.SEASONS, YEAR)
    vars(player).update(SEASONS=seasons, SCORED=seasons[1:], load_rows=load_rows)
    panel = player.build_panel(a.data)
    suite = pure.load_suite(a.output / "suite.pkl")
    outside = _load_m11_adapters(a.data, a.fixture, seasons[:-1])

    parts = pure.player_adapters(suite, outside)
    family = pure.MeanRatings("xrapm_family", [(3.0, parts["xrapm"]), (1.0, parts["xspm"])])
    two = pure.MeanRatings("v10", [(0.50, family), (0.25, parts["sdv"])])
    adapters = {
        "v10": BySeason("v10", parts["v10_blend"], two),
        "xrapm": parts["xrapm"],
        "sdv": parts["sdv"],
        "joint": joint_players(a.output / "ratings.parquet"),
    }
    contrasts = [("joint", "v10"), ("joint", "xrapm"), *((k, "context_only") for k in adapters)]
    last = panel.last_day[YEAR]
    return {
        "issue": 864,
        "source_tree": manifest["source_tree"],
        "manifest_sha256": sealed["manifest_sha256"],
        "through": last.isoformat(),
        **player.score(panel, adapters, contrasts),
        "same_date_against_last_season": {k: december(panel, v, last) for k, v in adapters.items()},
    }


def commit_later(relative: str, record: Mapping[str, Any]) -> None:
    text = json.dumps(record, indent=1, sort_keys=True)
    (weekly.ROOT / relative).write_text(text + "\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("freeze", "seal", "score", "players"))
    parser.add_argument("--season", type=Path, required=True)
    for name in live.SEALED:
        parser.add_argument(f"--sealed-{name.replace('_', '-')}", type=Path, required=True)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="the forecast folder")
    a = parser.parse_args(argv)
    a.data = a.season / "data"
    if a.command == "freeze":
        commit_later(MANIFEST, freeze(a))
        return 0
    manifest = check_freeze(a)
    if a.command == "seal":
        commit_later(SEAL, seal(a.output, manifest))
        return 0
    path = a.output / ("results.json" if a.command == "score" else "players.json")
    if path.exists():
        raise FileExistsError(path)
    sealed = check_seal(a.output)
    pins = manifest["inputs"]
    live.enter(a.season, pins["extension"], pins["ratings_684"])
    write(path, {"score": score, "players": players}[a.command](a, manifest, sealed))
    print(path.name, sha256_file(path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
