"""Independently score the complete frozen #243 outer forecast population."""

from __future__ import annotations

import io
from collections.abc import Mapping
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import FEATURES, Appearance
from bil.features.box_build import load_appearances
from bil.features.skill_decay import nll
from bil.features.skill_history import target_of
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol
from bil.models.skill_age_era_fit import PANEL_PIN, PROTOCOL, _panel
from bil.models.skill_age_era_outer import (
    ARMS,
    CODES,
    INNER_PIN,
    OUTER,
    PROTOCOL_PIN,
    box_source,
    game_keys,
)
from bil.models.spm_build import checked_file, read_json

PAIRS = ((1, 0), (2, 0), (3, 0), (4, 0), (4, 3))
FIELDS = {"game", "player", "prediction", "panel", "age", "prior", "rookie"}


def _frozen(
    output: Path,
    records: list[dict[str, Any]],
    keys: dict[date, list[tuple[str, int]]],
) -> dict[str, Any]:
    if [rec["date"] for rec in records] != [day.isoformat() for day in sorted(keys)]:
        raise ValueError("forecast receipt dates differ from the pinned calendar")
    rows = []
    for entry in records:
        day = date.fromisoformat(entry["date"])
        content = (output / f"{day.isoformat()}.npz").read_bytes()
        if sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError("outer forecast digest changed")
        with np.load(io.BytesIO(content), allow_pickle=False) as npz:
            if set(npz.files) != FIELDS or len(npz.files) != len(FIELDS):
                raise ValueError("unexpected outer forecast fields")
            data = {name: npz[name] for name in FIELDS}
        pred = data["prediction"]
        n = entry["rows"]
        if (
            list(zip(data["game"].tolist(), data["player"].tolist(), strict=True)) != keys[day]
            or n != len(keys[day])
            or pred.shape != (n, len(CODES), len(ARMS))
            or any(data[name].shape != (n,) for name in FIELDS - {"prediction"})
            or data["panel"].dtype.kind != "b"
            or data["rookie"].dtype.kind != "b"
            or np.isinf(pred).any()
            or (pred < 0).any()
            or (np.isfinite(pred) != np.isfinite(pred[:, :, :1])).any()
            or not np.array_equal(
                pred[~data["panel"]],
                np.broadcast_to(pred[~data["panel"], :, :1], pred[~data["panel"]].shape),
                equal_nan=True,
            )
        ):
            raise ValueError("invalid predictions, fallback or ordered forecast keys")
        rows.append({**data, "date": np.full(n, np.datetime64(day, "D"))})
    return {name: np.concatenate([r[name] for r in rows]) for name in (*sorted(FIELDS), "date")}


def _paired(loss: Any, weight: Any, cluster: Any) -> dict[str, Any] | None:
    """Resample cluster sums with the same draw for all features and arms."""
    groups, idx = np.unique(cluster, return_inverse=True)
    n = groups.size
    w = np.zeros((n, len(CODES)))
    sums = np.zeros((n, len(CODES), len(PAIRS)))
    np.add.at(w, idx, weight)
    np.add.at(sums, idx, np.stack([loss[:, :, a] - loss[:, :, b] for a, b in PAIRS], axis=2))
    rng = np.random.default_rng(243)
    # Share each draw across statistics as well as across models.
    draws = rng.multinomial(n, np.full(n, 1 / n), size=2000).astype(float)
    den = draws @ w
    raw = (draws @ sums.reshape(n, -1)).reshape(2000, len(CODES), len(PAIRS))
    if np.any(den <= 0):
        return None
    diff = raw / den[:, :, None]
    bands = np.quantile(diff, [0.025, 0.975], axis=0)
    pooled = np.quantile(diff.mean(axis=1), [0.025, 0.975], axis=0)
    return {
        f"{ARMS[a]} vs {ARMS[b]}": {
            "pooled": pooled[:, i].tolist(),
            "features": dict(zip(CODES, bands[:, :, i].T.tolist(), strict=True)),
        }
        for i, (a, b) in enumerate(PAIRS)
    }


def _summary(
    loss: Any,
    squared: Any,
    weight: Any,
    selection: Any,
    data: Mapping[str, Any],
    *,
    infer: bool = False,
) -> dict[str, Any]:
    w = weight[selection].sum(axis=0)
    totals = loss[selection].sum(axis=0)
    mre = squared[selection].sum(axis=0)
    stats = {}
    for j, feature in enumerate(CODES):
        stats[feature] = {
            "rows": int((weight[selection, j] > 0).sum()),
            "exposure": float(w[j]),
            "exposure_ratio_vs_baseline": dict.fromkeys(ARMS, 1.0 if w[j] else None),
            "nll": dict(zip(ARMS, (totals[j] / w[j]).tolist(), strict=True)) if w[j] else None,
            "mse": dict(zip(ARMS, (mre[j] / w[j]).tolist(), strict=True)) if w[j] else None,
        }
    cohort = {
        "appearance_rows": int(selection.sum()),
        "games": int(np.unique(data["game"][selection]).size),
        "panel_rows": int((selection & data["panel"]).sum()),
        "statistics": stats,
    }
    if np.any(w <= 0):
        return {**cohort, "differences": None}
    nlls = totals / w[:, None]
    mses = mre / w[:, None]
    result = {
        **cohort,
        "differences": {
            f"{ARMS[a]} vs {ARMS[b]}": {
                "nll": float(np.mean(nlls[:, a] - nlls[:, b])),
                "mse": float(np.mean(mses[:, a] - mses[:, b])),
            }
            for a, b in PAIRS
        },
    }
    if infer:
        week = (data["date"][selection].astype(np.int64) + 3) // 7
        result["intervals"] = {
            "game": _paired(loss[selection], weight[selection], data["game"][selection]),
            "week": _paired(loss[selection], weight[selection], week),
        }
    return result


def _targets(
    db: duckdb.DuckDBPyConnection, directory: Path, year: int, data: dict[str, Any]
) -> list[Appearance]:
    rows, _ = load_appearances(db, directory, season_start_year=year, before=date(year + 1, 7, 1))
    targets = {(r.game_id, int(r.player_id)): r for r in rows}
    keys = list(zip(data["game"].tolist(), data["player"].tolist(), strict=True))
    if set(keys) != set(targets) or len(keys) != len(rows):
        raise ValueError("scored appearances differ from frozen keys")
    ordered = [targets[key] for key in keys]
    if not np.array_equal(
        np.array([r.game_date for r in ordered], dtype="datetime64[D]"), data["date"]
    ):
        raise ValueError("scored appearance dates differ from forecasts")
    return ordered


def _measure(rows: list[Appearance], data: dict[str, Any]) -> tuple[Any, Any, Any]:
    predictions = data["prediction"]
    weight = np.zeros(predictions.shape[:2])
    loss = np.zeros_like(predictions)
    squared = np.zeros_like(predictions)
    for i, row in enumerate(rows):
        if row.minutes_ms <= 0:
            continue
        for j, feature in enumerate(FEATURES):
            n, d, status = target_of(feature, row)
            if status != "observed" or not np.isfinite(predictions[i, j, 0]):
                continue
            assert n is not None and d is not None
            width = d / feature.scale
            p = predictions[i, j]
            weight[i, j] = width
            loss[i, j] = nll(feature, np.array(n, dtype=float), np.array(d, dtype=float), p)
            squared[i, j] = width * (p - n / width) ** 2
    return loss, squared, weight


def _decide(regular: dict[str, Any]) -> dict[str, Any]:
    pooled = regular["pooled"]
    seasons = [regular[str(y)] for y in OUTER]
    decisions: dict[str, Any] = {}
    for a, b in PAIRS:
        name = f"{ARMS[a]} vs {ARMS[b]}"
        if (
            pooled["differences"] is None
            or "intervals" not in pooled
            or any(interval is None for interval in pooled["intervals"].values())
            or any(s["differences"] is None for s in seasons)
        ):
            decisions[name] = {"gate": "unavailable"}
            continue
        change = pooled["differences"][name]["nll"]
        points = [s["differences"][name]["nll"] for s in seasons]
        intervals = {kind: pooled["intervals"][kind][name] for kind in ("game", "week")}
        harmed = []
        for feature, entry in pooled["statistics"].items():
            diff = entry["nll"][ARMS[a]] - entry["nll"][ARMS[b]]
            if diff >= 0.005 and all(c["features"][feature][0] > 0 for c in intervals.values()):
                harmed.append(feature)
        checks = {
            "practical_gain": change <= -0.001,
            "both_intervals_favorable": all(c["pooled"][1] < 0 for c in intervals.values()),
            "both_season_points_favorable": all(p < 0 for p in points),
            "no_confirmed_feature_harm": not harmed,
        }
        decisions[name] = {
            "gate": "passed" if all(checks.values()) else "failed",
            "checks": checks,
            "confirmed_harmed_features": harmed,
        }
    advanced = [
        arm
        for arm in ARMS[1:]
        if decisions[f"{arm} vs baseline"]["gate"] == "passed"
        and (arm != "interaction" or decisions["interaction vs additive"]["gate"] == "passed")
    ]
    return {"contrasts": decisions, "advanced": advanced}


def score_outer(
    data: Path, forecast_dir: Path, index_pin: str, fit_commit: str, output: Path
) -> str:
    if output.exists():
        raise FileExistsError(output)
    protocol = verify_protocol(PROTOCOL, PROTOCOL_PIN, REPO_ROOT)
    index = read_json(checked_file(forecast_dir / "index.json", index_pin))
    if (
        index["protocol"] != {**protocol, "head_commit": fit_commit}
        or index["inner_sha256"] != INNER_PIN
        or index["panel_sha256"] != PANEL_PIN
        or index["features"] != list(CODES)
        or index["arms"] != list(ARMS)
        or set(index["seasons"]) != {str(y) for y in OUTER}
    ):
        raise ValueError("forecast index differs from the independently reviewed trial")
    _, _, panel = _panel(data / "processed/skill-age-era/issue-244-v1")
    with duckdb.connect() as db:
        boxes = {y: box_source(data / "raw", y, panel["box_sources"][str(y)]) for y in OUTER}
        frozen = {
            y: _frozen(forecast_dir / str(y), index["seasons"][str(y)], game_keys(db, boxes[y], y))
            for y in OUTER
        }
        targets = {y: _targets(db, boxes[y], y, frozen[y]) for y in OUTER}
    measured = [_measure(targets[y], frozen[y]) for y in OUTER]
    loss, squared, weight = (np.concatenate(arrays) for arrays in zip(*measured, strict=True))
    combined = {
        name: np.concatenate([frozen[y][name] for y in OUTER])
        for name in frozen[OUTER[0]]
        if name != "prediction"
    }
    years = np.concatenate([np.full(len(frozen[y]["game"]), y) for y in OUTER])
    playoff = np.char.startswith(combined["game"], "004")
    results = {}
    for role, flag in (("regular", ~playoff), ("playoffs", playoff)):
        results[role] = {
            "pooled": _summary(loss, squared, weight, flag, combined, infer=True),
            **{
                str(y): _summary(loss, squared, weight, flag & (years == y), combined, infer=True)
                for y in OUTER
            },
        }
    age = combined["age"]
    prior = combined["prior"]
    slices = {
        "verified_age": np.isfinite(age),
        "missing_age": ~np.isfinite(age),
        "under_24": age < 24,
        "24_to_29": (age >= 24) & (age < 30),
        "30_plus": age >= 30,
        "under_20_prior": (prior >= 0) & (prior < 20),
        "first_observed_this_season": combined["rookie"],
    }
    results["regular_slices"] = {
        key: _summary(loss, squared, weight, mask & ~playoff, combined)
        for key, mask in slices.items()
    }
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "score.json"
        write_json(
            stage,
            {
                "protocol": protocol,
                "forecast_index_sha256": index_pin,
                "results": results,
                "decision": _decide(results["regular"]),
            },
        )
        stage.chmod(0o600)
        output.hardlink_to(stage)
    return sha256_file(output)
