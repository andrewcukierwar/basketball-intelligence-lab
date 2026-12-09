"""Outer daily export of the frozen EPM v2 and its common-universe v1 replay (#438, §8).

Addendum 2 registers this run. For every season from 2021-22 through 2025-26 the runner
fits, at each daily origin, the frozen ``epm_v2`` (stage-2 candidate with the stage-3 cold
proxy) and the v1 method on the same rows (``epm_v1_replay``). Each fit uses rows strictly
before its origin, and the origin's outcomes are revealed only after its ratings are held.
The ratings become M11 canonical Parquet with separate native heads (level, context, cold).

- 2021-22 and 2022-23 reuse the frozen development universe. Every fit on an archived
  origin must reproduce the stage-2/stage-3 forecasts exactly.
- 2023-24 and 2024-25 use #215's registered primary universe.
- 2025-26 adds the #166 Silver season (ADR-0051) under the same rule, with the #138
  ownership anti-join recomputed and its key digest recorded.

``v1-gate`` is the protocol's outer v1 parity gate: the v2 fitting path at W2 (8000, 8000)
on #129's own rows must reproduce #129's daily possession arrays at gap 0.0.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.evaluation.m11_inputs import verify_silver_logs
from bil.features.box_build import load_appearances
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN
from bil.models.epm.v2_inputs import DEV_SEASONS, SeasonUniverse, _model_path
from bil.models.epm.v2_run import V1, Arm, OriginForecast, fit_origin
from bil.models.epm.v2_stage3 import proxy_origin
from bil.models.expected_impact import (
    FINAL_SPM_FIT,
    SPM_MANIFEST,
    SPM_RUN,
    Ratings,
    predict_informed,
    prepare,
    spm_fit,
)
from bil.models.expected_impact_outer import outer_logs
from bil.models.rapm import expanded_inputs
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.context_ablation import CONTEXT_SQL, TIMING_SQL, register
from bil.models.rapm.final_history import fit_history
from bil.models.rapm.final_history_inner_score import SCORED_POINTS_SQL, _scored_points
from bil.models.rapm.final_history_inputs import (
    JOIN_COLUMNS,
    HistorySource,
    _earlier_points,
    _subset,
)
from bil.models.rapm.final_history_run import load_priors
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    ROW_SQL,
    SeasonLoad,
    _count,
    assemble,
    build_matrix,
    verify_addendum,
    verify_pilot,
    verify_row_set,
)
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]

OUTER_SEASONS = (2023, 2024, 2025)
SEASONS = (*DEV_SEASONS, *OUTER_SEASONS)
SILVER = 2025
SILVER_END = date(2026, 7, 1)
CANDIDATE = Arm.parse("raw|W5-H365|4000_4000")
MODELS = ("epm_v2", "epm_v1_replay")
FREEZE = REPO_ROOT / "docs/research/epm-freeze-v2.json"
FREEZE_SHA256 = "4321dfa9af69d3c58930824fb6123cb804c887298a8d4eb1af5e17128e85ab4a"
ADDENDUM_2 = REPO_ROOT / "docs/research/epm-v2-addendum-2.md"
ADDENDUM_2_SHA256 = "c4064a56ef3bc437e719e939ca68584940692d70fd43153b5940299f39ccb215"
STAGES = "processed/epm_v2"
GAMMA = tuple(f"gamma_{i}" for i in range(8))
MAX_RSS_MIB = 8192


# --- freeze binding ----------------------------------------------------------------------------


def check_freeze(repo: Path = REPO_ROOT) -> dict[str, Any]:
    """The committed freeze record, refusing if any frozen module has drifted."""
    record: dict[str, Any] = read_json(
        checked_file(repo / FREEZE.relative_to(REPO_ROOT), FREEZE_SHA256)
    )
    drift = [
        path
        for path, digest in record["code_sha256"].items()
        if sha256_file(repo / "src" / path) != digest
    ]
    if drift:
        raise ValueError(f"frozen EPM v2 modules changed: {drift}")
    return record


def config_hashes(record: dict[str, Any]) -> dict[str, str]:
    replay = {
        "arm": V1.name,
        "cold": "SPM cold pair",
        "freeze_sha256": FREEZE_SHA256,
        "rows": record["configuration"]["rows"],
    }
    return {
        "epm_v2": str(record["configuration_sha256"]),
        "epm_v1_replay": sha256(json.dumps(replay, sort_keys=True).encode()).hexdigest(),
    }


# --- 2025-26 Silver (ADR-0051) -----------------------------------------------------------------


def season_dates(load: SeasonLoad) -> NDArray[np.datetime64]:
    raw = load.data["game_date"]
    dates = np.asarray(raw, dtype="datetime64[D]")
    first, stop = np.datetime64(date(load.season, 7, 1)), np.datetime64(SILVER_END)
    if (
        np.any(np.ma.getmaskarray(raw))
        or np.any(np.isnat(dates))
        or np.any(dates < first)
        or np.any(dates >= stop)
    ):
        raise ValueError(f"{load.pin.label} contains out-of-scope game dates")
    return dates


def _control_digest(keys: Sequence[tuple[str, int, int]]) -> str:
    return sha256("".join(f"{g},{r},{s}\n" for g, r, s in keys).encode()).hexdigest()


def silver_view(data: Path, temp: Path) -> tuple[SeasonLoad, dict[str, Any]]:
    """Outcome-free 2025-26 Silver rows under the common-universe rule (#161 rows, #138)."""
    pin = SILVER_2025_PIN
    row_dir = data / "processed" / pin.label / pin.row_set
    pilot_dir = data / "processed" / pin.label / pin.pilot_build
    manifest = verify_row_set(row_dir, SILVER, pin)
    digests = verify_pilot(pilot_dir, pin, manifest)
    with duckdb.connect() as conn:
        conn.execute(f"SET temp_directory = '{str(temp).replace(chr(39), chr(39) * 2)}'")
        register(conn, row_dir, pilot_dir)
        for table in ("game", "model_row"):
            years = {
                r[0]
                for r in conn.execute(f"SELECT DISTINCT season_start_year FROM {table}").fetchall()
            }
            if years != {SILVER}:
                raise ValueError(f"{pin.label} {table} has seasons {years}")
        if conn.execute("SELECT count(*) FROM model_row WHERE weight <> 1.0").fetchone() != (0,):
            raise ValueError("model rows must have unit weight (ADR-0013)")
        conn.execute(
            f"CREATE OR REPLACE TEMP TABLE context AS "
            f"SELECT * EXCLUDE (model_points) FROM ({CONTEXT_SQL})"
        )
        conn.execute(
            "CREATE OR REPLACE TEMP VIEW game_latest AS SELECT game_id, home_team_id, "
            "away_team_id FROM game QUALIFY row_number() OVER "
            "(PARTITION BY game_id ORDER BY revision DESC) = 1"
        )
        audit = {name: _count(conn, sql) for name, sql in TIMING_SQL.items()}
        if (
            audit["own_points_sequenced_before_start"]
            or audit["event_and_allocation_scores_disagree"]
        ):
            raise ValueError(f"{pin.label} pre-possession covariates fail the timing audit")
        players = ", ".join(
            f"CAST(c.{side}_player_ids[{i}] AS BIGINT) AS {side[0]}{i}"
            for side in ("offense", "defense")
            for i in range(1, 6)
        )
        query = ROW_SQL.format(
            players=players,
            stream_revision="c.stream_revision, ",
            game_revision="c.game_revision, ",
            outcome="",
        )
        rows = conn.execute(query).fetchnumpy()
    if "model_points" in rows:
        raise ValueError("the Silver projection must be outcome-free")
    if np.any(rows["off_n"] != 5) or np.any(rows["def_n"] != 5):
        raise ValueError("every model row needs five players on each side")
    loaded = len(rows["game_id"])
    excluded = expanded_inputs._excluded_control_keys(pilot_dir, row_dir / "model_row.parquet")
    digest = _control_digest(excluded)
    rows = expanded_inputs._exclude(rows, excluded, len(excluded), digest)
    load = SeasonLoad(SILVER, pin, manifest, digests, audit, {}, rows, set())
    days = season_dates(load)
    game = np.asarray(rows["game_id"]).astype(str)
    seq = np.asarray(rows["possession_seq"], dtype=np.int64)
    if len(set(zip(game.tolist(), seq.tolist(), strict=True))) != game.size:
        raise ValueError("Silver possession keys repeat")
    for column in JOIN_COLUMNS:
        if np.any(np.ma.getmaskarray(rows[column])):
            raise ValueError(f"Silver rows contain a missing {column}")
    roles = np.asarray(rows["season_type"]).astype(str)
    receipt = {
        "row_manifest_sha256": pin.row_manifest_sha256,
        "pilot_manifest_sha256": pin.pilot_manifest_sha256,
        "loaded_rows": loaded,
        "excluded_control_keys": len(excluded),
        "excluded_control_keys_sha256": digest,
        **{
            role: {
                "games": int(np.unique(game[roles == role]).size),
                "rows": int((roles == role).sum()),
            }
            for role in ("regular", "playoffs")
        },
        "first_date": str(np.min(days)),
        "last_date": str(np.max(days)),
    }
    return load, receipt


def silver_points(
    data: Path, view: SeasonLoad, first: date, stop: date, role: str
) -> NDArray[np.float64]:
    """``_scored_points`` for Silver rows, whose dates follow the #215 data end."""
    dates = season_dates(view)
    if (
        "model_points" in view.data
        or np.any(dates < np.datetime64(first))
        or np.any(dates >= np.datetime64(stop))
        or np.any(view.data["season_type"] != role)
    ):
        raise ValueError("Silver outcome query is outside its score window")
    model = _model_path(data, view)
    digest = next(
        item["sha256"]
        for item in view.row_manifest["output_artifacts"]
        if item["filename"] == "model_row.parquet"
    )
    checked_file(model, digest)
    columns = {key: np.asarray(view.data[key]) for key in JOIN_COLUMNS}
    columns["game_date"] = dates.astype("datetime64[us]")
    position = np.arange(len(dates), dtype=np.int64)
    with duckdb.connect() as conn:
        conn.register("eligible", {**columns, "position": position})
        result = conn.execute(
            SCORED_POINTS_SQL, [str(model), first, stop, stop, SILVER, role]
        ).fetchnumpy()
    if not np.array_equal(result["position"], position) or np.any(
        np.ma.getmaskarray(result["model_points"])
    ):
        raise ValueError("Silver outcomes do not match the exact possession keys")
    points = np.asarray(result["model_points"], dtype=np.float64)
    if not np.isfinite(points).all() or np.any(points < 0):
        raise ValueError("Silver points must be finite and nonnegative")
    out: NDArray[np.float64] = points * 100.0
    return out


def outer_priors(
    data: Path, registry: dict[str, Any], season: int
) -> tuple[Any, list[Any], list[Any], dict[str, Any]]:
    """The #35 raw SPM and box logs serving an outer season (filtered per cutoff later)."""
    if season < SILVER:
        return load_priors(data, registry, season, date(season + 1, 7, 1))
    directory = data / "processed" / "spm" / SPM_RUN
    manifest = read_json(checked_file(directory / "manifest.json", SPM_MANIFEST))
    digest = manifest["outputs"][FINAL_SPM_FIT]
    if digest != registry["spm"]["2024"]:
        raise ValueError("the 2025-26 SPM must be the registered final #35 fit")
    model = spm_fit(read_json(checked_file(directory / FINAL_SPM_FIT, digest)))
    if model.origin_cutoff >= date(SILVER, 10, 1):
        raise ValueError("the SPM fit must precede the Silver opening")
    pin = registry["box"]["2024"]
    previous, previous_receipt = outer_logs(
        data / "raw",
        2024,
        {"snapshot": pin["snapshot"], "sha256": pin["snapshot_sha256"]},
        before=date(2025, 7, 1),
    )
    logs = verify_silver_logs(data)
    with duckdb.connect() as conn:
        current, profile = load_appearances(
            conn,
            data / "raw" / SILVER_2025_PIN.label / "issue-133-r3-v1",
            season_start_year=SILVER,
            before=SILVER_END,
        )
    return (
        model,
        previous,
        current,
        {
            "spm_fit_sha256": digest,
            "spm_manifest_sha256": SPM_MANIFEST,
            "box": {"2024": previous_receipt, "2025": {"logs": logs, **profile}},
        },
    )


class OuterUniverse(SeasonUniverse):
    """One outer season's common universe, with the development universe's outcome clock."""

    def __init__(self, data: Path, temp: Path, season: int):  # noqa: D107
        if season not in OUTER_SEASONS:
            raise ValueError("outer universes are 2023-24, 2024-25 and 2025-26")
        self.data, self.season = data, season
        self.source = HistorySource(data, temp)
        self.opening = date(season, 10, 1)
        registered = min(season, SILVER - 1)
        views = [
            self.source._project(year, True) for year in self.source._years(registered, "primary")
        ]
        self.silver_receipt: dict[str, Any] | None = None
        if season == SILVER:
            silver, self.silver_receipt = silver_view(data, temp)
            views.append(silver)
        if views[-1].season != season or any(v.season > season for v in views):
            raise ValueError("the universe must end with its scored season")
        materialized = []
        for view in views:
            if view.season < season:
                points = _earlier_points(_model_path(data, view), view, self.opening)
            else:
                points = np.full(len(view.data["game_id"]), np.nan)
            materialized.append(replace(view, data={**view.data, "model_points": points}))
        self.view = views[-1]
        self.start = sum(len(v.data["game_id"]) for v in views[:-1])
        self.rows = assemble(materialized)
        self.design = build_matrix(self.rows.offense, self.rows.defense)
        self.days = season_dates(self.view)
        if np.any(self.days < np.datetime64(self.opening)):
            raise ValueError("season rows precede the registered opening")
        self.role = np.asarray(self.view.data["season_type"]).astype(str)
        self.revealed_through = None
        model, previous, current, receipt = outer_priors(data, self.source.registry, season)
        self.raw_fit, self.previous, self.current = model, previous, current
        self.raw_receipt = receipt
        self.skills = None

    def reveal(self, first: date, stop: date) -> NDArray[np.int64]:
        """As ``SeasonUniverse.reveal``, with the Silver outcome query for 2025-26."""
        if self.revealed_through is not None and first < self.revealed_through:
            raise ValueError("the outcome clock cannot move backwards")
        if first < self.opening:
            raise ValueError("pre-season outcomes are already in history")
        out = np.zeros(0, dtype=np.int64)
        for role in ("regular", "playoffs"):
            keep = (
                (self.days >= np.datetime64(first))
                & (self.days < np.datetime64(stop))
                & (self.role == role)
            )
            if not keep.any():
                continue
            target = np.flatnonzero(keep) + self.start
            if np.isfinite(self.rows.y[target]).any():
                raise ValueError("an outcome was already revealed")
            subset = _subset(self.view, keep)
            if self.season == SILVER:
                points = silver_points(self.data, subset, first, stop, role)
            else:
                points, _ = _scored_points(
                    _model_path(self.data, self.view), subset, first, stop, role
                )
            self.rows.y[target] = points
            out = np.concatenate([out, target])
        self.revealed_through = stop
        return out


# --- daily export ------------------------------------------------------------------------------


def calendar(universe: SeasonUniverse) -> list[date]:
    """1 October, every played or box-log game date, then the terminal 1 July (addendum 2 §3)."""
    played = {d.item() for d in universe.days.astype("datetime64[D]")}
    box = {row.game_date for row in universe.current if row.game_date >= universe.opening}
    terminal = date(universe.season + 1, 7, 1)
    days = sorted({universe.opening, *played, *box, terminal})
    if days[0] != universe.opening or days[-1] != terminal:
        raise ValueError("season inputs fall outside the registered origins")
    return days


class ArchiveParity:
    """Exact reproduction of the frozen stage-2 (v1 replay) and stage-3 (epm_v2) forecasts."""

    def __init__(self, data: Path, season: int, record: dict[str, Any]):
        parents = record["parents"]
        self.folders = {}
        self.entries: dict[str, dict[str, dict[str, str]]] = {}
        for stage in ("stage2", "stage3"):
            root = data / STAGES / f"{stage}-v1"
            index = read_json(checked_file(root / "index.json", parents[f"{stage}_index_sha256"]))
            self.folders[stage] = root / str(season)
            self.entries[stage] = {e["label"]: e["files"] for e in index["seasons"][str(season)]}
            if stage == "stage2":
                self.v1_column = list(index["arms"]).index(V1.name)
        self.checked = 0
        self.max_gap = 0.0

    def _load(self, stage: str, label: str) -> Any:
        name = f"{label}-forecast.npz"
        files = self.entries[stage].get(label, {})
        if name not in files:
            raise ValueError(f"{stage} has no archived forecast for {label}")
        return np.load(checked_file(self.folders[stage] / name, files[name]))

    def check(self, universe: SeasonUniverse, day: date, v2: FloatArray, v1: FloatArray) -> None:
        label = day.isoformat()
        local = universe.scored(day, day + timedelta(days=1)) - universe.start
        keys = np.asarray(universe.view.data["possession_seq"])[local].astype(np.int64)
        games = np.asarray(universe.view.data["game_id"])[local].astype(str)
        with self._load("stage3", label) as s3, self._load("stage2", label) as s2:
            for archived in (s3, s2):
                if not (
                    np.array_equal(archived["game_id"], games)
                    and np.array_equal(archived["possession_seq"], keys)
                ):
                    raise ValueError(f"archived keys differ at {label}")
            gaps = (
                float(np.max(np.abs(s3["prediction"][:, 0] - v2))),
                float(np.max(np.abs(s2["prediction"][:, self.v1_column] - v1))),
            )
        self.max_gap = max(self.max_gap, *gaps)
        if max(gaps) != 0.0:
            raise ValueError(f"export fits do not reproduce the frozen archive at {label}: {gaps}")
        self.checked += 1


def _table(
    model: str, digest: str, season: int, day: date, rating: Ratings
) -> dict[str, NDArray[Any]]:
    n = rating.player_ids.size
    values = rating.rating
    return {
        "model_id": np.full(n, model),
        "config_hash": np.full(n, digest),
        "season": np.full(n, season, dtype=np.int64),
        "as_of_date": np.full(n, np.datetime64(day, "us")),
        "player_id": rating.player_ids.astype(np.int64),
        "o_impact": values[:, 0].astype(np.float64),
        "d_impact": values[:, 1].astype(np.float64),
    }


def _concat(parts: list[dict[str, NDArray[Any]]]) -> dict[str, NDArray[Any]]:
    return {key: np.concatenate([p[key] for p in parts]) for key in parts[0]}


RATINGS_SQL = """
COPY (
    SELECT model_id, config_hash, 'pregame' AS clock_type, CAST(season AS INTEGER) AS season,
           CAST(as_of_date AS DATE) AS as_of_date,
           CAST(CAST(as_of_date AS DATE) - INTERVAL 1 DAY AS DATE) AS fit_through,
           player_id, o_impact, d_impact, o_impact + d_impact AS total_impact
    FROM t
    ORDER BY season, as_of_date, player_id
) TO '{path}' (FORMAT PARQUET)
"""


def write_ratings(path: Path, columns: dict[str, NDArray[Any]]) -> None:
    with duckdb.connect() as db:
        db.register("t", columns)
        db.execute(RATINGS_SQL.format(path=str(path).replace("'", "''")))


def write_heads(path: Path, columns: dict[str, NDArray[Any]]) -> None:
    with duckdb.connect() as db:
        db.register("h", columns)
        db.execute(
            f"COPY (SELECT model_id, CAST(season AS INTEGER) AS season, "
            f"CAST(as_of_date AS DATE) AS as_of_date, level, {', '.join(GAMMA)}, cold_o, cold_d "
            f"FROM h ORDER BY model_id, season, as_of_date) "
            f"TO '{str(path).replace(chr(39), chr(39) * 2)}' (FORMAT PARQUET)"
        )


def export_season(data: Path, output: Path, season: int, *, repo: Path = REPO_ROOT) -> str:
    """Fit both arms at every daily origin of ``season``; publish ratings and heads atomically."""
    if output.exists():
        raise FileExistsError(output)
    record = check_freeze(repo)
    addendum = verify_addendum(ADDENDUM_2, ADDENDUM_2_SHA256, repo)
    hashes = config_hashes(record)
    started = perf_counter()
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".epm-outer-") as temp:
        stage = Path(temp) / "out"
        stage.mkdir(mode=0o700)
        universe: SeasonUniverse
        if season in DEV_SEASONS:
            universe = SeasonUniverse(data, Path(temp), season, skills_manifest=None)
            parity: ArchiveParity | None = ArchiveParity(data, season, record)
        else:
            universe = OuterUniverse(data, Path(temp), season)
            parity = None
        days = calendar(universe)
        ratings: dict[str, list[dict[str, NDArray[Any]]]] = {m: [] for m in MODELS}
        heads: list[dict[str, Any]] = []
        audits = []
        for day in days:
            if _peak_memory_mib() > MAX_RSS_MIB:
                raise RuntimeError("registered memory budget exhausted")
            stop = day + timedelta(days=1)
            scored = universe.scored(day, stop)
            v2: OriginForecast = proxy_origin(universe, day, scored, [CANDIDATE])
            v1: OriginForecast = fit_origin(universe, day, scored, [V1])
            if parity is not None and scored.size:
                parity.check(universe, day, v2.predictions[:, 0], v1.predictions[:, 0])
            gamma = np.asarray(v1.prepared["raw"].gamma, dtype=np.float64)
            if gamma.shape != (len(GAMMA),):
                raise ValueError("unexpected context width")
            for model, forecast, arm in (("epm_v2", v2, CANDIDATE), ("epm_v1_replay", v1, V1)):
                rating = forecast.ratings[arm.name]
                assert rating.cold is not None
                ratings[model].append(_table(model, hashes[model], season, day, rating))
                heads.append(
                    {
                        "model_id": model,
                        "season": season,
                        "as_of_date": np.datetime64(day, "us"),
                        "level": float(rating.intercept),
                        **{g: float(x) for g, x in zip(GAMMA, gamma, strict=True)},
                        "cold_o": float(rating.cold[0]),
                        "cold_d": float(rating.cold[1]),
                    }
                )
            audits.append(
                {
                    "date": day.isoformat(),
                    "scored": int(scored.size),
                    "players": {
                        m: int(f.ratings[a.name].player_ids.size)
                        for m, f, a in (("epm_v2", v2, CANDIDATE), ("epm_v1_replay", v1, V1))
                    },
                    "cold_proxy": v2.audit["cold_proxy"],
                    "solver": [
                        {k: s.get(k) for k in ("label", "rows", "iterations", "stop")}
                        for s in (*v2.solver, *v1.solver)
                    ],
                }
            )
            # Ratings for this origin are held. Only now may its outcomes enter history.
            universe.reveal(day, stop)
        files = {}
        for model in MODELS:
            path = stage / f"{model}.parquet"
            write_ratings(path, _concat(ratings[model]))
            files[path.name] = sha256_file(path)
        path = stage / "heads.parquet"
        write_heads(
            path,
            {k: np.asarray([h[k] for h in heads]) for k in heads[0]},
        )
        files[path.name] = sha256_file(path)
        index = {
            "schema_version": 1,
            "season": season,
            "freeze_sha256": FREEZE_SHA256,
            "addendum": addendum,
            "config_hashes": hashes,
            "origins": len(days),
            "first_origin": days[0].isoformat(),
            "last_origin": days[-1].isoformat(),
            "universe_rows": int(len(universe.rows.y)),
            "season_rows": int(len(universe.days)),
            "raw_prior": universe.raw_receipt,
            "silver": getattr(universe, "silver_receipt", None),
            "archive_parity": None
            if parity is None
            else {"origins_checked": parity.checked, "max_gap": parity.max_gap},
            "files": files,
            "audit": audits,
            "seconds": perf_counter() - started,
            "peak_rss_mib": _peak_memory_mib(),
        }
        write_json(stage / "index.json", index)
        stage.rename(output)
    return sha256_file(output / "index.json")


def combine(root: Path, output: Path) -> dict[str, Any]:
    """One canonical Parquet per model plus native heads, over all five seasons."""
    if output.exists():
        raise FileExistsError(output)
    seasons = {}
    for season in SEASONS:
        index = read_json(root / str(season) / "index.json")
        for name, digest in index["files"].items():
            checked_file(root / str(season) / name, digest)
        seasons[str(season)] = sha256_file(root / str(season) / "index.json")
    output.mkdir(mode=0o700, parents=True)
    files = {}
    with duckdb.connect() as db:
        for name in (*(f"{m}.parquet" for m in MODELS), "heads.parquet"):
            sources = [str(root / str(s) / name).replace("'", "''") for s in SEASONS]
            listing = ", ".join(f"'{s}'" for s in sources)
            order = (
                "model_id, season, as_of_date"
                if name == "heads.parquet"
                else "season, as_of_date, player_id"
            )
            db.execute(
                f"COPY (SELECT * FROM read_parquet([{listing}]) ORDER BY {order}) "
                f"TO '{str(output / name).replace(chr(39), chr(39) * 2)}' (FORMAT PARQUET)"
            )
            files[name] = sha256_file(output / name)
    index = {"schema_version": 1, "season_indexes": seasons, "files": files}
    write_json(output / "index.json", index)
    return index


# --- outer v1 parity gate (protocol §7 "Outer") ------------------------------------------------


def v1_gate(data: Path) -> dict[str, Any]:
    """The v2 fitting path at W2 (8000, 8000) on #129's rows reproduces #129's daily arrays."""
    from bil.models.impact_daily_reference import read_reference
    from bil.models.impact_daily_run import OUTER, REGISTRATION, REGISTRATION_PIN, _analysis

    registry = read_json(checked_file(REGISTRATION, REGISTRATION_PIN))
    started = perf_counter()
    gaps: dict[str, Any] = {}
    with TemporaryDirectory(prefix="epm-v1-gate-") as temp:
        reference = read_reference(data, Path(temp))
        analysis = _analysis(data, reference)
        rows = analysis.rows
        start = 0
        for view in reference.rows:
            stop_row = start + len(view.data["game_id"])
            if view.season not in OUTER:
                start = stop_row
                continue
            season = view.season
            spm, previous, current, _ = load_priors(data, registry, season, date(season + 1, 7, 1))
            days = view.data["game_date"].astype("datetime64[D]")
            worst, count = 0.0, 0
            for day64 in np.unique(days):
                cutoff = day64.item()
                local = np.flatnonzero(days == day64)
                scored = local + start
                if np.isfinite(rows.y[scored]).any():
                    raise ValueError("target outcomes reached the gate fitter")
                prepared = prepare(
                    analysis,
                    cutoff,
                    spm,
                    [r for r in previous if r.game_date < cutoff],
                    [r for r in current if r.game_date < cutoff],
                )
                fit = fit_history(analysis, prepared, V1.window, 8000.0, 8000.0, label="v1-gate")
                pred = predict_informed(analysis, prepared, fit, scored)["ei"]
                worst = max(worst, float(np.max(np.abs(pred - reference.daily[scored]))))
                count += int(scored.size)
                for role in ("regular", "playoffs"):
                    keep = (days == day64) & (view.data["season_type"] == role)
                    if keep.any():
                        points, _ = _scored_points(
                            _model_path(data, view), _subset(view, keep), cutoff, None, role
                        )
                        rows.y[start + np.flatnonzero(keep)] = points
            gaps[str(season)] = {"possessions": count, "max_abs_gap": worst}
            start = stop_row
    result = {
        "reference": "#129 daily possession arrays (issue-129-v1, via #218's reader)",
        "seasons": gaps,
        "passed": all(g["max_abs_gap"] == 0.0 for g in gaps.values()),
        "seconds": perf_counter() - started,
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("export")
    one.add_argument("data", type=Path)
    one.add_argument("output", type=Path)
    one.add_argument("--season", type=int, choices=SEASONS, required=True)
    both = sub.add_parser("combine")
    both.add_argument("root", type=Path)
    both.add_argument("output", type=Path)
    gate = sub.add_parser("v1-gate")
    gate.add_argument("data", type=Path)
    gate.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.command == "export":
        print(json.dumps({"index_sha256": export_season(args.data, args.output, args.season)}))
    elif args.command == "combine":
        print(json.dumps(combine(args.root, args.output)))
    else:
        check_freeze()
        if args.output.exists():
            raise FileExistsError(args.output)
        result = v1_gate(args.data)
        write_json(args.output, result)
        print(json.dumps(result))
        if not result["passed"]:
            raise SystemExit("outer v1 parity gate failed")


if __name__ == "__main__":
    main()
