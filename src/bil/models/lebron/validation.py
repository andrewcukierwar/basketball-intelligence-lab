"""Chronological LEBRON v2 validation and ablations (#392; #318's design, spec §7).

**Phases.**
1. ``freeze`` (development only, before any 2023+ scoring). Refuses unless the ``lebron-rapm-v3``
   build's development gate passed (v2 beats v1 on development folds; ``rapm.select``). Fits
   each headed arm's daily margin head (a, b, σ) on 2021–22 and 2022–23 regular-season games,
   as DARKO's daily head does, and checks the runner against the build's published as-of rows.
   It then writes the freeze record: every input manifest, the selected α, levels and
   zero-prior α, the arms and the heads. The record must be committed before ``evaluate`` runs.
2. ``evaluate`` (refuses unless the freeze record is committed and matches). Daily as-of fits for
   every arm on 2023–24 and 2024–25 (``gold``, previously inspected) and 2025–26 (``silver``,
   development-exposed). Scored on exactly the possessions and games that DARKO's harness
   scores. DARKO DPM, frozen ``ei_daily``, ``team_daily`` and ``hca`` are re-run in process
   through ``bil.models.darko.validation`` with its capture hook. Then the early-season health
   check on the build's outer as-of rows.

**Arms.** For each configuration (``classic`` with a season window, ``2026`` with the decay
window), the primary arm ``<c>_A`` is v2: luck variant A (model-row p̂ offense, team defense),
padding (ii), the selected fixed α and the recent level. ``<c>_v1`` is v1's primary arm (box-log
p̂, α = λ·Σw/2 with #317's λ, window level), refit here so v1 → v2 differences are paired.
Three arms undo one v2 change each (``_scaled_penalty``, ``_window_level``, ``_box_phat``).
#318's ablations change one element of v2: luck B, C, N; padding (i), (iii), (iv); hard roles;
no box-prior re-centering (``_raw``); the BPM-style team adjustment (``_team``); a zero prior
(its own fixed α); the other window (with that window's α and level); the box prior alone.

**Predictions (Original).** Possession: level + Σ_off O − Σ_def D, with each side centered on
the window's on-court exposure. No context or home-court term (S8 has no covariates). A player
with no rows and no prior is rated about 0 (league average) in possessions. Team-game: the
minutes-weighted total over projected minutes (``project_minutes``) × league pace / 100,
through the frozen head; there a player with no rows and no prior gets S1's replacement
level, −2.7.

No LEBRON value or EPM output is read or fit.

Usage:
    python -m bil.models.lebron.validation freeze
    python -m bil.models.lebron.validation evaluate --out data/processed/lebron-validation-v2 \\
        --summary docs/research/lebron-validation-v2.json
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
from bil.models.lebron.luck import _quote, _sha256, _verify
from bil.models.lebron.rapm import CONFIG_OF, BoxPriors, KeyedRows
from bil.models.rapm.multiseason import Design, paired_delta, verdict, week_clusters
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

VERSION = "lebron-validation-issue-392-v2"
FREEZE = Path("docs/research/lebron-freeze-v2.json")
RAPM_BUILD = Path("data/processed/lebron-rapm-v3")
RAPM_MANIFEST_SHA256 = "c8f7217241b3d032d61d1d4d762bf3bf994e3d7a6361bfbcbe1f962eb2f44dbb"
HARD_BOX_BUILD = Path("data/processed/lebron-box-prior-hard-v1")
# v1 (#318) records, read for the v1 -> v2 report only: the v1 arms are refit here.
V1_FREEZE = Path("docs/research/lebron-freeze.json")
V1_RESULTS = Path("docs/research/lebron-validation-v1.json")
HEALTH_DAYS = (1, 2, 3, 4, 5, 6, 7)
HEALTH_RMS_DAYS = (3, 14, 150)
HEALTH_MAX_ABS = 2.0
CALIBRATION_SEASONS = (2021, 2022)
PERIODS = {"outer_gold_2023_25": (2023, 2024), "silver_2025_26": (2025,)}
LABEL_LAMBDA = 0.05  # v1's label: zero-prior single-season RAPM, α = λ·n/2 (kept for parity)
LABEL_MIN_POSSESSIONS = 250.0
STABILITY_MIN_POSSESSIONS = 2000.0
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
    "silver_2025_26": "silver 2025-26: development-exposed (ADR-0051); v1's results on it were "
    "seen before v2 was specified (#392)",
    "classic": "lebron-classic: external constants (boxPIPM, S7 X) fit on overlapping seasons; "
    "#315 classic role rules revised after a face-validity review that included 2023-26",
    "v2": "v2's changes (#381, #382) were chosen on development folds, but were proposed after "
    "v1's 2023-26 results were seen (#318); gold and silver are not untouched for v2",
}
DEPENDENCIES = (
    "bil/models/lebron/validation.py",
    "bil/models/lebron/rapm.py",
    "bil/models/lebron/luck.py",
    "bil/models/lebron/roles.py",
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
    penalty: str = "v2"  # "v2": the window's selected fixed α; "v1": α = λ·Σw/2 (#317 λ)
    level: str = "v2"  # "v2": the window's selected recent level; "v1": the window mean


def _prior(build: str, config: str, var: str, suffix: str = "") -> tuple[str, str, str]:
    return (build, f"{config}_{var}_off{suffix}", f"{config}_{var}_def{suffix}")


def arms() -> list[Arm]:
    out: list[Arm] = []
    for c in CONFIGS:
        window = rapm.WINDOW_OF[c]
        other = "decay" if window == "season" else "season"
        ii = _prior("main", c, "ii")
        a = ("modelrow", "team")
        out += [
            Arm(f"{c}_A", c, window, *a, ii),
            Arm(f"{c}_v1", c, window, "shooter", "team", ii, penalty="v1", level="v1"),
            Arm(f"{c}_scaled_penalty", c, window, *a, ii, penalty="v1"),
            Arm(f"{c}_window_level", c, window, *a, ii, level="v1"),
            Arm(f"{c}_box_phat", c, window, "shooter", "team", ii),
            Arm(f"{c}_luck_B", c, window, "modelrow", "modelrow", ii),
            Arm(f"{c}_luck_C", c, window, "padded", "padded", ii),
            Arm(f"{c}_luck_N", c, window, "none", "none", ii),
            *(Arm(f"{c}_pad_{v}", c, window, *a, _prior("main", c, v)) for v in ("i", "iii", "iv")),
            Arm(f"{c}_roles_hard", c, window, *a, _prior("hard", c, "ii")),
            Arm(f"{c}_centering_off", c, window, *a, _prior("main", c, "ii", "_raw")),
            Arm(f"{c}_team_adjust", c, window, *a, _prior("main", c, "ii", "_team")),
            Arm(f"{c}_zero_prior", c, window, *a, None),
            Arm(f"{c}_window_{other}", c, other, *a, ii),
            Arm(f"{c}_box_only", c, window, *a, ii, box_only=True),
        ]
    return out


PRIMARY = ("classic_A", "2026_A")
V1_ARMS = ("classic_v1", "2026_v1")
HEADED = (*PRIMARY, *V1_ARMS)  # arms with a team-game head
# v2 minus the arm without one v2 change (and minus v1 as a whole).
CHANGES = {"v1": "v1", "fixed_alpha": "scaled_penalty", "recent_level": "window_level"}
CHANGES["modelrow_phat"] = "box_phat"


# --- Daily ratings ----------------------------------------------------------------------------


@dataclass
class Rating:
    offense: FloatArray  # centered, per design player
    defense: FloatArray
    level: float
    known: BoolArray


class Rater:
    """Every arm's as-of ratings at a cutoff, sharing windows, factors and fits across arms on
    the same date. α and the level follow the window used (season → classic, decay → 2026)."""

    def __init__(
        self,
        rows: rapm.Rows,
        priors: Mapping[str, BoxPriors],
        alphas: Mapping[str, float],
        levels: Mapping[str, str],
        zero_alphas: Mapping[str, float] | None = None,
        half_life: float = rapm.HALF_LIFE,
    ) -> None:
        self.rows = rows
        self.priors = priors
        self.alphas = alphas
        self.levels = levels
        self.zero_alphas = zero_alphas or {}
        self.half_life = half_life
        self._key: tuple[int, int] = (-1, -1)
        self._normal: dict[str, rapm.Normal] = {}
        self._fits: dict[tuple[Any, ...], rapm.WindowFit] = {}
        self._prior: dict[tuple[Any, ...], tuple[FloatArray, FloatArray, BoolArray]] = {}
        self._level: dict[tuple[str, str], float] = {}

    def _reset(self, cutoff: int, season: int) -> None:
        if (cutoff, season) != self._key:
            self._key = (cutoff, season)
            self._normal, self._fits, self._prior, self._level = {}, {}, {}, {}

    def normal(self, kind: str, cutoff: int, season: int) -> rapm.Normal:
        self._reset(cutoff, season)
        if kind not in self._normal:
            index, weights = rapm.window(self.rows, kind, cutoff, season, self.half_life)
            self._normal[kind] = rapm.Normal(self.rows, index, weights)
        return self._normal[kind]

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

    def alpha(self, arm: Arm, sumw: float) -> float:
        config = CONFIG_OF[arm.window]
        if arm.penalty == "v1":
            return rapm.penalty_alpha(f"scaled:{rapm.V1_LAMBDA[config]!r}", sumw)
        table = self.zero_alphas if arm.prior is None else self.alphas
        return float(table[config])

    def level(self, arm: Arm, normal: rapm.Normal, cutoff: int) -> float:
        kind = "window" if arm.level == "v1" else self.levels[CONFIG_OF[arm.window]]
        key = (arm.window, kind)
        if key not in self._level:
            self._level[key] = rapm.level(self.rows, kind, normal.index, normal.weights, cutoff)
        return self._level[key]

    def rate(self, arm: Arm, cutoff: int, season: int) -> Rating:
        normal = self.normal(arm.window, cutoff, season)
        po, pd, known = self.prior(arm.prior, cutoff, season)
        m = self.rows.design.size
        off_w, def_w = normal.exposure[:m], normal.exposure[m:]
        level = self.level(arm, normal, cutoff)
        known = known | (off_w + def_w > 0)
        if arm.box_only or normal.index.size == 0:
            return Rating(rapm.centered(po, off_w), rapm.centered(pd, def_w), level, known)
        alpha = self.alpha(arm, normal.sumw)
        targets = sorted({arm.off_target, arm.def_target})
        missing = [t for t in targets if (arm.window, t, arm.prior, alpha) not in self._fits]
        if missing:
            fits = rapm.fit_targets(
                self.rows, normal, [f"{t}:asof" for t in missing], po, pd, alpha
            )
            for t in missing:
                self._fits[(arm.window, t, arm.prior, alpha)] = fits[f"{t}:asof"]
        o = rapm.centered(self._fits[(arm.window, arm.off_target, arm.prior, alpha)].offense, off_w)
        d = rapm.centered(self._fits[(arm.window, arm.def_target, arm.prior, alpha)].defense, def_w)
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


def _selected(selection: Mapping[str, Any], key: str) -> dict[str, Any]:
    return {c: selection["configs"][c][key] for c in CONFIGS}


def load_context(data_root: Path) -> Context:
    processed, raw = data_root / "processed", data_root / "raw"
    digests: dict[str, str] = {}
    keyed = rapm.load_rows(data_root, digests)
    rapm_dir = data_root.parent / RAPM_BUILD
    digests[str(RAPM_BUILD / "manifest.json")] = _verify(
        rapm_dir / "manifest.json", RAPM_MANIFEST_SHA256
    )
    manifest = json.loads((rapm_dir / "manifest.json").read_bytes())
    for name, digest in manifest["outputs_sha256"].items():
        _verify(rapm_dir / name, digest)
    selection = manifest["selection"]
    box_dir = rapm.box_build(data_root, rapm.BOX_BUILD, rapm.BOX_MANIFEST_SHA256, digests)
    hard_dir = rapm.box_build(data_root, HARD_BOX_BUILD, None, digests)
    if not json.loads((hard_dir / "manifest.json").read_bytes())["constants"].get("hard_roles"):
        raise ValueError(f"{hard_dir} is not a hard-role build")
    columns = sorted({c for a in arms() if a.prior and a.prior[0] == "main" for c in a.prior[1:]})
    hard_columns = sorted(
        {c for a in arms() if a.prior and a.prior[0] == "hard" for c in a.prior[1:]}
    )
    design = keyed.rows.design
    priors = {
        "main": BoxPriors(box_dir, design, columns),
        "hard": BoxPriors(hard_dir, design, hard_columns),
    }
    rater = Rater(
        keyed.rows,
        priors,
        _selected(selection, "alpha"),
        _selected(selection, "level"),
        _selected(selection, "zero_prior_alpha"),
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


def development_metrics(ctx: Context) -> dict[str, Any]:
    """Headed arms on 2021–23 (development): daily margin heads on regular-season games, as
    DARKO's daily head, and regular-season possession MSE. All rows predate 2023-07-01."""
    headed = [a for a in arms() if a.name in HEADED]
    rows, keyed = ctx.keyed.rows, ctx.keyed
    games = _scorable(ctx.games, CALIBRATION_SEASONS)
    if max(g.day for g in games) >= DEV_END:
        raise ValueError("calibration games must end before 2023-07-01")
    scored = np.flatnonzero(np.isin(rows.season, CALIBRATION_SEASONS) & ~keyed.playoff)
    if int(np.max(rows.day[scored])) >= DEV_END.toordinal():
        raise ValueError("development possessions must end before 2023-07-01")
    days = rows.day[scored]
    pred = {a.name: np.full(scored.size, np.nan) for a in headed}
    raw: dict[str, list[float]] = {a.name: [] for a in headed}
    by_day: dict[int, list[Game]] = {}
    for g in games:
        by_day.setdefault(g.day.toordinal(), []).append(g)
    season_of = {int(d): int(s) for d, s in zip(days, rows.season[scored], strict=True)}
    season_of.update({d: gs[0].season for d, gs in by_day.items()})
    for cutoff in sorted(season_of):
        at = np.flatnonzero(days == cutoff)
        for a in headed:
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
    """The runner's primary-arm ratings and levels against the build's published as-of rows
    (development seasons only): every 10th date, every player rated that date."""
    lookup = {a.name: a for a in arms()}
    pos = {int(p): i for i, p in enumerate(ctx.keyed.rows.design.player_ids)}
    worst = {name: 0.0 for name in PRIMARY}
    checked = 0
    db = duckdb.connect()
    for season in seasons:
        path = ctx.rapm_dir / f"asof-{season}-{str(season + 1)[2:]}.parquet"
        data = db.execute(
            'SELECT game_date, player_id, classic_A_off, classic_A_def, "2026_A_off", '
            '"2026_A_def", classic_level, "2026_level" '
            f"FROM read_parquet({_quote(str(path))}) ORDER BY game_date, player_id"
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
                    float(np.abs(rating.level - data[f"{cfg}_level"][at]).max()),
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
            "penalty": a.penalty,
            "level": a.level,
        }
        for a in arms()
    ]


def _constants() -> dict[str, Any]:
    return {
        "label_lambda": LABEL_LAMBDA,
        "label_min_possessions": LABEL_MIN_POSSESSIONS,
        "stability_min_possessions": STABILITY_MIN_POSSESSIONS,
        "fallback_half_life": rapm.FALLBACK_HALF_LIFE,
        "half_life": rapm.HALF_LIFE,
        "v1_lambda": rapm.V1_LAMBDA,
        "cold_rating": rapm.REPLACEMENT,
        "periods": {k: list(v) for k, v in PERIODS.items()},
        "next_season_pairs": {k: [list(p) for p in v] for k, v in NEXT_SEASON_PAIRS.items()},
        "health": {
            "days": list(HEALTH_DAYS),
            "rms_days": list(HEALTH_RMS_DAYS),
            "max_abs": HEALTH_MAX_ABS,
        },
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
    if not ctx.selection["gate"]["passed"]:
        raise RuntimeError("the development gate failed: v2 does not beat v1 on development folds")
    check = crosscheck(ctx, CALIBRATION_SEASONS)
    development = development_metrics(ctx)
    return {
        "version": VERSION,
        "code_commit": commit,
        "code_sha256": dependency_hashes(),
        "inputs_sha256": ctx.inputs,
        "selection": {
            "alphas": ctx.rater.alphas,
            "levels": ctx.rater.levels,
            "zero_prior_alphas": ctx.rater.zero_alphas,
            "half_life_days": rapm.HALF_LIFE,
            "development_gate": ctx.selection["gate"],
            "development_folds": ctx.selection["configs"],
        },
        "arms": _arm_table(),
        "primary": list(PRIMARY),
        "v1_arms": list(V1_ARMS),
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
        checks["alphas"] = (frozen["selection"]["alphas"], ctx.rater.alphas)
        checks["levels"] = (frozen["selection"]["levels"], ctx.rater.levels)
        checks["zero_prior_alphas"] = (
            frozen["selection"]["zero_prior_alphas"],
            ctx.rater.zero_alphas,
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
    raw = {name: np.full(len(games), np.nan) for name in HEADED}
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
            if arm.name in HEADED and cutoff in game_pos:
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

    early = np.zeros(scored.size, dtype=bool)
    for season in seasons:
        first = int(rows.day[rows.season == season].min())
        in_season = rows.season[scored] == season
        early |= in_season & (days - first <= rapm.EARLY_DAYS[-1])

    possession: dict[str, Any] = {
        "possessions": int(scored.size),
        "possessions_days_0_14": int(early.sum()),
        "games": int(np.unique(games_cluster).size),
        "mse": {
            **{k: round(float(np.mean((y - v) ** 2)), 4) for k, v in pred.items()},
            **{k: round(float(np.mean((y - v) ** 2)), 4) for k, v in comp_pred.items()},
        },
        "mse_days_0_14": {
            k: round(float(np.mean((y[early] - v[early]) ** 2)), 4) for k, v in pred.items()
        },
        "primary_vs_comparators": {
            f"{p}_minus_{c}": delta(pred[p], comp_pred[c])
            for p in (*PRIMARY, *V1_ARMS)
            for c in ("ei_daily", "darko_dpm_daily", "darko_box_dpm")
        },
        "classic_A_minus_2026_A_descriptive_not_ranked": delta(pred["classic_A"], pred["2026_A"]),
        "v2_changes": {
            f"{c}_A_minus_{c}_{arm}|{change}": delta(pred[f"{c}_A"], pred[f"{c}_{arm}"])
            for c in CONFIGS
            for change, arm in CHANGES.items()
        },
        "v2_minus_v1_days_0_14": {
            c: rapm.compare(
                y[early], games_cluster[early], pred[f"{c}_A"][early], pred[f"{c}_v1"][early]
            )
            for c in CONFIGS
        },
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
    for name in HEADED:
        for head_name, head in (("own", heads[name]), ("ei39", ctx.ei_calib["ei"])):
            m_hat = float(head["a"]) + float(head["b"]) * raw[name]
            calibrated[f"{name}:{head_name}"] = (m_hat, normal_cdf(m_hat / float(head["sigma"])))
    for name in COMPARATORS:
        m, p = comparator["calibrated"][name]
        calibrated[name] = (np.asarray(m, dtype=np.float64), np.asarray(p, dtype=np.float64))
    contrasts = {
        f"{p}:{h}_vs_{c}": paired(margin, calibrated[f"{p}:{h}"], calibrated[c], game_clusters)
        for p in (*PRIMARY, *V1_ARMS)
        for h in ("own", "ei39")
        for c in COMPARATORS
    }
    for c in CONFIGS:
        for h in ("own", "ei39"):
            contrasts[f"{c}_A:{h}_vs_{c}_v1:{h}"] = paired(
                margin, calibrated[f"{c}_A:{h}"], calibrated[f"{c}_v1:{h}"], game_clusters
            )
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
    unadjusted points, v1's label λ (α = λ·n/2), centered on the season's possessions."""
    index = rapm.season_window(rows, season)
    zero = np.zeros(rows.design.size)
    fit = rapm.fit_window(
        rows,
        index,
        np.ones(index.size),
        "none:season",
        zero,
        zero,
        LABEL_LAMBDA,
        penalty="scaled",
    )
    o = rapm.centered(fit.offense, fit.off_weight)
    d = rapm.centered(fit.defense, fit.def_weight)
    return o, d, fit.off_weight, fit.def_weight


def next_season(ctx: Context, pairs: Sequence[Sequence[int]]) -> dict[str, Any]:
    """Season-end ratings for season s against season s+1's independent label, for players
    rated at the end of s (rows or a box prior) with 250+ label possessions per side."""
    rows = ctx.keyed.rows
    names = [
        *PRIMARY,
        *V1_ARMS,
        "classic_box_only",
        "2026_box_only",
        "classic_zero_prior",
        "2026_zero_prior",
    ]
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


def early_season_health(build: Path, seasons: Sequence[int]) -> dict[str, Any]:
    """#392's health check on the build's as-of rows: ``classic_A``'s movement from its
    centered box prior, among players with possessions in the window. Days 1–7: the largest
    absolute movement must stay below ``HEALTH_MAX_ABS``. RMS movement on the first game date
    on or after days 3, 14 and 150 must grow in that order."""
    db = duckdb.connect()
    out: dict[str, Any] = {"seasons": {}}
    passed = True
    for season in seasons:
        path = build / f"asof-{season}-{str(season + 1)[2:]}.parquet"
        data = db.execute(
            "SELECT game_date, classic_A_total - classic_prior_centered_off "
            "- classic_prior_centered_def AS move, classic_window_poss "
            f"FROM read_parquet({_quote(str(path))})"
        ).fetchnumpy()
        stamp = np.asarray(data["game_date"]).astype("datetime64[D]").astype(np.int64)
        day = stamp - int(np.min(stamp))
        move = np.asarray(data["move"], dtype=np.float64)
        rated = np.asarray(data["classic_window_poss"], dtype=np.float64) > 0
        early = rated & np.isin(day, HEALTH_DAYS)
        max_abs = float(np.abs(move[early]).max()) if early.any() else 0.0
        rms: dict[str, Any] = {}
        for d in HEALTH_RMS_DAYS:
            on = int(np.min(day[day >= d]))
            mask = rated & (day == on)
            rms[str(d)] = {
                "date_day": on,
                "players": int(mask.sum()),
                "rms": round(float(np.sqrt(np.mean(move[mask] ** 2))), 4),
            }
        values = [rms[str(d)]["rms"] for d in HEALTH_RMS_DAYS]
        ok = max_abs < HEALTH_MAX_ABS and all(a < b for a, b in zip(values, values[1:]))
        passed &= ok
        out["seasons"][str(season)] = {
            "days_1_7_player_games": int(early.sum()),
            "days_1_7_max_abs": round(max_abs, 4),
            "rms": rms,
            "passed": ok,
        }
    out["passed"] = passed
    return out


def v1_reproduction(periods: Mapping[str, Any]) -> dict[str, Any]:
    """The refit v1 arms against #318's published v1 results (possession MSE)."""
    published = json.loads(V1_RESULTS.read_text())["periods"]
    out: dict[str, Any] = {}
    for label, period in periods.items():
        for c in CONFIGS:
            ours = period["possession"]["mse"][f"{c}_v1"]
            theirs = published[label]["possession"]["mse"][f"{c}_A"]
            out[f"{label}:{c}"] = {
                "refit": ours,
                "published_v1": theirs,
                "difference": round(ours - theirs, 4),
            }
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
    heads = frozen["calibration"]["heads"]
    periods = {}
    for label, seasons in PERIODS.items():
        path = staging / f"{label}.json"
        if path.exists():
            periods[label] = json.loads(path.read_text())
            continue
        periods[label] = evaluate_period(ctx, label, seasons, capture[label], heads)
        path.write_text(json.dumps(periods[label], indent=2, sort_keys=True) + "\n")
    outer = sorted({s for v in PERIODS.values() for s in v})
    results = {
        "version": VERSION,
        "code_sha256": dependency_hashes(),
        "freeze_sha256": sha256(FREEZE.read_bytes()).hexdigest(),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "darko_rerun_matches_archive": {"sha256": DARKO_ARCHIVE_SHA256, "checked": True},
        "periods": periods,
        "v1_reproduction": v1_reproduction(periods),
        "early_season_health": early_season_health(ctx.rapm_dir, outer),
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
