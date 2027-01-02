"""Strictly causal unified input store for PRISM v3 (#1067).

Directly reuses the EPM-free data tables from ``bil.models.epm_daily`` and
``bil.data.player_games`` (``rows.npz``, ``plays.npy``, ``pairs.npz``, live tracking/hustle,
and ``contract-ledger-939-v2``) with TWO strict upgrades:

1. Hard holdout season cutoff on load (``require_admissible_season``): raw arrays are filtered
   strictly to ``first_season_end <= season <= max_season_end`` upon loading.
2. Strictly causal cross-season feed unit scaling (``causal_unit_scale``): fixes NBA feed
   definition shifts across seasons using ONLY games strictly before day ``d`` (shrunk to the
   prior completed season), eliminating retrospective full-season scaling leakage.

Notes on methodology & historical anchors:
- Zero EPM export ratings, EPM replica outputs, or market/Vegas lines are read in training
  (ADR-0084, ADR-0148, ADR-0149). Structural design choices (skill clock neighborhoods,
  interaction pairs, and ``extra5/panels`` possession parsing) were informed by prior EPM
  architecture research under ADR-0148, while all model weights are fit exclusively on NBA
  box-score and possession outcomes.
- Fixed centering/opportunity scale constants (``league_base``, ``shot_base``, ``game_medians``
  from 2015-19 ``STEADY_SEASONS``, and ``_hidden_per`` from each feed's earliest 3 active seasons)
  do not affect 2022-24 DEV or 2024-27 scoring, and are disclosed for pre-2020 historical runs.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from functools import cached_property
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray

from bil.models import epm_daily as ed

from .config import MAX_DEV_SEASON_END, EvalPhase, require_admissible_season

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]

EPOCH_1990 = date(1990, 1, 1).toordinal()  # 726468
GAME_MUL = 10_000_000
HOME_FORM = 2.5
CARRIED_FORM = 8.0
STEADY_SEASONS = (2015, 2016, 2017, 2018, 2019)

# 15 core Expected Skills (exact EPM-audit nomenclature; zero EPM labels used!)
PRIMARY_SKILLS: tuple[str, ...] = (
    "p_ftpct",
    "p_fg3pct",
    "p_fg2pct",
    "p_fg2a_100",
    "p_fg3a_100",
    "p_fta_100",
    "p_orb_100",
    "p_drb_100",
    "p_ast_100",
    "p_tov_100",
    "p_stl_100",
    "p_blk_100",
    "p_usg",
)
STACK_SKILLS: tuple[str, ...] = ("p_pts_100", "p_tspct")
ALL_SKILLS: tuple[str, ...] = (*PRIMARY_SKILLS, *STACK_SKILLS)
SHARE_SKILLS: frozenset[str] = frozenset(("p_ftpct", "p_fg3pct", "p_fg2pct", "p_tspct"))
SHOT_SPLITS: tuple[str, ...] = ("rim_rate", "rim_pct", "mid_rate", "mid_pct")

# Mapping from skill name to rows.npz base stat name (pts/ts/usg computed explicitly)
STAT_MAP: dict[str, str] = {
    "p_ftpct": "ft_pct",
    "p_fg3pct": "three_pct",
    "p_fg2pct": "two_pct",
    "p_fg2a_100": "two_rate",
    "p_fg3a_100": "three_rate",
    "p_fta_100": "ft_rate",
    "p_orb_100": "oreb_rate",
    "p_drb_100": "dreb_rate",
    "p_ast_100": "assists",
    "p_tov_100": "turnovers",
    "p_stl_100": "steals",
    "p_blk_100": "blocks",
}

# Multi-scale memories for Stage-1 Expected Skills (6 possession + 6 day clocks)
SKILL_MEMORIES: dict[bool, tuple[float, ...]] = {
    False: (150.0, 400.0, 1000.0, 2500.0, 6000.0, 20000.0),
    True: (25.0, 70.0, 180.0, 450.0, 1100.0, 3000.0),
}

# Stat-specific anchor clocks (long_half, pad, short_half) for primary EWMA term
ANCHOR_CLOCKS: dict[str, tuple[float, float, float]] = {
    "p_ftpct": (2400.0, 20.0, 240.0),
    "p_fg3pct": (1600.0, 90.0, 360.0),
    "p_fg2pct": (420.0, 75.0, 80.0),
    "p_fg2a_100": (600.0, 60.0, 180.0),
    "p_fg3a_100": (600.0, 75.0, 150.0),
    "p_fta_100": (1400.0, 140.0, 250.0),
    "p_orb_100": (4000.0, 160.0, 200.0),
    "p_drb_100": (6000.0, 200.0, 500.0),
    "p_ast_100": (4000.0, 140.0, 180.0),
    "p_tov_100": (2500.0, 240.0, 500.0),
    "p_stl_100": (7000.0, 400.0, 750.0),
    "p_blk_100": (3500.0, 160.0, 350.0),
    "p_pts_100": (1200.0, 320.0, 450.0),
    "p_tspct": (600.0, 200.0, 60.0),
    "p_usg": (300.0, 80.0, 120.0),
}

SKILL_FLOORS: dict[str, float] = {
    "p_ftpct": 0.30,
    "p_fg3pct": 0.15,
    "p_fg2pct": 0.30,
    "p_tspct": 0.35,
    "p_usg": 0.03,
}

ZONES = ("rim", "short", "long", "corner", "above")
PLAYS_COLS: tuple[str, ...] = (
    *(f"{z}_{k}" for z in ZONES for k in ("tries", "made", "assisted")),
    "pullup_twos_made",
    "offensive_fouls",
    "fouls_off_shots",
    "turnovers",
    "live_turnovers",
)

# Pre-NBA & prior-season synergy/tracking enrichment columns from enrich_v2_2027.parquet
ENRICH_PRENBA_COLS: tuple[str, ...] = (
    "eu_min",
    "eu_pts",
    "eu_creation",
    "eu_stocks",
    "gl_min",
    "gl_pts",
    "gl_creation",
    "gl_stocks",
    "college_min",
    "college_pts",
    "college_creation",
    "college_stocks",
    "college_3",
    "height_delta",
    "weight_delta",
    "span_delta",
    "reach_delta",
    "vert_delta",
    "agility_delta",
    "sprint_delta",
    "draft_strength",
)
ENRICH_PRIOR_TRACKING_COLS: tuple[tuple[str, int], ...] = (
    ("drives_creation", 2015),
    ("drives_ast36", 2015),
    ("drive_eff", 2015),
    ("catch_shoot", 2015),
    ("catch_eff", 2015),
    ("pull_up", 2015),
    ("pull_eff", 2015),
    ("passing_gravity", 2015),
    ("poss_time", 2015),
    ("overall_d", 2015),
    ("perim_3pt_d", 2015),
    ("rim_d", 2015),
    ("iso_o", 2017),
    ("iso_d", 2017),
    ("pnr_o", 2017),
    ("pnr_d", 2017),
    ("transition_share", 2017),
    ("wide_open", 2015),
)

OFF_CONTRACT_ENDS = ("waived", "ten days", "unknown")


@dataclass(frozen=True)
class PrismV3Sources:
    """Paths to strictly EPM-free local data assets for PRISM v3."""

    rows_path: Path = Path("/Volumes/Mini SSD/bil-epm2-out/extra5/rows.npz")
    panels_dir: Path = Path("/Volumes/Mini SSD/bil-epm2-out/extra5/panels")
    plays_path: Path = Path("/Volumes/Mini SSD/bil-epm2-out/final/plays.npy")
    pairs_path: Path = Path("/Volumes/Mini SSD/bil-epm2-out/final/pairs.npz")
    hustle_path: Path = Path(
        "/Volumes/Mini SSD/bil-apex-live/days/2026-12-30/games-20261230T160718Z/hustle.parquet"
    )
    late_tracking_dir: Path = Path("/Volumes/Mini SSD/bil-epm2-out/extra5/tracking")
    contracts_path: Path = Path(
        "/Volumes/Mini SSD/code/basketball-intelligence-lab/data/processed/contract-ledger-939-v2/spells.parquet"
    )
    upstream_dir: Path = Path(
        "/Users/andrewcukierwar/.gemini/antigravity-cli/brain/413b8df0-afcc-4629-ba4c-bdffd6e11678/scratch/prism_v3_upstream"
    )


@dataclass(frozen=True)
class PrismV3Config:
    """Configuration and strict holdout guards for PRISM v3 (#1067)."""

    phase: EvalPhase = "dev"
    first_season_end: int = 1997
    max_season_end: int = MAX_DEV_SEASON_END

    # Stage 1: Next-game-outcome-trained Expected Skills
    skill_ridge: float = 2e-4
    skill_min_train_season: int = 2004
    use_tonight_in_prior: bool = False  # Ablated strictly on 2021-24 DEV

    # Stage 2A: Multi-season causal block piRAPM for structural prior weights (b_off, b_def)
    # Frozen strictly on 2022-24 DEV (13.3304 ALL / 13.2080 RS on Neon engine_v3_t0_late)
    prior_blocks_per_season: int = 4
    prior_lambda_poss_off: float = 4500.0
    prior_lambda_poss_def: float = 4500.0
    prior_season_half_life: float = 12.0  # Gentle recency weighting across training seasons
    pull_b_skills_off: float = 0.004
    pull_b_skills_def: float = 0.008
    pull_b_curves_off: float = 0.03
    pull_b_curves_def: float = 0.06
    pull_b_counts_off: float = 0.08
    pull_b_counts_def: float = 0.10
    pull_b_matchup_off: float = 0.30
    pull_b_matchup_def: float = 0.08
    pull_b_enrich_off: float = 0.10
    pull_b_enrich_def: float = 0.12
    pull_b_company_off: float = 0.05
    pull_b_company_def: float = 0.06
    use_company_kept: bool = True
    use_enrich_block: bool = True

    # Stage 2B: Daily pulled-prior RAPM (Raw Y[:, 0] offense, shot-quality Y[:, 2] defense)
    half_life_fast_days: float = 450.0
    summer_fade_days: float = 0.0
    pull_u_fast_off_share: float = 0.065
    pull_u_fast_def_share: float = 0.070
    prior_scale_off: float = 1.0
    prior_scale_def: float = 1.0
    use_leverage: bool = True  # Margin leverage ctx[:, 1]/10 selected on 2022-24 DEV
    defense_xpts_blend: float = 1.0  # Shot-quality Y[:, 2] defense selected on 2022-24 DEV
    daily_stride_pass1: int = 6
    daily_stride_pass2: int = 1
    rostered_lookback_days: int = 45
    feature_clip: float = 5.0

    def __post_init__(self) -> None:
        require_admissible_season(self.max_season_end, phase=self.phase)
        if self.first_season_end > self.max_season_end:
            raise ValueError(
                f"first_season_end ({self.first_season_end}) > max_season_end ({self.max_season_end})"
            )


def _rows_of(keys: Ints, want: Ints) -> Ints:
    """Index of each ``want`` in ``keys``, or -1 when absent."""
    if len(keys) == 0:
        return np.full(len(want), -1, dtype=np.int64)
    order = np.argsort(keys, kind="stable")
    ks = keys[order]
    at = np.minimum(np.searchsorted(ks, want), len(ks) - 1)
    return np.where(ks[at] == want, order[at], -1)


def causal_unit_scale(
    num: Floats,
    ref_den: Floats,
    day: Ints,
    season: Ints,
    *,
    prior_games_den: float = 20_000.0,
    min_season_den: float = 100.0,
) -> Floats:
    """Rescale a feed count strictly causally to a stable cross-season unit (ZERO future leak!).

    Within each season ``s``, day ``d`` is scaled by ``target_ratio / est_ratio(s, day < d)``,
    where ``est_ratio`` shrinks season ``s``'s cumulative ratio strictly prior to day ``d``
    toward the previous completed season's end-of-season ratio, and ``target_ratio`` is frozen
    at the first available complete season's ratio (never touching later seasons).
    """
    n = len(num)
    if n == 0:
        return num.copy()
    v = np.where(np.isfinite(num) & np.isfinite(ref_den) & (ref_den > 0.0), num, 0.0)
    d_arr = np.where(np.isfinite(num) & np.isfinite(ref_den) & (ref_den > 0.0), ref_den, 0.0)
    out = v.copy()

    seasons_u = np.unique(season)
    target_ratio: float | None = None
    prev_ratio: float | None = None

    for s in seasons_u.tolist():
        idx = np.flatnonzero(season == s)
        if len(idx) == 0:
            continue
        vs = v[idx]
        ds = d_arr[idx]
        if float(ds.sum()) < min_season_den or float(vs.sum()) <= 0.0:
            continue
        days_s = day[idx]
        order = np.argsort(days_s, kind="stable")
        d_ord = days_s[order]
        uniq_d, first_d = np.unique(d_ord, return_index=True)
        day_v = np.add.reduceat(vs[order], first_d)
        day_d = np.add.reduceat(ds[order], first_d)

        # Strictly BEFORE day d: cum_v[t] = sum_{u < t} day_v[u]
        cum_v = np.r_[0.0, np.cumsum(day_v)[:-1]]
        cum_d = np.r_[0.0, np.cumsum(day_d)[:-1]]

        if target_ratio is not None and prev_ratio is not None:
            est = (cum_v + prior_games_den * prev_ratio) / np.maximum(cum_d + prior_games_den, 1e-9)
            scale_d = np.where(est > 1e-12, target_ratio / est, 1.0)
            scale_d = np.clip(scale_d, 0.1, 10.0)
            pos = np.searchsorted(uniq_d, days_s)
            out[idx] = vs * scale_d[pos]

        s_tot_d = float(day_d.sum())
        s_tot_v = float(day_v.sum())
        if s_tot_d >= min_season_den and s_tot_v > 0.0:
            s_ratio = s_tot_v / s_tot_d
            if target_ratio is None:
                target_ratio = s_ratio
            prev_ratio = s_ratio
    return out


class PrismV3Store:
    """Strictly causal player-game, running-sum, schedule, and matchup store for PRISM v3."""

    def __init__(self, sources: PrismV3Sources, cfg: PrismV3Config) -> None:
        require_admissible_season(cfg.max_season_end, phase=cfg.phase)
        self.sources = sources
        self.cfg = cfg

        with np.load(sources.rows_path) as z:
            all_s = z["season"].astype(np.int64)
            admissible = (all_s >= cfg.first_season_end) & (all_s <= cfg.max_season_end)
            # Roster table (all m >= 0 rows within admissible seasons, strictly invariant to DNP!)
            self.roster_player = z["player"][admissible].astype(np.int64)
            self.roster_day = z["day"][admissible].astype(np.int64)
            self.roster_season = all_s[admissible]
            self.roster_team = z["team"][admissible].astype(np.int64)
            all_traits = z["traits"][admissible].astype(np.float64)
            all_age = z["age"][admissible].astype(np.float64)

            # Build static bio/draft/birth_day/first_season strictly from admissible seasons
            p_df = pd.DataFrame(
                {
                    "player": self.roster_player,
                    "day": self.roster_day,
                    "season": self.roster_season,
                    "born": self.roster_day - all_age * 365.25,
                    **{f"t{i}": all_traits[:, i] for i in range(7)},
                }
            )
            first_s = p_df.groupby("player")["season"].min()
            # Also check t9 from earliest admissible row for players who debuted before first_season_end
            t9_all = all_traits[:, 9]
            past_est = np.round(np.exp(t9_all + 1.5) - 1.0)
            p_df["first_est"] = self.roster_season - np.clip(past_est, 0.0, 20.0)
            first_est = p_df.groupby("player")["first_est"].min()
            people = p_df.drop_duplicates("player", keep="last").set_index("player")
            people["first"] = np.minimum(first_s, first_est).reindex(people.index)
            self.people = people[["born", "first", *(f"t{i}" for i in range(7))]]

            # Played player-games strictly within admissible seasons, sorted by (player, day)
            # Note: rows.npz is already ordered by (player, day), and pairs.npz indexes into m > 0!
            played_all = np.flatnonzero(z["m"] > 0)
            keep_played = (z["season"][played_all] >= cfg.first_season_end) & (
                z["season"][played_all] <= cfg.max_season_end
            )
            self._played_remap = np.full(len(played_all), -1, dtype=np.int64)
            self._played_remap[keep_played] = np.arange(int(keep_played.sum()), dtype=np.int64)
            sel = played_all[keep_played]

            self.r: dict[str, np.ndarray] = {k: z[k][sel] for k in z.files}

        # Ensure strictly sorted by (player, day)
        key_check = self.r["player"].astype(np.int64) * 100_000 + self.r["day"].astype(np.int64)
        if len(key_check) > 1 and (np.diff(key_check) <= 0).any():
            raise ValueError("rows.npz played rows must be uniquely sorted by (player, day)")

        self.player = self.r["player"].astype(np.int64)
        self.day = self.r["day"].astype(np.int64)
        self.season = self.r["season"].astype(np.int64)
        self.game = self.r["game"].astype(np.int64)
        self.team = self.r["team"].astype(np.int64)
        self.opponent = self.r["opponent"].astype(np.int64)
        self.home = self.r["home"].astype(np.float64)
        self.playoffs = self.r["playoffs"].astype(np.float64)
        self.mins = self.r["m"].astype(np.float64)
        self.off = np.nan_to_num(self.r["d_two_rate"]).astype(np.float64)
        self.dfn = np.nan_to_num(self.r["d_steals"]).astype(np.float64)
        self.avg_poss = 0.5 * (self.off + self.dfn)
        self.g = ed.Games(self.player, self.day, self.avg_poss)
        self.g_games = ed.Games(self.player, self.day, np.ones(len(self.player), dtype=np.float64))
        self.gid_pid = self.game * GAME_MUL + self.player

        # Exact 15 core skills (including team-play usage and pts/ts)
        two_m = np.nan_to_num(self.r["n_two_pct"]).astype(np.float64)
        three_m = np.nan_to_num(self.r["n_three_pct"]).astype(np.float64)
        ft_m = np.nan_to_num(self.r["n_ft_pct"]).astype(np.float64)
        tries = (
            np.nan_to_num(self.r["n_two_rate"]).astype(np.float64)
            + np.nan_to_num(self.r["n_three_rate"]).astype(np.float64)
            + 0.44 * np.nan_to_num(self.r["n_ft_rate"]).astype(np.float64)
        )
        points = 2.0 * two_m + 3.0 * three_m + ft_m
        team_game = np.unique(self.game * 2 + (self.home > 0), return_inverse=True)[1]
        own_plays = tries + np.nan_to_num(self.r["n_turnovers"]).astype(np.float64)
        plays_per_poss = np.bincount(team_game, own_plays) / np.maximum(
            np.bincount(team_game, self.off) / 5.0, 1.0
        )

        self.stat: dict[str, tuple[Floats, Floats, float]] = {}
        for s in ALL_SKILLS:
            if s == "p_pts_100":
                n_a, d_a = points, self.off
            elif s == "p_tspct":
                n_a, d_a = 0.5 * points, tries
            elif s == "p_usg":
                n_a, d_a = own_plays, self.off * plays_per_poss[team_game]
            else:
                base = STAT_MAP[s]
                n_a = np.nan_to_num(self.r[f"n_{base}"]).astype(np.float64)
                d_a = np.nan_to_num(self.r[f"d_{base}"]).astype(np.float64)
            unit = 100.0 if s.endswith("_100") else 1.0
            self.stat[s] = (n_a, d_a, unit)

        # Rim & midrange shot splits (available across all 31 seasons in rows.npz!)
        self.shots = np.column_stack(
            [
                np.nan_to_num(self.r[f"{k}_{s}"]).astype(np.float64)
                for s in SHOT_SPLITS
                for k in ("n", "d")
            ]
        )

        # Chronological index for causal league rates & schedule
        self.order = np.argsort(self.day, kind="stable")
        self.days_sorted = self.day[self.order]

        # Fixed baseline league rates strictly from pre-2020 seasons (or earliest available)
        steady_mask = np.isin(self.season, STEADY_SEASONS)
        if not steady_mask.any():
            steady_mask = np.ones(len(self.season), dtype=bool)
        self.steady_mask = steady_mask
        self.league_base: dict[str, float] = {
            s: float(n_a[steady_mask].sum() / max(float(d_a[steady_mask].sum()), 1.0))
            for s, (n_a, d_a, _) in self.stat.items()
        }

        # Schedule per team (strictly from admissible seasons)
        sched_df = (
            pd.DataFrame(
                {
                    "season": self.season,
                    "team": self.team,
                    "day": self.day,
                    "home": self.home,
                    "opponent": self.opponent,
                    "playoffs": self.playoffs,
                }
            )
            .groupby(["season", "team", "day"], as_index=False)
            .first()
            .sort_values(["team", "day"])
        )
        sched_df["number"] = sched_df.groupby(["season", "team"]).cumcount() + 1
        sched_df["again"] = sched_df.groupby("team")["day"].diff() == 1
        self.schedule: dict[int, pd.DataFrame] = {
            int(k): q.reset_index(drop=True) for k, q in sched_df.groupby("team")
        }
        rs_sched = sched_df[sched_df["playoffs"] == 0]
        self.opening = rs_sched.groupby("season")["day"].min()
        self.again_set: set[int] = set(
            (sched_df["team"].to_numpy(np.int64) * 100_000 + sched_df["day"].to_numpy(np.int64))[
                sched_df["again"].to_numpy(bool)
            ].tolist()
        )

        # Pre-index roster lookup (player * 100_000 + day -> team) strictly from admissible seasons
        r_keys = self.roster_player * 100_000 + self.roster_day
        r_ord = np.argsort(r_keys, kind="stable")
        self._roster_key = r_keys[r_ord]
        self._roster_team = self.roster_team[r_ord]
        # Pre-index roster by day for strictly causal pre-debut rookie emission
        d_ord = np.argsort(self.roster_day, kind="stable")
        self._rday_sorted = self.roster_day[d_ord]
        self._rpid_sorted = self.roster_player[d_ord]

        # Precompute strictly causal running sums
        self._sums: dict[str, np.ndarray] = {}
        self.company_names: list[str] = []
        self._company_league_rate: np.ndarray | None = None
        self._company_per: Floats | None = None
        self._build_core_running_sums()
        self.hidden_names, self.hidden_counts, self.hidden_groups = self._build_hidden_counts()
        self._build_hidden_running_sums()
        self._init_enrich_lookup()

    def league_rates(self, x: Floats, days: Ints, window_days: int = 365) -> Floats:
        """Strictly causal league rate over ``[day - window_days, day)`` (zero same-day leak!)."""
        total = np.vstack(
            [np.zeros(x.shape[1], dtype=np.float64), np.cumsum(x[self.order], axis=0)]
        )
        a = np.searchsorted(self.days_sorted, days - window_days, side="left")
        b = np.searchsorted(self.days_sorted, days, side="left")
        diff = total[b] - total[a]
        # Fallback to expanding cumulative from start if window is empty (early 1997)
        empty = diff[:, 1::2] <= 1e-9
        if empty.any():
            fb = total[b]
            num_use = np.where(empty, fb[:, ::2], diff[:, ::2])
            den_use = np.where(empty, fb[:, 1::2], diff[:, 1::2])
        else:
            num_use, den_use = diff[:, ::2], diff[:, 1::2]
        out: Floats = num_use / np.maximum(den_use, 1e-9)
        return out

    @cached_property
    def contracts(self) -> tuple[Ints, Ints, NDArray[np.bool_]]:
        """Contract-ledger spells strictly <= max_season_end (for waived-player freezing)."""
        p = self.sources.contracts_path
        if not p.exists():
            return (
                np.empty(0, dtype=np.int64),
                np.empty(0, dtype=np.int64),
                np.empty(0, dtype=bool),
            )
        with duckdb.connect(config={"threads": 4}) as db:
            d = db.execute(
                f"""
                SELECT player_id::BIGINT AS player,
                       ended,
                       date_diff('day', DATE '1990-01-01', first)::BIGINT AS a,
                       coalesce(date_diff('day', DATE '1990-01-01', last)::BIGINT, {GAME_MUL}) AS b
                FROM read_parquet(?)
                WHERE first <= make_date(?, 10, 12)
                """,
                [str(p), self.cfg.max_season_end],
            ).df()
        d["a"] = np.minimum(d["a"] + 1, d["b"])
        d = d.sort_values(["player", "a", "b"])
        until = d.groupby("player")["b"].cummax()
        gone = (
            d["ended"].isin(OFF_CONTRACT_ENDS).where(d["b"] >= until).groupby(d["player"]).ffill()
        )
        keys = (d["player"].to_numpy(np.int64) * 100_000 + d["a"].to_numpy(np.int64)).astype(
            np.int64
        )
        return keys, until.to_numpy(np.int64), gone.fillna(False).to_numpy(bool)

    def season_of(self, day: Ints) -> Ints:
        """Season end year under way on ``day``."""
        opens = self.opening.to_numpy(np.int64)
        idx = self.opening.index.to_numpy(np.int64)
        at = np.clip(np.searchsorted(opens, day, side="right") - 1, 0, len(idx) - 1)
        out: Ints = idx[at]
        return out

    def still_day(self, ids: Ints, day: Ints) -> Ints:
        """Effective date for player skills: frozen at contract end if waived/expired this season."""
        key, until, gone = self.contracts
        if len(key) == 0:
            return day
        i = np.searchsorted(key, ids * 100_000 + day, side="right") - 1
        j = np.maximum(i, 0)
        off = (i >= 0) & (key[j] // 100_000 == ids) & gone[j] & (until[j] < day)
        off &= (until[j] >= int(self.opening.iloc[0])) & (day - until[j] < 300)
        if off.any():
            off[off] = self.season_of(until[j][off]) == self.season_of(day[off])
        out: Ints = np.where(off, until[j], day)
        return out

    def team_of(self, ids: Ints, day: Ints) -> Ints:
        """Causal team of each player on ``day`` (latest roster/game <= day)."""
        at = self.g.last(ids, day)
        team = np.where(at >= 0, self.team[np.maximum(at, 0)], -1)
        if len(self._roster_key) == 0:
            return team
        i = np.searchsorted(self._roster_key, ids * 100_000 + day, side="right") - 1
        j = np.maximum(i, 0)
        seen = np.where(
            (i >= 0) & (self._roster_key[j] // 100_000 == ids), self._roster_key[j] % 100_000, -1
        )
        played = np.where(at >= 0, self.g.day[np.maximum(at, 0)], -1)
        out: Ints = np.where((seen > played) & (day - seen <= 200), self._roster_team[j], team)
        return out

    def rostered_on_window(self, day: int, lookback_days: int = 45) -> Ints:
        """Players appearing on any team roster in ``[day - lookback_days, day]`` (DNP-invariant!)."""
        lo = int(np.searchsorted(self._rday_sorted, day - lookback_days, side="left"))
        hi = int(np.searchsorted(self._rday_sorted, day, side="right"))
        if hi <= lo:
            return np.empty(0, dtype=np.int64)
        return np.unique(self._rpid_sorted[lo:hi])

    def next_game_context(
        self, ids: Ints, day: Ints
    ) -> tuple[Floats, Ints, Floats, Floats, Floats]:
        """Venue, opponent, game number, and B2B flags of each player's team's game on/near ``day``."""
        team = self.team_of(ids, day)
        home = np.full(len(ids), 0.5, dtype=np.float64)
        opp = np.full(len(ids), -1, dtype=np.int64)
        num = np.full(len(ids), 41.0, dtype=np.float64)
        again = np.zeros(len(ids), dtype=np.float64)
        theirs = np.zeros(len(ids), dtype=np.float64)
        for k in np.unique(team[team >= 0]).tolist():
            s = self.schedule.get(int(k))
            if s is None:
                continue
            d = s["day"].to_numpy(np.int64)
            at = np.flatnonzero(team == k)
            j = np.searchsorted(d, day[at], side="left")
            soon = (j < len(d)) & (d[np.minimum(j, len(d) - 1)] - day[at] <= 10)
            if not soon.any():
                continue
            at_s, j_s = at[soon], j[soon]
            home[at_s] = s["home"].to_numpy(np.float64)[j_s]
            opp[at_s] = s["opponent"].to_numpy(np.int64)[j_s]
            num[at_s] = np.minimum(s["number"].to_numpy(np.float64)[j_s], 82.0)
            again[at_s] = s["again"].to_numpy(np.float64)[j_s]
            theirs[at_s] = np.array(
                [
                    int(o) * 100_000 + int(dt_v) in self.again_set
                    for o, dt_v in zip(opp[at_s], d[j_s], strict=True)
                ],
                dtype=np.float64,
            )
        return home, opp, num, again, theirs

    @cached_property
    def allowed_by_opp(self) -> dict[int, tuple[Ints, Floats, Floats]]:
        """Daily opponent-allowed (num, den) across all 15 skills, strictly from admissible seasons."""
        d_df = pd.DataFrame({"team": self.opponent, "day": self.day})
        for i, s in enumerate(ALL_SKILLS):
            n_a, d_a, _ = self.stat[s]
            d_df[f"n{i}"] = n_a
            d_df[f"d{i}"] = d_a
        q = d_df.groupby(["team", "day"]).sum()
        k_n = [f"n{i}" for i in range(len(ALL_SKILLS))]
        k_d = [f"d{i}" for i in range(len(ALL_SKILLS))]
        return {
            int(str(o)): (
                x.index.get_level_values(1).to_numpy(np.int64),
                x[k_n].to_numpy(np.float64),
                x[k_d].to_numpy(np.float64),
            )
            for o, x in q.groupby(level=0)
        }

    def opponent_allowed(self, opponent: Ints, day: Ints, half: float = 120.0) -> Floats:
        """Strictly pre-game (``d < day``) opponent-allowed deviation from league across 15 skills."""
        league = np.array([self.league_base[s] for s in ALL_SKILLS], dtype=np.float64)
        unit = np.array([self.stat[s][2] for s in ALL_SKILLS], dtype=np.float64)
        pairs, at = np.unique(np.column_stack([opponent, day]), axis=0, return_inverse=True)
        out = np.zeros((len(pairs), len(ALL_SKILLS)), dtype=np.float64)
        for i, (o, t) in enumerate(pairs.tolist()):
            rec = self.allowed_by_opp.get(int(o))
            if rec is None:
                continue
            d_arr, n_arr, of_arr = rec
            k = (d_arr < t) & (d_arr > t - 700)
            if int(k.sum()) >= 3:
                w = np.exp2(-(t - d_arr[k]) / half)
                pad = of_arr[k].mean(axis=0) * 8.0
                out[i] = unit * (
                    (w @ n_arr[k] + pad * league) / np.maximum(w @ of_arr[k] + pad, 1e-9) - league
                )
        res: Floats = out[at.ravel()]
        return res

    @cached_property
    def team_form(self) -> dict[int, tuple[Ints, Ints, Floats]]:
        """Strictly causal day-by-day 30-team Off/Def strength solved jointly (carried 8 games)."""
        points = self.stat["p_pts_100"][0]
        df = pd.DataFrame(
            {
                "team": self.team,
                "day": self.day,
                "other": self.opponent,
                "season": self.season,
                "home": self.home,
                "points": points,
                "of": self.off / 5.0,
            }
        )
        g = df.groupby(["day", "team"], as_index=False).agg(
            other=("other", "first"),
            season=("season", "first"),
            home=("home", "first"),
            points=("points", "sum"),
            of=("of", "sum"),
        )
        g = g[g["of"] > 0.0].sort_values(["season", "day", "team"]).reset_index(drop=True)
        usual = self.league_rates(
            np.column_stack([points, self.off / 5.0]), g["day"].to_numpy(np.int64)
        )[:, 0]
        g["made"] = 100.0 * (g["points"].to_numpy() / g["of"].to_numpy() - usual) - HOME_FORM * (
            g["home"].to_numpy() - 0.5
        )
        teams = np.unique(g["team"].to_numpy(np.int64))
        n_t = len(teams)
        last = np.zeros(2 * n_t, dtype=np.float64)
        out: dict[int, tuple[Ints, Ints, Floats]] = {}
        for season, now in g.groupby("season", sort=True):
            a_mat = CARRIED_FORM * np.eye(2 * n_t, dtype=np.float64)
            b_vec = CARRIED_FORM * last.copy()
            days_u, first = np.unique(now["day"].to_numpy(np.int64), return_index=True)
            own = np.searchsorted(teams, now["team"].to_numpy(np.int64))
            other = n_t + np.minimum(
                np.searchsorted(teams, now["other"].to_numpy(np.int64)), n_t - 1
            )
            made = now["made"].to_numpy(np.float64)
            kept = [last.copy()]
            for games in np.split(np.arange(len(now)), first[1:]):
                i_idx, j_idx = own[games], other[games]
                for x_i, y_i in ((i_idx, i_idx), (j_idx, j_idx), (i_idx, j_idx), (j_idx, i_idx)):
                    np.add.at(a_mat, (x_i, y_i), 1.0)
                np.add.at(b_vec, i_idx, made[games])
                np.add.at(b_vec, j_idx, made[games])
                kept.append(np.linalg.solve(a_mat, b_vec))
            last = kept[-1]
            out[int(str(season))] = (days_u, teams, np.stack(kept).reshape(-1, 2, n_t))
        return out

    def team_rating_asof(self, team: Ints, day: Ints, season: Ints) -> Floats:
        """Strictly pre-game (``< day``) team Off/Def form."""
        out = np.zeros((len(team), 2), dtype=np.float64)
        for k in np.unique(season).tolist():
            at = np.flatnonzero(season == k)
            if int(k) in self.team_form:
                days_u, teams, kept = self.team_form[int(k)]
            elif int(k) - 1 in self.team_form:
                days_u, teams, kept = self.team_form[int(k) - 1]
            else:
                continue
            i = np.minimum(np.searchsorted(teams, team[at]), len(teams) - 1)
            known = teams[i] == team[at]
            d_pos = np.searchsorted(days_u, day[at], side="left")
            out[at] = kept[d_pos, :, i] * known[:, None]
        return out

    def _build_core_running_sums(self) -> None:
        """Precompute post-game multi-memory running sums using ``epm_daily.Games.running``."""
        pair = np.column_stack([c for s in ALL_SKILLS for c in self.stat[s][:2]])
        both = np.column_stack([pair, self.shots])
        for half in (800.0, 3000.0):
            self._sums[f"skill-{int(half)}"] = self.g.running(both, half, False).astype(np.float32)

        for i, s in enumerate(ALL_SKILLS):
            lh, _, sh = ANCHOR_CLOCKS[s]
            is_d = s in SHARE_SKILLS
            col_pair = pair[:, 2 * i : 2 * i + 2]
            self._sums[f"own-{s}"] = self.g.running(col_pair, lh, is_d).astype(np.float32)
            self._sums[f"short-{s}"] = self.g.running(col_pair, sh, is_d).astype(np.float32)

        # Multi-memory context-aware running sums for all 13 primary skills (Stage 1!)
        allowed = self.opponent_allowed(self.opponent, self.day)
        usual = self.league_rates(pair, self.day)
        rivals = self.team_rating_asof(self.opponent, self.day, self.season)
        again = np.array(
            [
                int(t) * 100_000 + int(d) in self.again_set
                for t, d in zip(self.team, self.day, strict=True)
            ],
            dtype=np.float64,
        )
        theirs = np.array(
            [
                int(o) * 100_000 + int(d) in self.again_set
                for o, d in zip(self.opponent, self.day, strict=True)
            ],
            dtype=np.float64,
        )
        self._skill_game_ctx = (allowed, usual, rivals, again, theirs)

        for i, s in enumerate(PRIMARY_SKILLS):
            n_a, of_a, unit = self.stat[s]
            x = np.column_stack(
                [
                    n_a,
                    of_a,
                    of_a * allowed[:, i] / unit,
                    of_a * (self.home - 0.5),
                    of_a * usual[:, i],
                    of_a * self.playoffs,
                    of_a * again,
                    of_a * theirs,
                    of_a * rivals[:, 0],
                    of_a * rivals[:, 1],
                ]
            )
            blocks = [
                self.g.running(x, h, is_d).astype(np.float32)
                for is_d, hs in SKILL_MEMORIES.items()
                for h in hs
            ]
            self._sums[f"mem-{s}"] = np.hstack(blocks)

        time_m = np.column_stack([self.mins, np.ones(len(self.player), dtype=np.float64)])
        self._sums["minutes-30"] = self.g.running(time_m, 30.0, True).astype(np.float32)
        self._sums["minutes-400"] = self.g.running(time_m, 400.0, True).astype(np.float32)
        for hg in (10.0, 40.0, 150.0):
            self._sums[f"minutes-g{int(hg)}"] = self.g_games.running(time_m, hg, False).astype(
                np.float32
            )
        self._sums["seen"] = self.g.running(self.off[:, None], 1e12, False).astype(np.float32)

    def _build_hidden_counts(self) -> tuple[list[str], Floats, NDArray[np.int8]]:
        """Build strictly causally scaled tracking, hustle, PBP shot-zone, and matchup counts."""
        n = len(self.player)
        items: list[tuple[str, Floats, Floats, int]] = []  # (name, num, den, group_id)

        def _add(
            name: str, num: Floats, den: Floats, grp: int, scale_ref: Floats | None = None
        ) -> None:
            ok = np.isfinite(num) & np.isfinite(den) & (den > 0.0)
            n_c = np.where(ok, num, 0.0)
            d_c = np.where(ok, den, 0.0)
            if scale_ref is not None:
                n_c = causal_unit_scale(n_c, np.where(ok, scale_ref, 0.0), self.day, self.season)
            items.append((name, n_c, d_c, grp))

        # 1. Core non-box counts already cleaned in rows.npz (rim/mid, tracking, hustle, fouls)
        # Note: apply causal_unit_scale on tracking/hustle/matchup feeds that drift across seasons!
        for name, stat_k, grp, do_scale in (
            ("rim_rate", "rim_rate", 1, False),
            ("rim_pct", "rim_pct", 1, False),
            ("mid_rate", "mid_rate", 1, False),
            ("mid_pct", "mid_pct", 1, False),
            ("fouls", "fouls", 1, False),
            ("touches", "touches", 1, True),
            ("passes", "passes", 1, True),
            ("second_assists", "second_assists", 1, True),
            ("screen_assists", "screen_assists", 1, True),
            ("oreb_chances", "oreb_chances", 1, True),
            ("oreb_won", "oreb_won", 1, False),
            ("dreb_chances", "dreb_chances", 1, True),
            ("dreb_won", "dreb_won", 1, False),
            ("rim_defended", "rim_defended", 1, True),
            ("rim_allowed", "rim_allowed", 1, False),
            ("contested", "contested", 1, True),
            ("deflections", "deflections", 1, True),
            ("box_outs", "box_outs", 1, True),
            ("guarded_usage", "guarded_usage", 3, True),
            ("guarded_points", "guarded_points", 3, True),
            ("guarded_two_pct", "guarded_two_pct", 3, False),
            ("guarded_three_pct", "guarded_three_pct", 3, False),
            ("guarded_turnovers", "guarded_turnovers", 3, True),
        ):
            nk, dk = f"n_{stat_k}", f"d_{stat_k}"
            if nk in self.r and dk in self.r:
                nv = self.r[nk].astype(np.float64)
                dv = self.r[dk].astype(np.float64)
                _add(name, nv, dv, grp, scale_ref=dv if do_scale else None)

        # 2. Extra hustle + tracking breakdown (contested 2pt/3pt/FG, uncontested FG, rim defense,
        #    FT assists, distance, charges, off/def box-outs, loose balls)
        if self.sources.hustle_path.exists():
            trk_cols = (
                "trk_touches",
                "trk_distance",
                "trk_free_throw_assists",
                "trk_contested_field_goals_made",
                "trk_contested_field_goals_attempted",
                "trk_uncontested_field_goals_made",
                "trk_uncontested_field_goals_attempted",
                "trk_defended_at_rim_field_goals_made",
                "trk_defended_at_rim_field_goals_attempted",
            )
            hus_cols = (
                "hus_contested_shots",
                "hus_contested_shots_2pt",
                "hus_contested_shots_3pt",
                "hus_charges_drawn",
                "hus_screen_assist_points",
                "hus_offensive_box_outs",
                "hus_defensive_box_outs",
                "hus_loose_balls_recovered_offensive",
                "hus_loose_balls_recovered_defensive",
            )
            all_h = (*trk_cols, *hus_cols)
            with duckdb.connect(config={"threads": 4}) as db:
                h = db.execute(
                    f"SELECT game_id::BIGINT * {GAME_MUL} + person_id::BIGINT AS k, {', '.join(all_h)} "
                    f"FROM read_parquet(?) WHERE game_date <= make_date(?, 10, 12)",
                    [str(self.sources.hustle_path), self.cfg.max_season_end],
                ).fetchnumpy()
            at = _rows_of(np.asarray(h["k"], dtype=np.int64), self.gid_pid)
            hv = {
                c: np.where(at >= 0, np.ma.filled(h[c].astype(np.float64), np.nan)[at], np.nan)
                for c in all_h
            }
            # Patch live 2026-27 tracking JSONs ONLY when max_season_end >= 2027 (zero 2027 read in DEV!)
            if self.cfg.max_season_end >= 2027 and self.sources.late_tracking_dir.exists():
                camel_map = {
                    c: c.removeprefix("trk_").split("_")[0]
                    + "".join(w.capitalize() for w in c.removeprefix("trk_").split("_")[1:])
                    for c in trk_cols
                }
                l_keys: list[int] = []
                l_vals: list[list[float]] = []
                c_fields = [camel_map[c] for c in trk_cols]
                for jf in sorted(self.sources.late_tracking_dir.glob("*.json")):
                    box = json.loads(jf.read_text()).get("boxScorePlayerTrack") or {}
                    gid_j = int(box.get("gameId", 0))
                    for side in ("homeTeam", "awayTeam"):
                        for pl in (box.get(side) or {}).get("players", []):
                            st_d = pl.get("statistics") or {}
                            l_keys.append(gid_j * GAME_MUL + int(pl["personId"]))
                            l_vals.append([float(st_d.get(f) or 0.0) for f in c_fields])
                if l_keys:
                    at_l = _rows_of(np.asarray(l_keys, dtype=np.int64), self.gid_pid)
                    lv = np.asarray(l_vals, dtype=np.float64)
                    hit_l = at_l >= 0
                    for j_c, c_nm in enumerate(trk_cols):
                        hv[c_nm] = np.where(hit_l, lv[np.maximum(at_l, 0), j_c], hv[c_nm])

            _, g_inv = np.unique(self.game, return_inverse=True)
            has_t_game = np.bincount(g_inv, np.nan_to_num(hv["trk_touches"]))[g_inv] > 0.0
            has_h_game = np.bincount(g_inv, np.nan_to_num(hv["hus_contested_shots"]))[g_inv] > 0.0

            # Rim defense (causally unit-scaled to box rim tries, preserving made/tries ratio!)
            rim_t_obs = (
                has_t_game
                & np.isfinite(hv["trk_defended_at_rim_field_goals_attempted"])
                & np.isfinite(hv["trk_defended_at_rim_field_goals_made"])
                & (self.season >= 2014)
            )
            rim_tries_raw = np.where(
                rim_t_obs, hv["trk_defended_at_rim_field_goals_attempted"], 0.0
            )
            rim_made_raw = np.where(rim_t_obs, hv["trk_defended_at_rim_field_goals_made"], 0.0)
            box_rim = np.where(
                rim_t_obs, np.nan_to_num(self.r["n_rim_rate"]).astype(np.float64), 0.0
            )
            rim_tries_sc = causal_unit_scale(rim_tries_raw, box_rim, self.day, self.season)
            rim_made_sc = np.where(
                rim_tries_raw > 1e-9,
                rim_made_raw * (rim_tries_sc / np.maximum(rim_tries_raw, 1e-9)),
                0.0,
            )
            _add(
                "trk_rim_tries_ag",
                np.where(rim_t_obs, rim_tries_sc, np.nan),
                np.where(rim_t_obs, self.dfn, np.nan),
                1,
            )
            _add(
                "trk_rim_made_ag",
                np.where(rim_t_obs, rim_made_sc, np.nan),
                np.where(rim_t_obs, self.dfn, np.nan),
                1,
            )

            # Extra tracking rates (contested/uncontested shooting, FT assists, distance)
            for cname, num_c, den_a, do_sc in (
                ("trk_ft_ast", "trk_free_throw_assists", self.off, True),
                ("trk_dist", "trk_distance", self.avg_poss, True),
                ("trk_cont_fga", "trk_contested_field_goals_attempted", self.off, True),
                ("trk_uncont_fga", "trk_uncontested_field_goals_attempted", self.off, True),
            ):
                obs = has_t_game & np.isfinite(hv[num_c]) & (self.season >= 2014)
                _add(
                    cname,
                    np.where(obs, hv[num_c], np.nan),
                    np.where(obs, den_a, np.nan),
                    1,
                    scale_ref=np.where(obs, den_a, np.nan) if do_sc else None,
                )
            for cname, num_c, den_c in (
                (
                    "trk_cont_fgpct",
                    "trk_contested_field_goals_made",
                    "trk_contested_field_goals_attempted",
                ),
                (
                    "trk_uncont_fgpct",
                    "trk_uncontested_field_goals_made",
                    "trk_uncontested_field_goals_attempted",
                ),
            ):
                obs = (
                    has_t_game
                    & np.isfinite(hv[num_c])
                    & np.isfinite(hv[den_c])
                    & (self.season >= 2014)
                )
                _add(cname, np.where(obs, hv[num_c], np.nan), np.where(obs, hv[den_c], np.nan), 1)

            for cname, src_c, den_a, era_y in (
                ("hus_contest_2pt", "hus_contested_shots_2pt", self.dfn, 2016),
                ("hus_contest_3pt", "hus_contested_shots_3pt", self.dfn, 2016),
                ("hus_charges", "hus_charges_drawn", self.dfn, 2016),
                ("hus_off_boxouts", "hus_offensive_box_outs", self.off, 2018),
                ("hus_def_boxouts", "hus_defensive_box_outs", self.dfn, 2018),
                ("hus_loose_off", "hus_loose_balls_recovered_offensive", self.off, 2018),
                ("hus_loose_def", "hus_loose_balls_recovered_defensive", self.dfn, 2018),
            ):
                obs = has_h_game & np.isfinite(hv[src_c]) & (self.season >= era_y)
                _add(
                    cname,
                    np.where(obs, hv[src_c], np.nan),
                    np.where(obs, den_a, np.nan),
                    1,
                    scale_ref=np.where(obs, den_a, np.nan),
                )

        # 3. PBP shot-zone & play-type counts (plays.npy, 2011..2027)
        if self.sources.plays_path.exists():
            a = np.load(self.sources.plays_path)
            p_key = a[:, 0].astype(np.int64) * GAME_MUL + a[:, 1].astype(np.int64)
            at_p = _rows_of(p_key, self.gid_pid)
            q = np.where((at_p >= 0)[:, None], a[np.maximum(at_p, 0), 2:], 0.0)
            have_g = np.isin(self.game, np.unique(a[:, 0]).astype(np.int64))
            played_off = np.where(have_g, self.off, np.nan)
            w = {k: q[:, i] for i, k in enumerate(PLAYS_COLS)}
            assisted = sum(w[f"{z}_assisted"] for z in ZONES)
            made_all = sum(w[f"{z}_made"] for z in ZONES)
            _add("pbp_assisted_shots", np.where(have_g, assisted, np.nan), played_off, 1)
            _add(
                "pbp_unassisted_shots", np.where(have_g, made_all - assisted, np.nan), played_off, 1
            )
            _add("pbp_pullup_twos", np.where(have_g, w["pullup_twos_made"], np.nan), played_off, 1)
            _add("pbp_off_fouls", np.where(have_g, w["offensive_fouls"], np.nan), played_off, 1)
            _add(
                "pbp_fouls_off_shots", np.where(have_g, w["fouls_off_shots"], np.nan), played_off, 1
            )
            _add(
                "pbp_dead_tov",
                np.where(have_g, np.maximum(w["turnovers"] - w["live_turnovers"], 0.0), np.nan),
                played_off,
                1,
            )
            _add("pbp_live_tov", np.where(have_g, w["live_turnovers"], np.nan), played_off, 1)
            for z_nm in ("corner", "above", "short", "long"):
                zt = np.where(have_g, w[f"{z_nm}_tries"], np.nan)
                zm = np.where(have_g, w[f"{z_nm}_made"], np.nan)
                _add(f"pbp_{z_nm}_tries", zt, played_off, 1)
                _add(f"pbp_{z_nm}_pct", zm, zt, 1)

        # 4. Cleaned 2018-27 Matchup Pairs (pairs.npz, strictly filtered to max_season_end!)
        self._pairs_o = np.empty(0, dtype=np.int64)
        self._pairs_d = np.empty(0, dtype=np.int64)
        self._pairs_poss = np.empty(0, dtype=np.float64)
        if self.sources.pairs_path.exists():
            with np.load(self.sources.pairs_path) as pz:
                o_raw = self._played_remap[pz["o"]]
                d_raw = self._played_remap[pz["d"]]
                ok_p = (o_raw >= 0) & (d_raw >= 0)
                po = o_raw[ok_p]
                pd_i = d_raw[ok_p]
                pp = pz["possessions"][ok_p].astype(np.float64)
                self._pairs_o = po
                self._pairs_d = pd_i
                self._pairs_poss = pp

                on_raw = np.bincount(pd_i, weights=pp, minlength=n)
                have_m = np.isin(self.game, np.unique(self.game[on_raw > 0.0]))
                on_sc = causal_unit_scale(
                    on_raw, np.where(have_m, self.dfn, 0.0), self.day, self.season
                )
                on_den = np.where(have_m & (on_sc > 0.0), on_sc, np.nan)

                two_a = self.stat["p_fg2a_100"][0]
                three_a = self.stat["p_fg3a_100"][0]
                box_refs = {
                    "fga": two_a + three_a,
                    "threes": three_a,
                    "fta": self.stat["p_fta_100"][0],
                    "assists": self.stat["p_ast_100"][0],
                    "turnovers": self.stat["p_tov_100"][0],
                }
                for col_k, ref_b in box_refs.items():
                    raw_c = np.bincount(
                        pd_i, weights=pz[col_k][ok_p].astype(np.float64), minlength=n
                    )
                    sc_c = causal_unit_scale(
                        raw_c, np.where(have_m, ref_b, 0.0), self.day, self.season
                    )
                    _add(f"mu_guarded_{col_k}", np.where(have_m, sc_c, np.nan), on_den, 3)

                # Guarded opponent static traits (height t0, center t3, guard t4)
                traits_all = self.r["traits"].astype(np.float64)
                for t_nm, tj in (("height", 0), ("center", 3), ("guard", 4)):
                    w_t = np.bincount(pd_i, weights=pp * traits_all[po, tj], minlength=n)
                    _add(
                        f"mu_guarded_{t_nm}",
                        np.where(have_m, w_t, np.nan),
                        np.where(have_m, on_raw, np.nan),
                        3,
                    )

        names = [it[0] for it in items]
        groups = np.array([it[3] for it in items], dtype=np.int8)
        mat = np.zeros((n, 2 * len(items)), dtype=np.float64)
        for i, (_, nv, dv, _) in enumerate(items):
            mat[:, 2 * i] = nv
            mat[:, 2 * i + 1] = dv
        return names, mat, groups

    def _build_hidden_running_sums(self) -> None:
        """Compute post-game running sums (250, 1000 & 4000 poss) + causal daily league rates."""
        x = self.hidden_counts
        for half in (250.0, 1000.0, 4000.0):
            self._sums[f"hidden-{int(half)}"] = self.g.running(x, half, False).astype(np.float32)

        # Causal league rate on every day up to max_day + 30
        max_d = int(np.max(self.day)) + 30
        self._hidden_day_grid = np.arange(max_d, dtype=np.int64)
        self._hidden_league_rate = self.league_rates(
            x, self._hidden_day_grid, window_days=365
        ).astype(np.float32)
        # Typical opportunity per defensive possession (from steady or earliest active seasons)
        of_all = x[:, 1::2]
        per = np.ones(len(self.hidden_names), dtype=np.float64)
        for j in range(len(self.hidden_names)):
            col = of_all[:, j]
            pos = col > 0.0
            if pos.any():
                # Use earliest 3 seasons where this stat is active (or steady) so zero future leak!
                s_act = np.unique(self.season[pos])
                ref_m = pos & np.isin(self.season, s_act[: min(3, len(s_act))])
                per[j] = float(col[ref_m].sum() / max(float(self.dfn[ref_m].sum()), 1.0))
        self._hidden_per = per

    def _init_enrich_lookup(self) -> None:
        """Load strictly causal enrich_v2 pre-NBA & prior-season tracking features <= max_season_end."""
        self.enrich_cols: list[str] = [
            *ENRICH_PRENBA_COLS,
            *(c for c, _ in ENRICH_PRIOR_TRACKING_COLS),
        ]
        self._enrich_key = np.empty(0, dtype=np.int64)
        self._enrich_pid = np.empty(0, dtype=np.int64)
        self._enrich_vals = np.empty((0, len(self.enrich_cols)), dtype=np.float32)

        ep = self.sources.upstream_dir / "enrich_v2_2027.parquet"
        if not self.cfg.use_enrich_block or not ep.exists():
            return

        sel_cols = ", ".join(f"CAST(coalesce({c}, 0.0) AS DOUBLE) AS {c}" for c in self.enrich_cols)
        with duckdb.connect(config={"threads": 4}) as db:
            df = db.execute(
                f"""
                SELECT season_end::BIGINT AS season_end,
                       player_id::BIGINT AS player_id,
                       date_diff('day', DATE '1990-01-01', game_date::DATE)::BIGINT AS day,
                       {sel_cols}
                FROM read_parquet(?)
                WHERE season_end BETWEEN ? AND ?
                ORDER BY player_id, day
                """,
                [str(ep), self.cfg.first_season_end, self.cfg.max_season_end],
            ).df()
        if df.empty:
            return
        # Keep only one row per (player_id, season_end): the earliest recorded day of that
        # season, gated to become visible strictly on the NEXT day (valid_day = day + 1).
        # Because undrafted/call-up players may receive their first enrich_v2 row only on the
        # day they first play, setting valid_day = day + 1 prevents both backdating future
        # participation to opening day and any same-day participation leakage.
        s_first = df.groupby(["player_id", "season_end"], as_index=False).first()
        s_first["valid_day"] = s_first["day"].astype(np.int64) + 1
        s_first = s_first.sort_values(["player_id", "valid_day"]).reset_index(drop=True)

        # Era-gate prior-season tracking columns (zero before feed era!)
        vals = s_first[self.enrich_cols].to_numpy(dtype=np.float64, copy=True)
        s_arr = s_first["season_end"].to_numpy(dtype=np.int64)
        n_pre = len(ENRICH_PRENBA_COLS)
        for j, (_, era_y) in enumerate(ENRICH_PRIOR_TRACKING_COLS):
            vals[s_arr < era_y, n_pre + j] = 0.0

        # Strictly causal standardization: standardize each season s using ONLY seasons < s
        # (for the earliest active season of a column, use 0 so zero future stats leak!).
        std_vals = np.zeros_like(vals)
        seasons_u = np.unique(s_arr)
        for j in range(vals.shape[1]):
            col = vals[:, j]
            for s in seasons_u.tolist():
                cur = s_arr == s
                past = (s_arr < s) & (col != 0.0)
                if int(past.sum()) >= 30:
                    mu = float(col[past].mean())
                    sd = float(col[past].std())
                    if sd > 1e-6:
                        nz = cur & (col != 0.0)
                        std_vals[nz, j] = np.clip((col[nz] - mu) / sd, -4.0, 4.0)

        self._enrich_pid = s_first["player_id"].to_numpy(dtype=np.int64)
        self._enrich_key = self._enrich_pid * 100_000 + s_first["valid_day"].to_numpy(
            dtype=np.int64
        )
        self._enrich_vals = std_vals.astype(np.float32)

    def lookup_enrich(self, ids: Ints, day: int) -> Floats:
        """Return strictly pre-season causally standardized enrich_v2 features on ``day``."""
        if len(self._enrich_key) == 0:
            return np.zeros((len(ids), len(self.enrich_cols)), dtype=np.float64)
        want = ids * 100_000 + int(day)
        at = np.searchsorted(self._enrich_key, want, side="right") - 1
        ok = (at >= 0) & (self._enrich_pid[np.maximum(at, 0)] == ids)
        out = np.zeros((len(ids), len(self.enrich_cols)), dtype=np.float64)
        out[ok] = self._enrich_vals[at[ok]]
        return out

    def load_season_panel_days(
        self,
        season_end: int,
        all_ids: Ints,
        *,
        use_leverage: bool | None = None,
        defense_xpts_blend: float | None = None,
    ) -> dict[int, ed.Day]:
        """Build ``epm_daily.day_pieces`` for one season strictly <= max_season_end."""
        require_admissible_season(season_end, phase=self.cfg.phase)
        if season_end > self.cfg.max_season_end:
            raise ValueError(
                f"Season {season_end} exceeds max_season_end {self.cfg.max_season_end}"
            )
        p = self.sources.panels_dir / f"{season_end - 1}.npz"
        if not p.exists():
            return {}
        lev = self.cfg.use_leverage if use_leverage is None else use_leverage
        xb = self.cfg.defense_xpts_blend if defense_xpts_blend is None else defense_xpts_blend
        with np.load(p) as z:
            q = {k: z[k] for k in z.files}
        order = np.argsort(q["day"], kind="stable")
        place = np.empty(len(order), dtype=np.int64)
        place[order] = np.arange(len(order))
        line = np.argsort(place[q["idx"]], kind="stable")
        c = q["ctx"][order]
        margin_col = (c[:, 1] / 10.0) if lev else np.zeros(len(order), dtype=np.float64)
        context = np.column_stack([c[:, 0], margin_col, ~q["reg"][order]]).astype(np.float64)
        y_raw = q["Y"][order].astype(np.float64)
        y_off = y_raw[:, 0]
        if xb > 0.0 and y_raw.shape[1] >= 3:
            y_def = (1.0 - xb) * y_raw[:, 1] + xb * y_raw[:, 2]
        else:
            y_def = y_raw[:, 1]
        points = np.column_stack([y_off, y_def])
        seats = np.concatenate(
            [
                np.searchsorted(all_ids, q["off"]),
                len(all_ids) + np.searchsorted(all_ids, q["defn"]),
            ],
            axis=1,
        )
        days = ed.day_pieces(
            q["day"][order].astype(np.int64) - EPOCH_1990,
            context,
            points,
            place[q["idx"]][line],
            q["base"][line].astype(np.float64),
            seats[line],
        )
        return {
            d: ed.Day(dp.columns, dp.gram.astype(np.float64), dp.right.astype(np.float64))
            for d, dp in days.items()
        }

    def all_panel_player_ids(self) -> Ints:
        """Sorted unique player IDs appearing in admissible seasons' possession panels."""
        ids: set[int] = set()
        for y in range(self.cfg.first_season_end, self.cfg.max_season_end + 1):
            p = self.sources.panels_dir / f"{y - 1}.npz"
            if p.exists():
                with np.load(p) as z:
                    ids.update(np.unique(z["off"]).tolist())
                    ids.update(np.unique(z["defn"]).tolist())
        return np.array(sorted(ids), dtype=np.int64)

    def get_sum(self, name: str) -> np.ndarray:
        return self._sums[name]

    def attach_pass1_company(self, pass1_ratings: pd.DataFrame) -> None:
        """Attach strictly causal Pass-2 company-kept + matchup-quality sums from Pass-1 ratings."""
        n = len(self.player)
        cols_r = ["day", "player_id", "off", "def"]
        has_pts = "p_pts_100" in pass1_ratings.columns
        if has_pts:
            cols_r.append("p_pts_100")
        r = pass1_ratings[cols_r].sort_values(["player_id", "day"])
        r_key = r["player_id"].to_numpy(np.int64) * 100_000 + r["day"].to_numpy(np.int64)
        r_pid = r["player_id"].to_numpy(np.int64)
        r_val = r[["off", "def"]].to_numpy(np.float64)
        r_pts = r["p_pts_100"].to_numpy(np.float64) if has_pts else np.full(len(r), 16.0)

        def _lookup_r(pids_arr: Ints, days_arr: Ints) -> tuple[Floats, Floats]:
            want = pids_arr * 100_000 + days_arr
            at = np.searchsorted(r_key, want, side="right") - 1
            ok = (at >= 0) & (r_pid[np.maximum(at, 0)] == pids_arr)
            od = np.where(ok[:, None], r_val[np.maximum(at, 0)], np.array([-1.8, -0.4]))
            pts_v = np.where(ok, r_pts[np.maximum(at, 0)], 16.0)
            return od, pts_v

        # 1. Lineup company-kept from cleaned panels (opponents O/D, teammates O/D)
        # 8 stats: opp_def, tm_off, opp_off, tm_def, guarded_off, guarded_star, guarded_pts, guarded_by_def
        comp = np.zeros((n, 2 * 8), dtype=np.float64)
        for s in range(self.cfg.first_season_end, self.cfg.max_season_end + 1):
            p = self.sources.panels_dir / f"{s - 1}.npz"
            if not p.exists():
                continue
            with np.load(p) as z:
                idx = z["idx"]
                day_p = (z["day"].astype(np.int64) - EPOCH_1990)[idx]
                w_p = z["base"].astype(np.float64)
                off_p = z["off"].astype(np.int64)
                def_p = z["defn"].astype(np.int64)

            keys_o = off_p * 100_000 + day_p[:, None]
            keys_d = def_p * 100_000 + day_p[:, None]
            all_k = np.concatenate([keys_o, keys_d], axis=1)
            u_k, inv = np.unique(all_k, return_inverse=True)
            inv = inv.reshape(len(day_p), 10)
            u_pids = u_k // 100_000
            u_days = u_k % 100_000
            u_r, _ = _lookup_r(u_pids, u_days)

            o_r = u_r[inv[:, :5]]
            d_r = u_r[inv[:, 5:]]
            opp_d_m = d_r[:, :, 1].mean(axis=1)
            opp_o_m = o_r[:, :, 0].mean(axis=1)
            tm_o_sum = o_r[:, :, 0].sum(axis=1)
            tm_d_sum = d_r[:, :, 1].sum(axis=1)

            row_at = _rows_of(self.g.key, u_k)
            for j in range(5):
                me_o = row_at[inv[:, j]]
                m_ok = me_o >= 0
                if m_ok.any():
                    ro = me_o[m_ok]
                    wo = w_p[m_ok]
                    np.add.at(comp[:, 0], ro, wo * opp_d_m[m_ok])
                    np.add.at(comp[:, 1], ro, wo)
                    np.add.at(comp[:, 2], ro, wo * (tm_o_sum[m_ok] - o_r[m_ok, j, 0]) / 4.0)
                    np.add.at(comp[:, 3], ro, wo)
                me_d = row_at[inv[:, 5 + j]]
                d_ok = me_d >= 0
                if d_ok.any():
                    rd = me_d[d_ok]
                    wd = w_p[d_ok]
                    np.add.at(comp[:, 4], rd, wd * opp_o_m[d_ok])
                    np.add.at(comp[:, 5], rd, wd)
                    np.add.at(comp[:, 6], rd, wd * (tm_d_sum[d_ok] - d_r[d_ok, j, 1]) / 4.0)
                    np.add.at(comp[:, 7], rd, wd)

        # 2. Matchup-weighted guarded opponent offense, guarded star, guarded pts, & guarded-by defense (2018+)
        if len(self._pairs_o) > 0:
            po_r, po_pts = _lookup_r(self.player[self._pairs_o], self.day[self._pairs_o])
            pd_r, _ = _lookup_r(self.player[self._pairs_d], self.day[self._pairs_d])
            pp = self._pairs_poss
            pd_i = self._pairs_d
            po_i = self._pairs_o
            comp[:, 8] = np.bincount(pd_i, weights=pp * po_r[:, 0], minlength=n)
            comp[:, 9] = np.bincount(pd_i, weights=pp, minlength=n)
            comp[:, 10] = np.bincount(
                pd_i, weights=pp * (po_r[:, 0] > 2.0).astype(np.float64), minlength=n
            )
            comp[:, 11] = comp[:, 9]
            comp[:, 12] = np.bincount(pd_i, weights=pp * po_pts, minlength=n)
            comp[:, 13] = comp[:, 9]
            comp[:, 14] = np.bincount(po_i, weights=pp * pd_r[:, 1], minlength=n)
            comp[:, 15] = np.bincount(po_i, weights=pp, minlength=n)

        self.company_names = [
            "ck_opp_def",
            "ck_tm_off",
            "ck_opp_off",
            "ck_tm_def",
            "ck_guarded_off",
            "ck_guarded_star",
            "ck_guarded_pts",
            "ck_guarded_by_def",
        ]
        for half in (250.0, 1000.0, 4000.0):
            self._sums[f"company-{int(half)}"] = self.g.running(comp, half, False).astype(
                np.float32
            )
        self._company_league_rate = self.league_rates(
            comp, self._hidden_day_grid, window_days=365
        ).astype(np.float32)
        of_c = comp[:, 1::2]
        per_c = np.ones(len(self.company_names), dtype=np.float64)
        for j in range(len(self.company_names)):
            col = of_c[:, j]
            pos = col > 0.0
            if pos.any():
                s_act = np.unique(self.season[pos])
                ref_m = pos & np.isin(self.season, s_act[: min(3, len(s_act))])
                per_c[j] = float(col[ref_m].sum() / max(float(self.dfn[ref_m].sum()), 1.0))
        self._company_per = per_c
