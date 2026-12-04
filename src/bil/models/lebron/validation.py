"""Chronological LEBRON validation and ablations (#318, preregistered in spec §7).

**Phases.**
1. ``freeze`` (development only, before any 2023+ scoring). Fits each primary arm's daily
   margin head (a, b, σ) on 2021–22 and 2022–23 regular-season games, as DARKO's daily head
   does. It then writes the freeze record: every input manifest, the selected λ and half-life, the
   arms and the heads. The record must be committed before ``evaluate`` runs.
2. ``evaluate`` (refuses unless the freeze record is committed and matches). Daily as-of fits for
   every arm on 2023–24 and 2024–25 (``gold``, previously inspected) and 2025–26 (``silver``,
   development-exposed). Scored on exactly the possessions and games that DARKO's harness
   scores. DARKO DPM, frozen ``ei_daily``, ``team_daily`` and ``hca`` are re-run in process
   through ``bil.models.darko.validation`` with its capture hook.

**Arms.** For each configuration (``classic`` with a season window, ``2026`` with the decay
window), the primary arm is luck variant A with padding (ii). Each ablation changes one element:
luck B, C, N; padding (i), (iii), (iv); hard roles (a counterfactual #316 build); no box-prior
re-centering (``_raw``); the BPM-style team adjustment (``_team``); a zero prior; the other
window; and the box prior alone. λ is the frozen λ of the window used (season → classic,
decay → 2026) and target.

**Predictions (Original).** Possession: level + Σ_off O − Σ_def D, with each side centered on
the window's on-court exposure and the level the window's (decayed) mean of unadjusted points,
as in #317's half-life selection. No context or home-court term (S8 has no covariates). An
empty window (classic on opening day) uses the decayed 365-day mean of the 10 years before the
cutoff. A player with no rows and no prior is rated about 0 (league average) in possessions.
Team-game: the minutes-weighted total over projected minutes (``project_minutes``) × league
pace / 100, through the frozen head; there a player with no rows and no prior gets S1's
replacement level, −2.7.

No LEBRON value or EPM output is read or fit.

Usage:
    python -m bil.models.lebron.validation freeze
    python -m bil.models.lebron.validation evaluate --out data/processed/lebron-validation-v1 \\
        --summary docs/research/lebron-validation-v1.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.darko import validation as darko
from bil.models.expected_impact_outer import ADDENDUM
from bil.models.expected_impact_outer import parse_config as parse_addendum
from bil.models.lebron import rapm
from bil.models.lebron.luck import _quote, _sha256, _verified_tables, _verify, season_sources
from bil.models.rapm.multiseason import Design, build_matrix, paired_delta, verdict, week_clusters
from bil.models.refresh_cadence import _published_games
from bil.models.team_outcomes import (
    BoxIndex,
    Game,
    Snapshot,
    fit_calibration,
    metrics,
    normal_cdf,
    paired,
    project_minutes,
    team_net,
)

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

VERSION = "lebron-validation-issue-318-v1"
FREEZE = Path("docs/research/lebron-freeze.json")
RAPM_BUILD = Path("data/processed/lebron-rapm-v2")
RAPM_MANIFEST_SHA256 = "7ca98ee337d998f8b56c0e6fe8a8550f8cca555a1dd75a8b18920d196d7c2eb9"
HARD_BOX_BUILD = Path("data/processed/lebron-box-prior-hard-v1")
CALIBRATION_SEASONS = (2021, 2022)
PERIODS = {"outer_gold_2023_25": (2023, 2024), "silver_2025_26": (2025,)}
LABEL_LAMBDA = 0.05  # zero-prior single-season RAPM label for next-season prediction
LABEL_MIN_POSSESSIONS = 250.0
STABILITY_MIN_POSSESSIONS = 2000.0
FALLBACK_HALF_LIFE = 365.0
ZERO_LAMBDAS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
DEV_END = rapm.DEV_END
CONFIGS = rapm.CONFIGS
COMPARATORS = ("darko_dpm_daily", "ei_daily", "team_daily", "hca")
DARKO_ARCHIVE = Path("darko/m9_dpm_validation_v2.json")
DARKO_ARCHIVE_SHA256 = "b3cf2c9c3ff540d9ba0dbe3ea831dbeaf65aaed37132fdc13d856fa0c0829d65"
NEXT_SEASON_PAIRS = {
    # Development pairs predate 2023-07-01 but are in-sample for λ and half-life selection.
    "development": ((2020, 2021), (2021, 2022)),
    "evaluation": ((2022, 2023), (2023, 2024), (2024, 2025)),
}
PROVENANCE = {
    "outer_gold_2023_25": "gold 2023-25: previously inspected",
    "silver_2025_26": "silver 2025-26: development-exposed (ADR-0051)",
    "classic": "lebron-classic: external constants (boxPIPM, S7 X) fit on overlapping seasons; "
    "#315 classic role rules revised after a face-validity review that included 2023-26",
}
DEPENDENCIES = (
    "bil/models/lebron/validation.py",
    "bil/models/lebron/rapm.py",
    "bil/models/lebron/luck.py",
    "bil/models/darko/validation.py",
    "bil/models/darko/dpm.py",
    "bil/models/team_outcomes.py",
    "bil/models/rapm/multiseason.py",
    "bil/models/rapm/reference.py",
    "bil/models/expected_impact.py",
    "bil/models/expected_impact_outer.py",
    "bil/models/ei_2025_silver_replay.py",
    "bil/models/refresh_cadence.py",
    "bil/models/darko/kalman_skills.py",
    "bil/models/darko/aging.py",
    "bil/models/darko/run_skills_benchmark.py",
    "bil/models/spm.py",
    "bil/models/spm_build.py",
    "bil/models/rapm/baseline.py",
    "bil/features/box.py",
    "bil/features/box_build.py",
)


# --- Arms -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Arm:
    name: str
    config: str
    window: str  # "season" or "decay"
    off_target: str
    def_target: str
    prior: tuple[str, str, str] | None  # (build, offense column, defense column)
    box_only: bool = False


def _prior(build: str, config: str, var: str, suffix: str = "") -> tuple[str, str, str]:
    return (build, f"{config}_{var}_off{suffix}", f"{config}_{var}_def{suffix}")


def arms() -> list[Arm]:
    out: list[Arm] = []
    for c in CONFIGS:
        window = "season" if c == "classic" else "decay"
        other = "decay" if window == "season" else "season"
        ii = _prior("main", c, "ii")
        out += [
            Arm(f"{c}_A", c, window, "shooter", "team", ii),
            Arm(f"{c}_luck_B", c, window, "shooter", "shooter", ii),
            Arm(f"{c}_luck_C", c, window, "padded", "padded", ii),
            Arm(f"{c}_luck_N", c, window, "none", "none", ii),
            *(
                Arm(f"{c}_pad_{v}", c, window, "shooter", "team", _prior("main", c, v))
                for v in ("i", "iii", "iv")
            ),
            Arm(f"{c}_roles_hard", c, window, "shooter", "team", _prior("hard", c, "ii")),
            Arm(
                f"{c}_centering_off", c, window, "shooter", "team", _prior("main", c, "ii", "_raw")
            ),
            Arm(f"{c}_team_adjust", c, window, "shooter", "team", _prior("main", c, "ii", "_team")),
            Arm(f"{c}_zero_prior", c, window, "shooter", "team", None),
            Arm(f"{c}_window_{other}", c, other, "shooter", "team", ii),
            Arm(f"{c}_box_only", c, window, "shooter", "team", ii, box_only=True),
        ]
    return out


PRIMARY = ("classic_A", "2026_A")


# --- Rows with keys ---------------------------------------------------------------------------


@dataclass
class KeyedRows:
    rows: rapm.Rows
    game_id: NDArray[np.str_]
    seq: IntArray
    playoff: BoolArray


def load_keyed_rows(data_root: Path, digests: dict[str, str]) -> KeyedRows:
    """``rapm.load_rows`` with each row's game, possession sequence and season type."""
    luck = data_root.parent / rapm.LUCK_BUILD
    _verify(luck / "manifest.json", rapm.LUCK_MANIFEST_SHA256)
    receipts = {s["label"]: s for s in json.loads((luck / "manifest.json").read_bytes())["seasons"]}
    db = duckdb.connect()
    parts: list[dict[str, Any]] = []
    names = sorted({c for pair in rapm.TARGETS.values() for c in pair})
    for source in sorted(season_sources(), key=lambda s: s.year):
        tables = _verified_tables(source, data_root / "processed")
        path = luck / f"{source.label}.parquet"
        digests[str(rapm.LUCK_BUILD / path.name)] = _verify(
            path, receipts[source.label]["output_sha256"]
        )
        players = ", ".join(
            f"CAST(m.{side}_player_ids[{i}] AS BIGINT) AS {side[0]}{i}"
            for side in ("offense", "defense")
            for i in range(1, 6)
        )
        parts.append(
            db.execute(
                f"""
                SELECT m.game_id, m.possession_seq, m.game_date, m.season_start_year,
                  l.season_type, {players}, {", ".join(f"l.{c}" for c in names)}
                FROM read_parquet({_quote(str(tables["model_row"]))}) m
                JOIN read_parquet({_quote(str(path))}) l
                  USING (game_id, stream_revision, possession_seq)
                ORDER BY m.game_date, m.game_id, m.possession_seq
                """
            ).fetchnumpy()
        )
    data = {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}
    order = np.lexsort((data["game_id"].astype(str), data["game_date"].astype("datetime64[D]")))
    data = {k: v[order] for k, v in data.items()}
    epoch = date(1970, 1, 1).toordinal()
    day = data["game_date"].astype("datetime64[D]").astype(np.int64) + epoch
    offense = np.column_stack([data[f"o{i}"] for i in range(1, 6)]).astype(np.int64)
    defense = np.column_stack([data[f"d{i}"] for i in range(1, 6)]).astype(np.int64)
    y = {}
    for name, (season_col, asof_col) in rapm.TARGETS.items():
        y[f"{name}:season"] = 100.0 * data[season_col].astype(np.float64)
        y[f"{name}:asof"] = 100.0 * data[asof_col].astype(np.float64)
    return KeyedRows(
        rows=rapm.Rows(
            season=data["season_start_year"].astype(np.int64),
            day=day.astype(np.int64),
            y=y,
            design=build_matrix(offense, defense),
        ),
        game_id=data["game_id"].astype(str),
        seq=data["possession_seq"].astype(np.int64),
        playoff=data["season_type"].astype(str) == "playoffs",
    )


# --- Priors -----------------------------------------------------------------------------------


class Priors:
    """#316 box priors for any variant column: the latest non-missing as-of row of the season
    dated on or before the cutoff (pre-game), else the latest non-missing earlier-season
    descriptive value, else 0 and unknown. Padding (iv) is missing (NaN) on a player's first
    game of a season, so it falls back to the earlier value."""

    def __init__(self, build: Path, design: Design, columns: Sequence[str]) -> None:
        cols = ", ".join(f'"{c}"' for c in columns)
        db = duckdb.connect()
        desc = db.execute(
            f"SELECT season_start_year, player_id, {cols} "
            f"FROM read_parquet({_quote(str(build / 'descriptive.parquet'))}) ORDER BY 1, 2"
        ).fetchnumpy()
        asof = db.execute(
            f"SELECT season_start_year, player_id, game_date, {cols} "
            f"FROM read_parquet({_quote(str(build / 'asof.parquet'))}) "
            "ORDER BY game_date, game_id, player_id"
        ).fetchnumpy()
        pos = {int(p): i for i, p in enumerate(design.player_ids)}
        self.size = design.size
        self.desc_season = desc["season_start_year"].astype(np.int64)
        self.desc_pos = np.array([pos.get(int(p), -1) for p in desc["player_id"]], dtype=np.int64)
        self.desc = {c: desc[c].astype(np.float64) for c in columns}
        self.season = asof["season_start_year"].astype(np.int64)
        epoch = date(1970, 1, 1).toordinal()
        self.day = asof["game_date"].astype("datetime64[D]").astype(np.int64) + epoch
        self.pos = np.array([pos.get(int(p), -1) for p in asof["player_id"]], dtype=np.int64)
        self.values = {c: asof[c].astype(np.float64) for c in columns}
        self._base: dict[tuple[int, str], tuple[FloatArray, BoolArray]] = {}

    def _latest_descriptive(self, season: int, column: str) -> tuple[FloatArray, BoolArray]:
        key = (season, column)
        if key not in self._base:
            out = np.zeros(self.size)
            known = np.zeros(self.size, dtype=bool)
            values = self.desc[column]
            for s in sorted({int(v) for v in self.desc_season if v < season}):
                rows = np.flatnonzero(
                    (self.desc_season == s) & (self.desc_pos >= 0) & np.isfinite(values)
                )
                out[self.desc_pos[rows]] = values[rows]
                known[self.desc_pos[rows]] = True
            self._base[key] = (out, known)
        return self._base[key]

    def at(self, cutoff: int, season: int, column: str) -> tuple[FloatArray, BoolArray]:
        base, known = self._latest_descriptive(season, column)
        out, known = base.copy(), known.copy()
        values = self.values[column]
        rows = np.flatnonzero(
            (self.season == season) & (self.day <= cutoff) & (self.pos >= 0) & np.isfinite(values)
        )
        if rows.size:
            _, first = np.unique(self.pos[rows][::-1], return_index=True)
            last = rows[::-1][first]
            out[self.pos[last]] = values[last]
            known[self.pos[last]] = True
        return out, known


# --- Daily ratings ----------------------------------------------------------------------------


@dataclass
class Rating:
    offense: FloatArray  # centered, per design player
    defense: FloatArray
    level: float
    known: BoolArray


class Rater:
    """Every arm's as-of ratings at a cutoff, sharing fits across arms on the same date.

    λ is the frozen λ of the window used (season → classic, decay → 2026) and target; the
    zero-prior arms use λ selected the same way with a zero prior (``zero_lambdas``)."""

    def __init__(
        self,
        rows: rapm.Rows,
        priors: Mapping[str, Priors],
        lambdas: Mapping[str, Mapping[str, float]],
        half_life: float,
        zero_lambdas: Mapping[str, Mapping[str, float]] | None = None,
    ) -> None:
        self.rows = rows
        self.priors = priors
        self.lambdas = lambdas
        self.zero_lambdas = zero_lambdas or {}
        self.half_life = half_life
        self._key: tuple[int, int] = (-1, -1)
        self._fits: dict[tuple[Any, ...], rapm.WindowFit] = {}
        self._windows: dict[str, tuple[IntArray, FloatArray]] = {}
        self._prior: dict[tuple[Any, ...], tuple[FloatArray, FloatArray, BoolArray]] = {}

    def _reset(self, cutoff: int, season: int) -> None:
        if (cutoff, season) != self._key:
            self._key = (cutoff, season)
            self._fits, self._windows, self._prior = {}, {}, {}

    def window(self, kind: str, cutoff: int, season: int) -> tuple[IntArray, FloatArray]:
        self._reset(cutoff, season)
        if kind not in self._windows:
            if kind == "season":
                index = rapm.season_window(self.rows, season, cutoff)
                self._windows[kind] = (index, np.ones(index.size))
            else:
                self._windows[kind] = rapm.decay(self.rows, cutoff, self.half_life)
        return self._windows[kind]

    def prior(
        self, spec: tuple[str, str, str] | None, cutoff: int, season: int
    ) -> tuple[FloatArray, FloatArray, BoolArray]:
        self._reset(cutoff, season)
        size = self.rows.design.size
        if spec is None:
            return np.zeros(size), np.zeros(size), np.zeros(size, dtype=bool)
        if spec not in self._prior:
            build, off_col, def_col = spec
            po, known_o = self.priors[build].at(cutoff, season, off_col)
            pd, known_d = self.priors[build].at(cutoff, season, def_col)
            self._prior[spec] = (po, pd, known_o | known_d)
        return self._prior[spec]

    def level(self, index: IntArray, weights: FloatArray, cutoff: int) -> float:
        if index.size:
            return float(np.average(self.rows.y["none:asof"][index], weights=weights))
        back, w = rapm.decay(self.rows, cutoff, FALLBACK_HALF_LIFE)
        if back.size == 0:
            return float("nan")  # no history at all; never the case in scored periods
        return float(np.average(self.rows.y["none:asof"][back], weights=w))

    def lam(self, arm: Arm, target: str) -> float:
        config = "classic" if arm.window == "season" else "2026"
        table = self.zero_lambdas if arm.prior is None else self.lambdas
        return float(table[config][target])

    def rate(self, arm: Arm, cutoff: int, season: int) -> Rating:
        index, weights = self.window(arm.window, cutoff, season)
        po, pd, known = self.prior(arm.prior, cutoff, season)
        exposure = np.asarray(weights @ self.rows.design.on_court[index], dtype=np.float64).ravel()
        m = self.rows.design.size
        off_w, def_w = exposure[:m], exposure[m:]
        level = self.level(index, weights, cutoff)
        known = known | (off_w + def_w > 0)
        if arm.box_only or index.size == 0:
            return Rating(rapm.centered(po, off_w), rapm.centered(pd, def_w), level, known)
        fits = {}
        for target in {arm.off_target, arm.def_target}:
            key = (arm.window, target, arm.prior)
            if key not in self._fits:
                self._fits[key] = rapm.fit_window(
                    self.rows, index, weights, f"{target}:asof", po, pd, self.lam(arm, target)
                )
            fits[target] = self._fits[key]
        o = rapm.centered(fits[arm.off_target].offense, off_w)
        d = rapm.centered(fits[arm.def_target].defense, def_w)
        return Rating(o, d, level, known)


def possession_predictions(rows: rapm.Rows, index: IntArray, rating: Rating) -> FloatArray:
    return rapm.predict_rows(rows, index, rating.offense, rating.defense, rating.level)


def team_snapshot(design: Design, rating: Rating, as_of: date, label: str) -> Snapshot:
    total = rating.offense + rating.defense
    ids = np.asarray(design.player_ids, dtype=np.int64)
    return Snapshot(
        as_of=as_of,
        total={
            int(p): float(v) for p, v in zip(ids[rating.known], total[rating.known], strict=True)
        },
        cold=rapm.REPLACEMENT,
        snapshot_id=label,
    )


def raw_margin(index: BoxIndex, game: Game, snapshot: Snapshot, pace: float) -> float:
    assert game.home is not None and game.away is not None
    home = project_minutes(index, game.season, game.home, game.day)
    away = project_minutes(index, game.season, game.away, game.day)
    return (team_net(home.minutes, snapshot)[0] - team_net(away.minutes, snapshot)[0]) * pace / 100


# --- Context ----------------------------------------------------------------------------------


@dataclass
class Context:
    keyed: KeyedRows
    rater: Rater
    games: list[Game]
    index: BoxIndex
    pace: float
    ei_calib: dict[str, Any]
    inputs: dict[str, str]
    selection: dict[str, Any]
    rapm_dir: Path


def load_context(data_root: Path) -> Context:
    processed, raw = data_root / "processed", data_root / "raw"
    digests: dict[str, str] = {}
    keyed = load_keyed_rows(data_root, digests)
    rapm_dir = data_root.parent / RAPM_BUILD
    digests[str(RAPM_BUILD / "manifest.json")] = _verify(
        rapm_dir / "manifest.json", RAPM_MANIFEST_SHA256
    )
    manifest = json.loads((rapm_dir / "manifest.json").read_bytes())
    for name, digest in manifest["outputs_sha256"].items():
        _verify(rapm_dir / name, digest)
    selection = manifest["selection"]
    box_dir = data_root.parent / rapm.BOX_BUILD
    digests[str(rapm.BOX_BUILD / "manifest.json")] = _verify(
        box_dir / "manifest.json", rapm.BOX_MANIFEST_SHA256
    )
    hard_dir = data_root.parent / HARD_BOX_BUILD
    hard_manifest = json.loads((hard_dir / "manifest.json").read_bytes())
    if not hard_manifest["constants"].get("hard_roles"):
        raise ValueError(f"{hard_dir} is not a hard-role build")
    digests[str(HARD_BOX_BUILD / "manifest.json")] = _sha256(hard_dir / "manifest.json")
    for build, rel, man in (
        (box_dir, rapm.BOX_BUILD, None),
        (hard_dir, HARD_BOX_BUILD, hard_manifest),
    ):
        outputs = (man or json.loads((build / "manifest.json").read_bytes()))["outputs_sha256"]
        for name in ("descriptive.parquet", "asof.parquet"):
            digests[str(rel / name)] = _verify(build / name, outputs[name])
    columns = sorted({c for a in arms() if a.prior and a.prior[0] == "main" for c in a.prior[1:]})
    hard_columns = sorted(
        {c for a in arms() if a.prior and a.prior[0] == "hard" for c in a.prior[1:]}
    )
    design = keyed.rows.design
    priors = {
        "main": Priors(box_dir, design, columns),
        "hard": Priors(hard_dir, design, hard_columns),
    }
    rater = Rater(
        keyed.rows, priors, selection["lambdas"], float(selection["half_life"]["half_life_days"])
    )
    addendum = parse_addendum(ADDENDUM.read_text(encoding="utf-8"))
    team_results, _ = _published_games(processed)
    logs, games = darko._load_all_logs_and_games(raw, addendum)
    return Context(
        keyed=keyed,
        rater=rater,
        games=games,
        index=BoxIndex.build(logs),
        pace=float(team_results["pace"]),
        ei_calib=team_results["calibration"],
        inputs=dict(sorted(digests.items())),
        selection=selection,
        rapm_dir=rapm_dir,
    )


def _scorable(games: Sequence[Game], seasons: Sequence[int]) -> list[Game]:
    return sorted(
        (
            g
            for g in games
            if g.season in seasons
            and not g.playoff
            and g.home is not None
            and g.away is not None
            and g.margin is not None
        ),
        key=lambda g: (g.day, g.game_id),
    )


def dependency_hashes() -> dict[str, str]:
    """Code the frozen evaluation depends on; ``evaluate`` refuses if any changed."""
    root = Path(__file__).resolve().parents[3]
    return {name: _sha256(root / name) for name in DEPENDENCIES}


# --- Freeze (development only) ----------------------------------------------------------------


def select_zero_lambda(ctx: Context) -> dict[str, Any]:
    """λ for the zero-prior arms, selected exactly as #317 selects λ (forward-chaining 30-day
    forecasts before 2023-07-01) but with a zero prior: per window and luck-A target."""
    rows = ctx.keyed.rows
    seasons = {
        "classic": sorted({int(s) for s in rows.season if date(int(s) + 1, 7, 1) <= DEV_END})[1:],
        "2026": list(rapm.HALF_LIFE_SEASONS),
    }
    half_life = float(ctx.selection["half_life"]["half_life_days"])
    zero = np.zeros(rows.design.size)
    out: dict[str, Any] = {}
    for config, chosen in seasons.items():
        sse = {t: {lam: 0.0 for lam in ZERO_LAMBDAS} for t in ("shooter", "team")}
        count = 0
        for season, cutoff, hold in rapm.forecast_sets(rows, chosen):
            if config == "classic":
                index = rapm.season_window(rows, season, cutoff)
                weights = np.ones(index.size)
            else:
                index, weights = rapm.decay(rows, cutoff, half_life)
            if index.size == 0:
                continue
            count += hold.size
            for target in sse:
                key = f"{target}:asof"
                for lam in ZERO_LAMBDAS:
                    fit = rapm.fit_window(rows, index, weights, key, zero, zero, lam)
                    pred = rapm.predict_rows(rows, hold, fit.offense, fit.defense, fit.intercept)
                    sse[target][lam] += float(((rows.y[key][hold] - pred) ** 2).sum())
        out[config] = {"possessions": count, "seasons": chosen}
        for target, by_lam in sse.items():
            best = min(ZERO_LAMBDAS, key=lambda lam: by_lam[lam])
            out[config][target] = {
                "mse": {f"{lam:g}": round(v / count, 3) for lam, v in by_lam.items()},
                "lambda": best,
                "at_grid_edge": best in (ZERO_LAMBDAS[0], ZERO_LAMBDAS[-1]),
            }
    return out


def development_metrics(ctx: Context) -> dict[str, Any]:
    """Primary arms on 2021–23 (development): daily margin heads on regular-season games, as
    DARKO's daily head, and regular-season possession MSE. All rows predate 2023-07-01."""
    primary = [a for a in arms() if a.name in PRIMARY]
    rows, keyed = ctx.keyed.rows, ctx.keyed
    games = _scorable(ctx.games, CALIBRATION_SEASONS)
    if max(g.day for g in games) >= DEV_END:
        raise ValueError("calibration games must end before 2023-07-01")
    scored = np.flatnonzero(np.isin(rows.season, CALIBRATION_SEASONS) & ~keyed.playoff)
    if int(np.max(rows.day[scored])) >= DEV_END.toordinal():
        raise ValueError("development possessions must end before 2023-07-01")
    days = rows.day[scored]
    pred = {a.name: np.full(scored.size, np.nan) for a in primary}
    raw: dict[str, list[float]] = {a.name: [] for a in primary}
    by_day: dict[int, list[Game]] = {}
    for g in games:
        by_day.setdefault(g.day.toordinal(), []).append(g)
    season_of = {int(d): int(s) for d, s in zip(days, rows.season[scored], strict=True)}
    season_of.update({d: gs[0].season for d, gs in by_day.items()})
    for cutoff in sorted(season_of):
        at = np.flatnonzero(days == cutoff)
        for a in primary:
            rating = ctx.rater.rate(a, cutoff, season_of[cutoff])
            if at.size:
                pred[a.name][at] = possession_predictions(rows, scored[at], rating)
            if cutoff in by_day:
                snap = team_snapshot(rows.design, rating, date.fromordinal(cutoff), a.name)
                raw[a.name] += [raw_margin(ctx.index, g, snap, ctx.pace) for g in by_day[cutoff]]
    ordered = [g for d in sorted(by_day) for g in by_day[d]]
    margin = np.asarray([g.margin for g in ordered], dtype=np.float64)
    y = rows.y["none:asof"][scored]
    return {
        "provenance": "development (before 2023-07-01); classic uses external constants "
        "(boxPIPM, S7 X) fit on overlapping seasons",
        "games": len(ordered),
        "seasons": list(CALIBRATION_SEASONS),
        "heads": {k: fit_calibration(np.asarray(v), margin) for k, v in raw.items()},
        "possessions": int(scored.size),
        "possession_mse": {k: round(float(np.mean((y - v) ** 2)), 4) for k, v in pred.items()},
    }


def crosscheck(ctx: Context, seasons: Sequence[int]) -> dict[str, Any]:
    """The runner's primary-arm ratings against #317's published as-of rows (development
    seasons only): every 10th date, every player rated that date."""
    lookup = {a.name: a for a in arms()}
    pos = {int(p): i for i, p in enumerate(ctx.keyed.rows.design.player_ids)}
    worst = {name: 0.0 for name in PRIMARY}
    checked = 0
    db = duckdb.connect()
    for season in seasons:
        path = ctx.rapm_dir / f"asof-{season}-{str(season + 1)[2:]}.parquet"
        data = db.execute(
            'SELECT game_date, player_id, classic_A_off, classic_A_def, "2026_A_off", '
            f'"2026_A_def" FROM read_parquet({_quote(str(path))}) ORDER BY game_date, player_id'
        ).fetchnumpy()
        epoch = date(1970, 1, 1).toordinal()
        days = data["game_date"].astype("datetime64[D]").astype(np.int64) + epoch
        for cutoff in np.unique(days)[::10].tolist():
            at = np.flatnonzero(days == cutoff)
            idx = np.array([pos[int(p)] for p in data["player_id"][at]])
            for name in PRIMARY:
                rating = ctx.rater.rate(lookup[name], int(cutoff), season)
                cfg = lookup[name].config
                diff = max(
                    float(np.abs(rating.offense[idx] - data[f"{cfg}_A_off"][at]).max()),
                    float(np.abs(rating.defense[idx] - data[f"{cfg}_A_def"][at]).max()),
                )
                worst[name] = max(worst[name], diff)
            checked += at.size
    if max(worst.values()) > 1e-6:
        raise ValueError(f"runner ratings differ from the published as-of rows: {worst}")
    return {"player_games": checked, "max_abs_difference": worst}


def _arm_table() -> list[dict[str, Any]]:
    return [
        {
            "name": a.name,
            "config": a.config,
            "window": a.window,
            "offense_target": a.off_target,
            "defense_target": a.def_target,
            "prior": list(a.prior) if a.prior else None,
            "box_only": a.box_only,
        }
        for a in arms()
    ]


def _constants() -> dict[str, Any]:
    return {
        "label_lambda": LABEL_LAMBDA,
        "label_min_possessions": LABEL_MIN_POSSESSIONS,
        "stability_min_possessions": STABILITY_MIN_POSSESSIONS,
        "fallback_half_life": FALLBACK_HALF_LIFE,
        "cold_rating": rapm.REPLACEMENT,
        "zero_lambdas_grid": list(ZERO_LAMBDAS),
        "periods": {k: list(v) for k, v in PERIODS.items()},
        "next_season_pairs": {k: [list(p) for p in v] for k, v in NEXT_SEASON_PAIRS.items()},
        "provenance": PROVENANCE,
    }


def _head_commit() -> str:
    dirty = subprocess.run(
        ["git", "status", "--porcelain", "--", "src"], capture_output=True, text=True, check=True
    ).stdout
    if dirty.strip():
        raise RuntimeError("freeze from a clean src/ tree, so the frozen code has a commit")
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()


def freeze_record(data_root: Path) -> dict[str, Any]:
    commit = _head_commit()
    ctx = load_context(data_root)
    check = crosscheck(ctx, CALIBRATION_SEASONS)
    zero = select_zero_lambda(ctx)
    ctx.rater.zero_lambdas = {
        c: {t: zero[c][t]["lambda"] for t in ("shooter", "team")} for c in zero
    }
    development = development_metrics(ctx)
    return {
        "version": VERSION,
        "code_commit": commit,
        "code_sha256": dependency_hashes(),
        "inputs_sha256": ctx.inputs,
        "selection": {
            "lambdas": ctx.selection["lambdas"],
            "half_life_days": ctx.selection["half_life"]["half_life_days"],
            "zero_prior_lambdas": ctx.rater.zero_lambdas,
            "zero_prior_selection": zero,
        },
        "arms": _arm_table(),
        "primary": list(PRIMARY),
        "calibration": development,
        "crosscheck_vs_published_asof": check,
        "development_checks": {
            "next_season_rapm": next_season(ctx, NEXT_SEASON_PAIRS["development"]),
            "stability": stability(ctx.rapm_dir, last_season=DEV_END.year - 1),
        },
        "constants": _constants(),
    }


def _committed(path: Path) -> bool:
    tracked = subprocess.run(
        ["git", "ls-files", "--error-unmatch", str(path)], capture_output=True, check=False
    )
    clean = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", str(path)], check=False)
    return tracked.returncode == 0 and clean.returncode == 0


def check_freeze(frozen: Mapping[str, Any], ctx: Context | None = None) -> None:
    """Refuse to evaluate if anything the freeze fixed has changed. Without a context, only
    the checks that need no data (run first, to fail fast)."""
    checks: dict[str, tuple[Any, Any]] = {
        "version": (frozen["version"], VERSION),
        "code": (frozen["code_sha256"], dependency_hashes()),
        "arms": (frozen["arms"], _arm_table()),
        "constants": (frozen["constants"], json.loads(json.dumps(_constants()))),
    }
    if ctx is not None:
        checks["inputs"] = (frozen["inputs_sha256"], ctx.inputs)
        checks["lambdas"] = (frozen["selection"]["lambdas"], ctx.selection["lambdas"])
        checks["half_life"] = (
            frozen["selection"]["half_life_days"],
            ctx.selection["half_life"]["half_life_days"],
        )
    changed = [name for name, (a, b) in checks.items() if a != b]
    if changed:
        raise ValueError(f"the evaluation differs from the freeze record: {changed}")


# --- Evaluate ---------------------------------------------------------------------------------


def _keys(game_id: Any, seq: Any) -> list[tuple[str, int]]:
    return [(str(g), int(s)) for g, s in zip(game_id, seq, strict=True)]


def evaluate_period(
    ctx: Context,
    label: str,
    seasons: Sequence[int],
    comparator: Mapping[str, Any],
    heads: Mapping[str, Mapping[str, float]],
) -> dict[str, Any]:
    started = time.perf_counter()
    rows, keyed = ctx.keyed.rows, ctx.keyed
    # Match DARKO's scored possessions exactly.
    candidates = np.flatnonzero(np.isin(rows.season, seasons))
    position = {
        k: int(i)
        for i, k in zip(
            candidates, _keys(keyed.game_id[candidates], keyed.seq[candidates]), strict=True
        )
    }
    wanted = _keys(comparator["game_id"], comparator["possession_seq"])
    missing = [k for k in wanted if k not in position]
    if missing:
        raise ValueError(f"{label}: {len(missing)} scored possessions are absent from LEBRON rows")
    scored = np.asarray([position[k] for k in wanted], dtype=np.int64)
    del position
    if np.any(keyed.playoff[scored]):
        raise ValueError(f"{label}: a scored possession is a playoff possession")
    y = rows.y["none:asof"][scored]
    if not np.allclose(y, comparator["y"], atol=1e-9):
        raise ValueError(f"{label}: unadjusted points differ from DARKO's rows")
    all_arms = arms()
    pred = {a.name: np.full(scored.size, np.nan) for a in all_arms}
    days = rows.day[scored]
    by_day = {int(d): np.flatnonzero(days == d) for d in np.unique(days).tolist()}
    season_of = {int(d): int(s) for d, s in zip(days, rows.season[scored], strict=True)}
    games_by_id = {g.game_id: g for g in ctx.games}
    games = [games_by_id[g] for g in comparator["games"]]
    raw = {name: np.full(len(games), np.nan) for name in PRIMARY}
    game_pos: dict[int, list[int]] = {}
    for i, g in enumerate(games):
        game_pos.setdefault(g.day.toordinal(), []).append(i)
        season_of.setdefault(g.day.toordinal(), g.season)
    for cutoff in sorted(season_of):
        season = season_of[cutoff]
        for arm in all_arms:
            rating = ctx.rater.rate(arm, cutoff, season)
            if cutoff in by_day:
                at = by_day[cutoff]
                pred[arm.name][at] = possession_predictions(rows, scored[at], rating)
            if arm.name in PRIMARY and cutoff in game_pos:
                snap = team_snapshot(rows.design, rating, date.fromordinal(cutoff), arm.name)
                for i in game_pos[cutoff]:
                    raw[arm.name][i] = raw_margin(ctx.index, games[i], snap, ctx.pace)
    for name, values in [*pred.items(), *raw.items()]:
        if not np.all(np.isfinite(values)):
            raise ValueError(f"{label}: {name} has unscored rows")
    games_cluster = np.unique(keyed.game_id[scored], return_inverse=True)[1].astype(np.int64)
    clusters = {"game": games_cluster}
    comp_pred = {k: np.asarray(v) for k, v in comparator["pred"].items()}

    def delta(model: FloatArray, other: FloatArray) -> dict[str, Any]:
        out = paired_delta(y, model, other, clusters)
        out["verdict"] = verdict(out)
        return out

    possession: dict[str, Any] = {
        "possessions": int(scored.size),
        "games": int(np.unique(games_cluster).size),
        "mse": {
            **{k: round(float(np.mean((y - v) ** 2)), 4) for k, v in pred.items()},
            **{k: round(float(np.mean((y - v) ** 2)), 4) for k, v in comp_pred.items()},
        },
        "primary_vs_comparators": {
            f"{p}_minus_{c}": delta(pred[p], comp_pred[c])
            for p in PRIMARY
            for c in ("ei_daily", "darko_dpm_daily", "darko_box_dpm")
        },
        "classic_A_minus_2026_A_descriptive_not_ranked": delta(pred["classic_A"], pred["2026_A"]),
        "ablations": {
            a.name: delta(pred[a.name], pred[f"{a.config}_A"])
            for a in all_arms
            if a.name not in PRIMARY
        },
    }
    margin = np.asarray(comparator["margin"], dtype=np.float64)
    if not np.allclose(margin, [g.margin for g in games]):
        raise ValueError(f"{label}: game margins differ from DARKO's")
    weeks = week_clusters(np.asarray([g.day.toordinal() for g in games], dtype=np.int64))
    game_clusters = {"game": np.arange(len(games), dtype=np.int64), "week": weeks}
    calibrated: dict[str, tuple[FloatArray, FloatArray]] = {}
    for name in PRIMARY:
        for head_name, head in (("own", heads[name]), ("ei39", ctx.ei_calib["ei"])):
            m_hat = float(head["a"]) + float(head["b"]) * raw[name]
            calibrated[f"{name}:{head_name}"] = (m_hat, normal_cdf(m_hat / float(head["sigma"])))
    for name in COMPARATORS:
        m, p = comparator["calibrated"][name]
        calibrated[name] = (np.asarray(m, dtype=np.float64), np.asarray(p, dtype=np.float64))
    contrasts = {
        f"{p}:{h}_vs_{c}": paired(margin, calibrated[f"{p}:{h}"], calibrated[c], game_clusters)
        for p in PRIMARY
        for h in ("own", "ei39")
        for c in COMPARATORS
    }
    contrasts["classic_A_vs_2026_A_descriptive_not_ranked"] = paired(
        margin, calibrated["classic_A:own"], calibrated["2026_A:own"], game_clusters
    )
    return {
        "label": label,
        "provenance": PROVENANCE[label],
        "seasons": list(seasons),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "possession": possession,
        "team": {
            "games": len(games),
            "weeks": int(np.unique(weeks).size),
            "arms": {k: metrics(margin, *v) for k, v in calibrated.items()},
            "contrasts": contrasts,
        },
    }


def zero_prior_label(
    rows: rapm.Rows, season: int
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:
    """Independent single-season RAPM label (regular season and playoffs): zero prior,
    unadjusted points, frozen λ, centered on the season's possessions."""
    index = rapm.season_window(rows, season)
    zero = np.zeros(rows.design.size)
    fit = rapm.fit_window(rows, index, np.ones(index.size), "none:season", zero, zero, LABEL_LAMBDA)
    o = rapm.centered(fit.offense, fit.off_weight)
    d = rapm.centered(fit.defense, fit.def_weight)
    return o, d, fit.off_weight, fit.def_weight


def next_season(ctx: Context, pairs: Sequence[Sequence[int]]) -> dict[str, Any]:
    """Season-end ratings for season s against season s+1's independent label, for players
    rated at the end of s (rows or a box prior) with 250+ label possessions per side."""
    rows = ctx.keyed.rows
    names = [*PRIMARY, "classic_box_only", "2026_box_only", "classic_zero_prior", "2026_zero_prior"]
    lookup = {a.name: a for a in arms()}
    out: dict[str, Any] = {}
    for s, nxt in pairs:
        end = int(rows.day[rows.season == s].max()) + 1
        lo, ld, wo, wd = zero_prior_label(rows, nxt)
        eligible = (wo >= LABEL_MIN_POSSESSIONS) & (wd >= LABEL_MIN_POSSESSIONS)
        ratings = {name: ctx.rater.rate(lookup[name], end, s) for name in names}
        keep = eligible & ratings[PRIMARY[0]].known & ratings[PRIMARY[1]].known
        entry: dict[str, Any] = {
            "players": int(keep.sum()),
            "unrated": int((eligible & ~keep).sum()),
        }
        weight = (wo + wd)[keep]
        truth = (lo + ld)[keep]
        for name, rating in ratings.items():
            pred = (rating.offense + rating.defense)[keep]
            entry[name] = {
                "r_total": round(float(np.corrcoef(pred, truth)[0, 1]), 4),
                "r_offense": round(float(np.corrcoef(rating.offense[keep], lo[keep])[0, 1]), 4),
                "r_defense": round(float(np.corrcoef(rating.defense[keep], ld[keep])[0, 1]), 4),
                "weighted_rmse_total": round(
                    float(np.sqrt(np.average((pred - truth) ** 2, weights=weight))), 4
                ),
            }
        out[f"{s}->{nxt}"] = entry
    return out


def stability(
    build: Path, first_season: int | None = None, last_season: int | None = None
) -> dict[str, Any]:
    """Year-to-year correlation of published totals, descriptive vs as-of season-end clocks,
    for consecutive season pairs (a, a+1) with both seasons within the bounds. Players with
    2,000+ possessions in both seasons."""
    db = duckdb.connect()
    desc = f"read_parquet({_quote(str(build / 'descriptive.parquet'))})"
    asof = f"read_parquet({_quote(str(build / 'asof-*.parquet'))})"
    db.execute(
        f"""
        CREATE TEMP TABLE last AS SELECT * EXCLUDE (rk) FROM (
          SELECT *, row_number() OVER (PARTITION BY season_start_year, player_id
            ORDER BY game_date DESC, game_id DESC) rk FROM {asof}) WHERE rk = 1
        """
    )
    query = "SELECT DISTINCT season_start_year FROM last ORDER BY 1"
    seasons = [int(r[0]) for r in db.execute(query).fetchall()]
    out: dict[str, Any] = {}
    for a, b in zip(seasons, seasons[1:], strict=False):
        if b != a + 1:
            continue
        if (first_season is not None and a < first_season) or (
            last_season is not None and b > last_season
        ):
            continue
        entry: dict[str, Any] = {}
        for clock, table in (("descriptive", desc), ("asof_season_end", "last")):
            for col in ("classic_A_total", "2026_A_total", "classic_N_total", "2026_N_total"):
                r = db.execute(
                    f"""
                    SELECT corr(x."{col}", z."{col}"), count(*) FROM {table} x
                    JOIN {table} z ON z.player_id = x.player_id
                      AND z.season_start_year = x.season_start_year + 1
                    JOIN {desc} p ON p.player_id = x.player_id
                      AND p.season_start_year = x.season_start_year
                    JOIN {desc} q ON q.player_id = z.player_id
                      AND q.season_start_year = z.season_start_year
                    WHERE x.season_start_year = {a}
                      AND p.poss_off + p.poss_def >= {STABILITY_MIN_POSSESSIONS}
                      AND q.poss_off + q.poss_def >= {STABILITY_MIN_POSSESSIONS}
                    """
                ).fetchone()
                assert r is not None
                entry[f"{clock}:{col}"] = None if r[0] is None else round(float(r[0]), 4)
                entry[f"{clock}:players"] = int(r[1])
        out[f"{a}->{b}"] = entry
    return out


def evaluate(data_root: Path, out: Path) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each run uses a new output directory")
    if not FREEZE.exists() or not _committed(FREEZE):
        raise RuntimeError("commit the freeze record before scoring 2023+ data")
    frozen = json.loads(FREEZE.read_text())
    check_freeze(frozen)
    archive = data_root / "processed" / DARKO_ARCHIVE
    _verify(archive, DARKO_ARCHIVE_SHA256)
    started = time.perf_counter()
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True, exist_ok=True)
    stamp = staging / "freeze_sha256"
    freeze_digest = sha256(FREEZE.read_bytes()).hexdigest()
    if stamp.exists() and stamp.read_text() != freeze_digest:
        raise RuntimeError(f"{staging} was started under another freeze record")
    stamp.write_text(freeze_digest)
    # DARKO first (comparators and the matched scoring set), then LEBRON, to limit peak memory.
    capture: dict[str, Any] = {}
    with TemporaryDirectory(prefix=".lebron-val-", dir=out.parent) as sandbox:
        darko_results = darko.run_validation(
            data_root / "raw", data_root / "processed", Path(sandbox) / "darko.json", capture
        )
    archived = json.loads(archive.read_text())
    for label in PERIODS:
        for part in (("possessions", "mse"), ("regular_season", "arms")):
            if darko_results[label][part[0]][part[1]] != archived[label][part[0]][part[1]]:
                raise ValueError(f"{label}: DARKO's rerun {part} differs from {DARKO_ARCHIVE}")
    ctx = load_context(data_root)
    check_freeze(frozen, ctx)
    ctx.rater.zero_lambdas = frozen["selection"]["zero_prior_lambdas"]
    heads = frozen["calibration"]["heads"]
    periods = {}
    for label, seasons in PERIODS.items():
        path = staging / f"{label}.json"
        if path.exists():
            periods[label] = json.loads(path.read_text())
            continue
        periods[label] = evaluate_period(ctx, label, seasons, capture[label], heads)
        path.write_text(json.dumps(periods[label], indent=2, sort_keys=True) + "\n")
    results = {
        "version": VERSION,
        "code_sha256": dependency_hashes(),
        "freeze_sha256": sha256(FREEZE.read_bytes()).hexdigest(),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "darko_rerun_matches_archive": {"sha256": DARKO_ARCHIVE_SHA256, "checked": True},
        "periods": periods,
        "next_season_rapm": next_season(ctx, NEXT_SEASON_PAIRS["evaluation"]),
        "stability": stability(ctx.rapm_dir, first_season=DEV_END.year - 1),
    }
    (staging / "results.json").write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    f = sub.add_parser("freeze")
    f.add_argument("--data-root", type=Path, default=Path("data"))
    e = sub.add_parser("evaluate")
    e.add_argument("--data-root", type=Path, default=Path("data"))
    e.add_argument("--out", type=Path, required=True)
    e.add_argument("--summary", type=Path)
    args = parser.parse_args()
    if args.command == "freeze":
        record = freeze_record(args.data_root)
        FREEZE.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    else:
        results = evaluate(args.data_root, args.out)
        if args.summary:
            args.summary.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
