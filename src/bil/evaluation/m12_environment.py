"""#561. Historical schedule ablations at locked #536 projected margins."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy.special import ndtr  # type: ignore[import-untyped]

from bil.data.pilot_sources import sha256_file
from bil.evaluation import m11_final
from bil.evaluation import m12_reference as reference
from bil.evaluation.m11 import game_raw
from bil.evaluation.m12_manifest import assert_forecast_fields
from bil.models.darko import validation
from bil.models.expected_impact_outer import ADDENDUM, parse_config
from bil.models.team_outcomes import BoxIndex

Float = NDArray[np.float64]
Row = dict[str, Any]
LEDGER_MANIFEST = "a60ea834a2f65bc7df7936f4f04cad654cce4aac73716d0a4efeca80a511b48b"


@dataclass(frozen=True)
class Example:
    day: date
    home: int
    away: int
    projected: float
    margin: float


def locked_games(data: Path, fixture: Path) -> dict[str, Example]:
    """Restore #349's development game design. Test responses never enter the fit."""
    ref = reference.read_fixture(fixture)
    reference.verify_fixture(ref)
    frozen = json.loads(reference.FREEZE.read_text())
    reference.verify_export_files(data, frozen)
    logs, games = validation._load_all_logs_and_games(
        data / "raw", parse_config(ADDENDUM.read_text())
    )
    index = BoxIndex.build(logs)
    eligible = [g for g in games if not g.playoff and g.home and g.away and g.margin is not None]
    dev = sorted(
        (g for g in eligible if g.season in (2021, 2022)), key=lambda g: (g.day, g.game_id)
    )
    names = m11_final.ensembles()["all"]
    adapters = reference._adapters(data, frozen, [2021, 2022])
    raws = {
        name: (game_raw(dev, index, adapters[name], reference.EXPECTED_PACE, view="projected")[0],)
        for name in names
    }
    weights = ref.manifest["weights"]["game_weights"]["all"]
    fitted = m11_final.fit_weights(
        [raws[n][0] for n in names], np.asarray([g.margin for g in dev], dtype=float)
    )
    np.testing.assert_allclose(fitted, weights, rtol=0, atol=1e-9)
    predictions = reference.ensemble_prediction(None, raws, weights, names)
    out = {
        g.game_id: Example(
            g.day, int(g.home or ""), int(g.away or ""), float(p), float(g.margin or 0)
        )
        for g, p in zip(dev, predictions, strict=True)
    }
    by_id = {g.game_id: g for g in eligible}
    t = ref.games
    for i in np.flatnonzero(~t["playoff"].astype(bool)):
        key = f"{int(t['game_id'][i]):010d}"
        g = by_id[key]
        if key in out or g.day.toordinal() != t["day"][i] or g.margin != t["margin"][i]:
            raise ValueError(f"Reference game mismatch: {key}")
        out[key] = Example(
            g.day,
            int(g.home or ""),
            int(g.away or ""),
            float(t["ensemble_all_projected"][i]),
            float(t["margin"][i]),
        )
    if len(out) != 6140 or len(dev) != 2460:
        raise ValueError("Incomplete M11 regular-season panel")
    return out


FIELDS = """game_id game_date season team_id opponent_id designated_home neutral_site venue_id
city timezone venue_role trip_game venue_elevation_city_ft denver_or_salt_lake
previous_game_date rest_days b2b three_in_four four_in_six travel_miles
standings_through win_pct games_back_cutoff eliminated_by_wins_bound""".split()


def checked(path: Path, digest: str) -> Path:
    if sha256_file(path) != digest:
        raise ValueError(f"Input drift: {path.name}")
    return path


def schedule(data: Path) -> list[Row]:
    root = data / "processed/game-context-v3-release"
    pins = json.loads(checked(root / "manifest.json", LEDGER_MANIFEST).read_text())
    context = checked(root / "game_context.parquet", pins["output_sha256"])
    assert_forecast_fields(FIELDS)
    times: dict[str, datetime] = {}
    with duckdb.connect(config={"threads": 2}) as db:
        for year in range(2022, 2027):
            cross = f"nba_schedule_crosswalk_{year}.parquet"
            espn = f"nba_schedule_{year}.parquet"
            src = data / "raw/m12-sdv"
            x = checked(src / "crosswalk" / cross, pins["input_sha256"]["nba_crosswalk/" + cross])
            e = checked(src / "espn" / espn, pins["input_sha256"]["espn_nba_schedules/" + espn])
            for key, stamp in db.execute(
                """select distinct x.nba_game_id,e.game_date_time
              from read_parquet(?) x join read_parquet(?) e
              on x.espn_game_id=cast(e.id as varchar)
              where e.time_valid and e.game_date_time is not null and x.nba_game_id like '002%'""",
                [str(x), str(e)],
            ).fetchall():
                if times.setdefault(key, stamp) != stamp:
                    raise ValueError("Ambiguous schedule time")
        rows = db.execute(
            f"""select {",".join(FIELDS)} from read_parquet(?)
             where season between 2021 and 2025 order by game_date,game_id,designated_home desc""",
            [str(context)],
        ).fetchall()
    return [dict(zip(FIELDS, r, strict=True), tip=times.get(r[0])) for r in rows]


def late(day: date) -> bool:
    return day.month in (3, 4)


def hour(tip: datetime, zone: str) -> float:
    if tip.utcoffset() is None:
        raise ValueError("Schedule time needs offset")
    local = tip.astimezone(ZoneInfo(zone))
    return local.hour + local.minute / 60


def side(row: Row, prior: Row | None) -> dict[str, float]:
    """Use the preceding arena, never a franchise's nominal home time zone."""
    day = row["game_date"]
    if any(
        row[k] is not None and row[k] >= day for k in ("standings_through", "previous_game_date")
    ):
        raise ValueError("Future or current history")
    if row["win_pct"] is not None and row["standings_through"] is None:
        raise ValueError("Undated record")
    if prior and (
        prior["team_id"] != row["team_id"]
        or prior["season"] != row["season"]
        or prior["game_date"] != row["previous_game_date"]
    ):
        raise ValueError("Wrong previous game")
    tip = row["tip"]
    if tip and tip.utcoffset() is None:
        raise ValueError("Schedule time needs offset")
    if tip and tip.astimezone(ZoneInfo("America/New_York")).date() != day:
        tip = None
    zone = row["timezone"]
    origin = prior["timezone"] if prior else None
    known = bool(origin and zone and row["travel_miles"] is not None)
    # Same instant in both zones, so changing the clocks in place is not travel.
    when = tip or datetime(day.year, day.month, day.day, 12, tzinfo=ZoneInfo("UTC"))
    offset = 0.0
    if known and origin:
        offset = (
            when.astimezone(ZoneInfo(zone)).replace(tzinfo=None)
            - when.astimezone(ZoneInfo(origin)).replace(tzinfo=None)
        ).total_seconds() / 3600
    local = hour(tip, zone) if zone and tip else None
    rest = row["rest_days"]
    high = row["denver_or_salt_lake"]
    if high and (row["city"], row["venue_elevation_city_ft"]) not in {
        ("Denver", 5280.0),
        ("Salt Lake City", 4327.0),
    }:
        raise ValueError("Unexpected altitude proxy")
    back = row["games_back_cutoff"]
    return dict(
        b2b=float(row["b2b"]),
        extra_rest=0.0 if rest is None else min(max(rest - 1, 0), 3),
        compressed=float(row["three_in_four"]),
        dense=float(row["four_in_six"]),
        road=max((row["trip_game"] or 1.0) - 1, 0.0) if row["venue_role"] == "away" else 0.0,
        miles=row["travel_miles"] / 1000 if known else 0.0,
        unknown_route=float(not known),
        east=max(offset, 0.0),
        west=max(-offset, 0.0),
        early_shift=(max(17.0 - local + offset, 0.0) - max(17.0 - local, 0.0))
        if local is not None
        else 0.0,
        early=max(17.0 - local, 0.0) if local is not None and row["venue_role"] == "home" else 0.0,
        missing_tip=float(local is None),
        recent_high=float(
            bool(high and prior and prior["denver_or_salt_lake"] and rest is not None and rest <= 2)
        ),
        record=(row["win_pct"] - 0.5) if row["win_pct"] is not None else 0.0,
        near=float(late(day) and back is not None and abs(back) <= 2),
        eliminated=float(late(day) and bool(row["eliminated_by_wins_bound"])),
    )


@dataclass(frozen=True)
class Context:
    day: date
    season: int
    home: int
    away: int
    neutral: bool
    supported: bool
    values: dict[str, float]


def contexts(rows: list[Row]) -> dict[str, Context]:
    history: dict[tuple[int, int, date], Row] = {}
    pairs: dict[str, list[tuple[Row, dict[str, float]]]] = defaultdict(list)
    for row in sorted(rows, key=lambda r: r["game_date"]):
        team = row["season"], row["team_id"]
        key = (*team, row["game_date"])
        if key in history:
            raise ValueError("Repeated team-date")
        previous = history.get((*team, row["previous_game_date"]))
        if row["game_id"].startswith("002"):
            pairs[row["game_id"]].append((row, side(row, previous)))
        history[key] = row
    result = {}
    for gid, pair in pairs.items():
        (h, a), (v, b) = sorted(pair, key=lambda r: not r[0]["designated_home"])
        if (
            h["neutral_site"] is None
            or not h["designated_home"]
            or v["designated_home"]
            or h["team_id"] != v["opponent_id"]
            or v["team_id"] != h["opponent_id"]
            or any(
                h[k] != v[k]
                for k in ("venue_id", "season", "game_date", "neutral_site", "timezone", "tip")
            )
        ):
            raise ValueError("Inconsistent schedule pair")
        vals = {k: a[k] - b[k] for k in a}
        neutral = h["neutral_site"]
        if not neutral:
            vals[f"home:{h['team_id']}"] = 1.0
            if h["venue_id"]:
                vals[f"venue:{h['venue_id']}"] = 1.0
        vals["city"] = float(h["denver_or_salt_lake"] and not neutral)
        supported = bool(
            h["venue_id"]
            and not any(s[k] for s in (a, b) for k in ("unknown_route", "missing_tip"))
        )
        result[gid] = Context(
            h["game_date"], h["season"], h["team_id"], v["team_id"], neutral, supported, vals
        )
    return result


LOAD = ("extra_rest", "compressed", "dense", "road")
TRAVEL = ("miles", "east", "west", "early", "early_shift", "unknown_route")
BLOCKS = {
    "rest": LOAD,
    "travel": TRAVEL,
    "schedule": LOAD + TRAVEL,
    "altitude": ("city",),
    "acclim": ("city", "recent_high"),
    "record": ("record",),
    "race": ("near", "eliminated"),
}
PENALTY = 100.0
DRAWS = 10_000


def fit(train: list[Context], residual: Float, fields: tuple[str, ...]) -> dict[str, float]:
    """Shrink all increments toward zero in natural units with a fixed ridge."""
    x = np.array([[r.values.get(k, 0.0) for k in fields] for r in train])
    beta = np.linalg.solve(x.T @ x + PENALTY * np.eye(len(fields)), x.T @ residual)
    return dict(zip(fields, beta.tolist(), strict=True))


def predict(rows: list[Context], base: Float, params: dict[str, dict[str, float]]) -> Float:
    return np.asarray(
        base[:, None]
        + np.array(
            [
                [sum(v * r.values.get(k, 0.0) for k, v in arm.items()) for arm in params.values()]
                for r in rows
            ]
        ),
        dtype=np.float64,
    )


def models(train: list[Context], residual: Float) -> dict[str, dict[str, float]]:
    if not train or any(r.day >= date(2023, 7, 1) or r.season not in (2021, 2022) for r in train):
        raise ValueError("Training crosses #536 boundary")
    fixed = tuple(sorted({k for r in train for k in r.values if k.startswith(("home:", "venue:"))}))
    arms: dict[str, dict[str, float]] = {"reference": {}}
    for name, fields in (("basic", ("b2b",)), ("adjusted", ("b2b", *fixed))):
        arms[name] = fit(train, residual, fields)
        for block, extra in BLOCKS.items():
            arms[name + "_" + block] = fit(train, residual, fields + extra)
    return arms


def metrics(loss: Float) -> Float:
    out = loss.copy()
    out[..., 0] = np.sqrt(out[..., 0])
    return out


def resample(loss: Float, cluster: list[int], draws: int) -> Float:
    """Resample paired games or Monday weeks, recomputing RMSE inside each draw."""
    _, index = np.unique(cluster, return_inverse=True)
    counts = np.bincount(index)
    n = len(counts)
    sums = np.zeros((n, *loss.shape[1:]))
    np.add.at(sums, index, loss)
    rng = np.random.default_rng(535)
    blocks = []
    for start in range(0, draws, 256):
        m = min(256, draws - start)
        pick = rng.integers(n, size=(m, n)) + np.arange(m)[:, None] * n
        w = np.bincount(pick.ravel(), minlength=m * n).reshape(m, n).astype(float)
        mean = (w @ sums.reshape(n, -1)) / (w @ counts)[:, None]
        blocks.append(metrics(mean.reshape(m, *loss.shape[1:])))
    return np.concatenate(blocks)


def score(
    rows: list[Context], p: Float, y: Float, sigma: float, names: list[str], draws: int = DRAWS
) -> Row:
    if not rows:
        return {"n": 0, "scores": None}
    if (
        p.shape != (len(rows), len(names))
        or y.shape != (len(rows),)
        or not np.isfinite(p).all()
        or not np.isfinite(y).all()
        or np.any(y == 0)
        or not 0 < sigma < float("inf")
    ):
        raise ValueError("Undefined paired score")
    win = ndtr(p / sigma).clip(1e-12, 1 - 1e-12)
    loss = np.stack(
        ((p - y[:, None]) ** 2, -np.log(np.where(y[:, None] > 0, win, 1.0 - win))), axis=-1
    )
    values = metrics(loss.mean(axis=0))
    weeks = [r.day.toordinal() - r.day.weekday() for r in rows]
    contrasts = {k: (k.split("_")[0] if "_" in k else "reference") for k in names[1:]}
    contrasts["adjusted"] = "basic"
    compares = {k: (names.index(k), names.index(c)) for k, c in contrasts.items()}
    compares["acclim_minus_city"] = (
        names.index("adjusted_acclim"),
        names.index("adjusted_altitude"),
    )
    result: Row = {
        "n": len(rows),
        "weeks": len(set(weeks)),
        "scores": dict(zip(names, values.tolist(), strict=True)),
        "contrasts": {
            k: {"control": names[j], "delta": (values[i] - values[j]).tolist()}
            for k, (i, j) in compares.items()
        },
    }
    for kind, groups in (("week", weeks), ("game", list(range(len(rows))))):
        samples = resample(loss, groups, draws)
        for k, (i, j) in compares.items():
            result["contrasts"][k][kind] = np.percentile(
                samples[:, i] - samples[:, j], [2.5, 97.5], axis=0
            ).T.tolist()
    return result


def study(games: dict[str, Example], ledger: dict[str, Context], draws: int = DRAWS) -> Row:
    keys = sorted(games, key=lambda k: (games[k].day, k))
    for k in keys:
        r, g = ledger[k], games[k]
        if (r.day, r.home, r.away) != (g.day, g.home, g.away):
            raise ValueError(f"Context orientation mismatch: {k}")
    train = [k for k in keys if ledger[k].season in (2021, 2022)]
    test = [k for k in keys if ledger[k].season not in (2021, 2022)]
    residual = np.array([games[k].margin - games[k].projected for k in train])
    sigma = float(np.sqrt(np.mean(residual**2)))
    params = models([ledger[k] for k in train], residual)
    rows = [ledger[k] for k in test]
    p = predict(rows, np.array([games[k].projected for k in test]), params)
    y = np.array([games[k].margin for k in test])
    results: Row = {}
    for group, years in (
        ("2023", [2023]),
        ("2024", [2024]),
        ("gold", [2023, 2024]),
        ("silver", [2025]),
    ):
        for segment in ("all", "late", "non_neutral", "neutral", "supported", "high"):
            ix = [
                i
                for i, r in enumerate(rows)
                if r.season in years
                and {
                    "all": True,
                    "late": late(r.day),
                    "non_neutral": not r.neutral,
                    "neutral": r.neutral,
                    "supported": r.supported,
                    "high": bool(r.values["city"]),
                }[segment]
            ]
            results[f"{group}_{segment}"] = score(
                [rows[i] for i in ix], p[ix], y[ix], sigma, list(params), draws
            )
    return dict(
        version="561-v1",
        tier="retrospective_date_proxy",
        fit_end="2023-07-01 exclusive",
        source_sha256=sha256_file(Path(__file__)),
        ledger=LEDGER_MANIFEST,
        reference=reference.REFERENCE_CONTENT_SHA256,
        training=len(train),
        paired=len(test),
        excluded=[k for k in sorted(ledger) if k not in games],
        training_high=sum(ledger[k].values["city"] for k in train),
        training_recent_difference=sum(abs(ledger[k].values["recent_high"]) for k in train),
        sigma=sigma,
        penalty=PENALTY,
        params=params,
        draws=draws,
        seed=535,
        metric_order=["margin_rmse", "win_log_loss"],
        results=results,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "fixture", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    ledger = contexts(schedule(args.data))
    games = locked_games(args.data, args.fixture)
    result = study(games, ledger)
    with args.output.open("x") as out:
        json.dump(result, out, sort_keys=True, allow_nan=False, indent=2)


if __name__ == "__main__":
    main()
