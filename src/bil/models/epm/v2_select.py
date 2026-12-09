"""Stage-2 selection, promotion gate and K0 guardrail for EPM v2 (#438, protocol §5–§6).

Forecasts and outcomes are read only from the hashed stage-2 archive. The K0 surrogates are
built from a separate load of each season's regular-season common-universe rows, and each
surrogate's digest is recorded before any opening rating is joined to it.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.models.epm.v2_inputs import DEV_SEASONS, PRIORS
from bil.models.epm.v2_run import DECAYS, V1, Arm
from bil.models.rapm.baseline import bootstrap_delta
from bil.models.rapm.final_history_inner_score import _scored_points
from bil.models.rapm.final_history_inputs import HistorySource, _forecast
from bil.models.rapm.final_history_selection import PENALTIES, TIE_TOLERANCE
from bil.models.rapm.multiseason import _reindex, assemble, build_matrix, week_clusters
from bil.models.rapm.targets import fit_joint
from bil.models.spm_build import checked_file, read_json

SEED = 438
RESAMPLES = 2000
PLAYOFF_HARM = 0.25
K0_HARM = 0.01
K0_PENALTIES = (2000.0, 4000.0)
K0_MIN_POSSESSIONS = 250
FloatArray = NDArray[np.float64]


def tie_order(name: str) -> tuple[int, int, int]:
    """Protocol §5 stage-2 ties: prior raw before skills, §4.2 decay order, §4.3 pair order."""
    arm = Arm.parse(name)
    pairs = [(float(o), float(d)) for o, d in PENALTIES]
    return (
        PRIORS.index(arm.prior),
        DECAYS.index(arm.window),
        pairs.index((arm.offense_ridge, arm.defense_ridge)),
    )


def choose(pooled: Mapping[str, float], finalists: Sequence[str]) -> str:
    best = min(pooled[n] for n in finalists)
    tied = [n for n in finalists if pooled[n] - best <= TIE_TOLERANCE]
    return min(tied, key=tie_order)


def _clusters(game: NDArray[Any], day: NDArray[np.int64]) -> dict[str, NDArray[np.int64]]:
    _, game_index = np.unique(game, return_inverse=True)
    return {"game": _reindex(game_index.astype(np.int64)), "week": week_clusters(day)}


def paired(
    y: FloatArray, model: FloatArray, reference: FloatArray, game: NDArray[Any], day: NDArray[Any]
) -> dict[str, Any]:
    delta = (model - y) ** 2 - (reference - y) ** 2
    out: dict[str, Any] = {"possessions": int(y.size), "delta": float(delta.mean())}
    for name, cluster in _clusters(game, day).items():
        low, high = bootstrap_delta(cluster, delta, resamples=RESAMPLES, seed=SEED)
        out[f"ci95_{name}"] = [low, high]
    return out


def load_stage2(
    run: Path, index_sha256: str, *, stage: str = "stage2"
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Concatenate every hashed daily origin per season: keys, day ordinals, forecasts, y."""
    index = read_json(checked_file(run / "index.json", index_sha256))
    if index["stage"] != stage:
        raise ValueError(f"not a {stage} run")
    names: list[str] = index["arms"]
    seasons: dict[str, dict[str, Any]] = {}
    for season, entries in index["seasons"].items():
        parts: dict[str, list[Any]] = {
            k: [] for k in ("game", "seq", "day", "role", "prediction", "y")
        }
        extras = ("treated_slots", "stage2_prediction") if stage == "stage3" else ()
        for k in extras:
            parts[k] = []
        seen: set[tuple[str, int]] = set()
        for entry in entries:
            files = entry["files"]
            label = entry["label"]
            if f"{label}-forecast.npz" not in files:
                if entry["scored"]:
                    raise ValueError(f"{season} {label} scored rows have no frozen forecast")
                continue
            forecast = checked_file(
                run / season / f"{label}-forecast.npz", files[f"{label}-forecast.npz"]
            )
            outcome = checked_file(
                run / season / f"{label}-outcome.npz", files[f"{label}-outcome.npz"]
            )
            with np.load(forecast) as f, np.load(outcome) as o:
                if [str(a) for a in f["arms"]] != names:
                    raise ValueError("arm order differs inside the run")
                prediction, y = f["prediction"], o["y"]
                game, seq = f["game_id"].astype(str), f["possession_seq"]
                day = (
                    f["game_date"].astype("datetime64[D]").astype(np.int64)
                    + date(1970, 1, 1).toordinal()
                )
                role = f["role"].astype(str)
                extra = {k: f[k] for k in extras}
            if (
                prediction.shape != (y.size, len(names))
                or not np.isfinite(prediction).all()
                or not np.isfinite(y).all()
                or np.any(day != date.fromisoformat(entry["cutoff"]).toordinal())
            ):
                raise ValueError(f"{season} {label} forecasts and outcomes do not align")
            keys = set(zip(game.tolist(), seq.tolist(), strict=True))
            if len(keys) != y.size or keys & seen:
                raise ValueError(f"{season} {label} repeats a scored key")
            seen |= keys
            for k, v in zip(
                ("game", "seq", "day", "role", "prediction", "y"),
                (game, seq, day, role, prediction, y),
                strict=True,
            ):
                parts[k].append(v)
            for k in extras:
                parts[k].append(extra[k])
        seasons[season] = {k: np.concatenate(v) for k, v in parts.items()}
    return index, seasons


def _mse(
    block: Mapping[str, Any], mask: NDArray[np.bool_], names: Sequence[str]
) -> dict[str, float]:
    err = (block["prediction"][mask] - block["y"][mask, None]) ** 2
    return {n: float(e) for n, e in zip(names, err.mean(axis=0), strict=True)}


def _pool(seasons: Mapping[str, Mapping[str, Any]], role: str) -> dict[str, Any]:
    picks = [{k: v[s["role"] == role] for k, v in s.items()} for s in seasons.values()]
    return {k: np.concatenate([p[k] for p in picks]) for k in picks[0]}


# --- K0 surrogate (§6) ----------------------------------------------------------------------


def build_surrogate(data: Path, season: int, temp: Path) -> dict[str, Any]:
    """#215 recipe on the season's regular-season common-universe rows (a separate load)."""
    source = HistorySource(data, temp)
    opening = date(season, 10, 1)
    view = _forecast(source._project(season, matched=True), opening, None, "regular")
    path = data / "processed" / view.pin.label / view.pin.row_set / "model_row.parquet"
    points, digest = _scored_points(path, view, opening, None)
    rows = assemble([replace(view, data={**view.data, "model_points": np.zeros(points.size)})])
    if int(np.max(rows.day)) >= date(2023, 7, 1).toordinal():
        raise ValueError("a surrogate row is on or after the 2023-07-01 boundary")
    design = build_matrix(rows.offense, rows.defense)
    k0, _ = fit_joint(
        design,
        np.arange(points.size, dtype=np.int64),
        points,
        np.ones(points.size),
        rows.context,
        *K0_PENALTIES,
    )
    if not k0.info["converged"]:
        raise RuntimeError(f"K0 {season} did not converge")
    exposure = np.asarray(design.on_court.sum(axis=0)).reshape((2, -1)).T
    eligible = (exposure >= K0_MIN_POSSESSIONS).all(axis=1)
    players = np.asarray(design.player_ids, dtype=np.int64)[eligible]
    if players.size == 0:
        raise ValueError("no common K0 cohort")
    target = k0.effects.reshape((2, -1)).T[eligible]
    return {
        "players": players,
        "target": target,
        "model_row_sha256": digest,
        "regular_possessions": int(points.size),
        "solver": {k: v for k, v in k0.info.items() if isinstance(v, (int, float, bool, str))},
    }


def opening_ratings(path: Path, sha256: str, arm: str, cohort: NDArray[np.int64]) -> FloatArray:
    with np.load(checked_file(path, sha256)) as data:
        names = [str(a) for a in data["arms"]]
        i = names.index(arm)
        ids = data[f"{i}_player_id"]
        value = data[f"{i}_prior"] + data[f"{i}_deviation"]
        cold = data[f"{i}_cold"]
    if (
        ids.ndim != 1
        or not np.all(np.diff(ids) > 0)
        or value.shape != (ids.size, 2)
        or not np.isfinite(value).all()
        or cold.shape != (2,)
        or not np.isfinite(cold).all()
    ):
        raise ValueError(f"{arm} opening ratings are invalid")
    out = np.broadcast_to(cold, (cohort.size, 2)).copy()
    at = np.searchsorted(ids, cohort)
    inside = at < ids.size
    inside[inside] = ids[at[inside]] == cohort[inside]
    out[inside] = value[at[inside]]
    return out


def k0_guardrail(
    errors: Mapping[str, Mapping[str, FloatArray]],
    players: Mapping[str, NDArray[np.int64]],
    candidate: str,
    reference: str,
) -> dict[str, Any]:
    """Pooled centered total K0 RMSE difference with a player-cluster 95% interval."""

    def total(err: FloatArray) -> FloatArray:
        centered = err - err.mean(axis=0)  # each role's equal-player cohort mean, per season
        return centered.sum(axis=1)

    a = np.concatenate([total(errors[s][candidate]) ** 2 for s in errors])
    b = np.concatenate([total(errors[s][reference]) ** 2 for s in errors])
    ids = np.concatenate([players[s] for s in errors])
    _, cluster = np.unique(ids, return_inverse=True)
    n = int(np.max(cluster)) + 1
    draws = np.random.default_rng(SEED).integers(0, n, size=(RESAMPLES, n))
    count = np.bincount(cluster)[draws].sum(axis=1)
    a_draw = np.bincount(cluster, weights=a)[draws].sum(axis=1) / count
    b_draw = np.bincount(cluster, weights=b)[draws].sum(axis=1) / count
    low, high = np.percentile(np.sqrt(a_draw) - np.sqrt(b_draw), [2.5, 97.5])
    return {
        "player_seasons": int(ids.size),
        "unique_players": n,
        "rmse_delta": float(np.sqrt(a.mean()) - np.sqrt(b.mean())),
        "ci95_player": [float(low), float(high)],
    }


# --- stage 2 --------------------------------------------------------------------------------


def score_stage2(
    data: Path, run: Path, index_sha256: str, finalists: Sequence[str], temp: Path
) -> dict[str, Any]:
    index, seasons = load_stage2(run, index_sha256)
    names: list[str] = index["arms"]
    if V1.name not in names or set(finalists) - set(names) or not finalists:
        raise ValueError("stage 2 must run the v1 replay and every finalist")
    regular = _pool(seasons, "regular")
    playoffs = _pool(seasons, "playoffs")
    pooled = _mse(regular, np.ones(regular["y"].size, dtype=bool), names)
    candidate = choose(pooled, finalists)
    col = {n: i for i, n in enumerate(names)}
    c, v = col[candidate], col[V1.name]
    result: dict[str, Any] = {
        "stage": "stage2",
        "index_sha256": index_sha256,
        "code_commit": index["verification"]["protocol"]["head_commit"],
        "finalists": list(finalists),
        "possessions": {
            s: {r: int((b["role"] == r).sum()) for r in ("regular", "playoffs")}
            for s, b in seasons.items()
        },
        "pooled_regular_mse": pooled,
        "pooled_playoff_mse": _mse(playoffs, np.ones(playoffs["y"].size, dtype=bool), names),
        "season_regular_mse": {
            s: _mse(b, b["role"] == "regular", names) for s, b in seasons.items()
        },
        "candidate": candidate,
    }
    if candidate == V1.name:
        result["gate"] = {"passed": False, "reason": "the selected finalist is the v1 replay"}
        result["decision"] = "retain_v1"
        return result

    reg = paired(
        regular["y"],
        regular["prediction"][:, c],
        regular["prediction"][:, v],
        regular["game"],
        regular["day"],
    )
    per_season = {}
    for s, b in seasons.items():
        m = b["role"] == "regular"
        delta = (b["prediction"][m, c] - b["y"][m]) ** 2 - (b["prediction"][m, v] - b["y"][m]) ** 2
        per_season[s] = float(delta.mean())
    play = paired(
        playoffs["y"],
        playoffs["prediction"][:, c],
        playoffs["prediction"][:, v],
        playoffs["game"],
        playoffs["day"],
    )

    # K0: surrogate digests are recorded before any opening rating is joined.
    surrogates, errors, players, digests = {}, {}, {}, {}
    for season in DEV_SEASONS:
        s = str(season)
        sur = build_surrogate(data, season, temp)
        path = temp / f"k0-{season}.npz"
        np.savez_compressed(path, player_id=sur["players"], target=sur["target"])
        digests[s] = sha256_file(path)
        surrogates[s] = {k: sur[k] for k in ("model_row_sha256", "regular_possessions", "solver")}
        surrogates[s]["surrogate_sha256"] = digests[s]
        surrogates[s]["cohort"] = int(sur["players"].size)
        with np.load(checked_file(path, digests[s])) as frozen:
            cohort, target = frozen["player_id"], frozen["target"]
        entry = next(e for e in index["seasons"][s] if e["cutoff"] == f"{season}-10-01")
        ratings = run / s / "opening-ratings.npz"
        sha = entry["files"]["opening-ratings.npz"]
        errors[s] = {
            arm: opening_ratings(ratings, sha, arm, cohort) - target for arm in (candidate, V1.name)
        }
        players[s] = cohort
    k0 = k0_guardrail(errors, players, candidate, V1.name)

    checks = {
        "a_regular_upper_bounds_below_zero": reg["ci95_game"][1] < 0 and reg["ci95_week"][1] < 0,
        "b_negative_each_season": all(d < 0 for d in per_season.values()),
        "c_playoff_week_lower_bound_at_most_0.25": play["ci95_week"][0] <= PLAYOFF_HARM,
        "d_k0_player_lower_bound_at_most_0.01": k0["ci95_player"][0] <= K0_HARM,
    }
    result.update(
        {
            "regular_vs_v1": reg,
            "regular_vs_v1_by_season": per_season,
            "playoffs_vs_v1": play,
            "k0_surrogates": surrogates,
            "k0_vs_v1": k0,
            "gate": {"checks": checks, "passed": all(checks.values())},
            "decision": "promote" if all(checks.values()) else "retain_v1",
        }
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("index_sha256")
    parser.add_argument("output", type=Path)
    parser.add_argument("stage1_result", type=Path, help="committed epm-v2-stage1 result JSON")
    parser.add_argument("stage1_sha256")
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    with TemporaryDirectory(prefix="bil-epm-v2-select-") as temp:
        stage1 = read_json(checked_file(args.stage1_result, args.stage1_sha256))
        if not stage1["raw_parity"]["passed"] or not stage1["finalists"]:
            raise ValueError("stage 1 released no finalists")
        finalists = sorted(stage1["finalists"].values())
        record = score_stage2(args.data, args.run, args.index_sha256, finalists, Path(temp))
    write_json(args.output, record)
    print(json.dumps({"candidate": record["candidate"], "decision": record["decision"]}))


if __name__ == "__main__":
    main()
