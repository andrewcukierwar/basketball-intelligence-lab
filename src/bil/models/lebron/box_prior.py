"""Role-padded box prior (boxBRON) for the LEBRON reference (#316, spec §3.2 and §4).

Inputs per player and window are box counts from the pinned logs (regular season and playoffs,
as #315), team possessions on court (box ``poss``), and games started from the pilot's opening
lineups. Each rate is stabilized by Medvedovsky padding (S7):

    padded = (count + X·μ) / (denominator + X)

with per-possession rates (denominator: possessions) and shooting percentages (denominator:
attempts). Points are rebuilt from padded shooting components, 2·FG2A·FG2% + 3·FG3A·FG3% +
FTA·FT% (**Inferred**). Pace-adjusted per-36 inputs are padded per-possession rates times the
league's possessions per 36 player-minutes (**Inferred**: per-36 at league pace).

Padding variants:

- (ii) **primary**: X per archetype, re-estimated by S7's rest-of-season criterion on the
  parent's ended seasons, with archetype μ (**Inferred**, S9 + S7).
- (i) S7's league-wide X with archetype μ; (iii) S7's X with league μ; (iv) unpadded.

For mixed membership, μ = Σ p_k μ_k (**Inferred**, spec §3.3) and X = Σ p_k X_k (**Original**).
``lebron-classic`` uses #315's classic roles; ``lebron-2026`` uses its archetype probabilities.

Box mappings:

- ``lebron-classic``: the documented boxPIPM coefficients (S5) on GS%² and the per-36 inputs,
  not refit.
- ``lebron-2026``: possession-weighted ridge per side on side-relevant padded inputs, fit on
  #28's independent RAPM targets (**Original**). The ridge penalty is chosen on DARKO M9.4's
  development folds (2021, 2022; contiguous reference). Dated parents: an output season *s* uses
  the fit at the latest extended-reference origin that closes season *s*−1 or earlier, so no
  output uses targets from its own or later seasons. Seasons before 2006–07 have no 2026 prior.

Both clocks share one core (``evaluate``):

- Descriptive: season totals, same-season archetype μ and the season's descriptive roles.
- As-of: for each game, the player's earlier games that season; μ_k from the previous season
  (descriptive roles) plus this season's earlier games (each player's latest as-of membership);
  league rates, pace, team ratings and centering from earlier games only. Starts on 2005–06,
  with #315's as-of roles.

Every box value is re-centered to a possession-weighted league mean of 0 per side, season (or
as-of date) and arm (**Original**); ``*_raw`` columns are the off switch. A BPM-style team
adjustment of the primary prior is an ablation (``*_team``; **Experimental**).

**Aligned build (#382, Experimental).** ``--aligned`` reads #382's aligned roles build and
changes four things; the default build is unchanged:

- Archetype pooling uses one centroid basis. The (ii) X fit pools the parent window's seasons
  as re-scored under parent *s*, and the as-of μ_k adds the previous season under parent *s*.
- The ridge normalizes possession weights to sum 1, so α means the same at every sample size,
  and its grid excludes α = 0. The offense ridge drops ``pts``, which is rebuilt from the
  shooting inputs it sits beside; with it, the development folds choose near-OLS and the
  shooting percentages take negative weights.
- Early in an as-of season, per-36 pace and the league GS% are padded toward the previous
  season (``PER36_PAD_MINUTES``, ``GS_PAD_APPEARANCES``).
- Centering adds ``CENTER_PAD_POSS`` pseudo-possessions spread over the players seen so far by
  their previous-season possessions. It no longer jumps from opening day's weights to the
  first night's players alone.

These constants are **Original** and not tuned.

**Smoothed candidate (#392, Experimental).** ``--smoothed`` isolates two of #382's changes on
the default (v3) roles: the early-season padding of pace, GS% and centering above, and a
``lebron-2026`` offense ridge that keeps ``pts`` and the attempts but drops the shooting
percentages (``SMOOTHED_SIDE_INPUTS``), with the default mean-1 weights and α grid. It is
promoted only if it beats v3 on development folds (``rapm.compare_priors``).

**Smoothing-only candidate (#395, Experimental).** ``--smoothing-only`` keeps just the
early-season padding of pace, GS% and centering from ``--smoothed``; the ridge, its inputs
(shooting percentages included) and its α grid are the default build's. ``lebron-classic`` uses
no ridge, so its columns match ``--smoothed``. Checked by ``lebron.followups prior``.

No LEBRON value or EPM output is read or fit.

Usage:
    python -m bil.models.lebron.box_prior --out data/processed/lebron-box-prior-v1 \\
        --summary docs/research/lebron-box-prior-v1.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.lebron import roles
from bil.models.lebron.luck import BOX_PINS, _quote, _sha256, _verify, season_sources

FloatArray = NDArray[np.float64]

CONTRACT = "lebron-box-prior-issue-316-v1"
ROLES_BUILD = Path("data/processed/lebron-roles-v3")
ROLES_MANIFEST_SHA256 = "7dfa280f6d24698b60596cf46582738c7b3b09a8e9434b14774ef14a5ab893ed"
TARGETS = Path("data/processed/rapm_targets/issue-28-v1")
TARGETS_MANIFEST_SHA256 = "40fcfba98a3a243377612292d59860541a710a5be902011ec03ec276118fe043"
MIN_TARGET_POSSESSIONS = 250  # as #30 and DARKO M9.4
K = roles.K
CONFIGS = ("classic", "2026")
VARIANTS = ("ii", "i", "iii", "iv")

# Padded statistics: (name, numerator, denominator, S7 X).
PADDED: tuple[tuple[str, str, str, float], ...] = (
    ("fg2a", "fg2a", "poss", 68.39),
    ("fg3a", "fg3a", "poss", 29.29),
    ("fta", "fta", "poss", 197.58),
    ("ast", "ast", "poss", 55.57),
    ("trb", "trb", "poss", 60.52),
    ("stl", "stl", "poss", 632.61),
    ("blk", "blk", "poss", 151.22),
    ("tov", "tov", "poss", 425.69),
    ("pf", "pf", "poss", 218.92),
    ("fg2_pct", "fg2m", "fg2a", 127.33),
    ("fg3_pct", "fg3m", "fg3a", 242.61),
    ("ft_pct", "ftm", "fta", 24.11),
)
STATS = tuple(p[0] for p in PADDED)
S7_X = np.array([p[3] for p in PADDED])
COUNTS = ("fg2m", "fg2a", "fg3m", "fg3a", "ftm", "fta", "ast", "trb", "stl", "blk", "tov", "pf")
X_GRID = np.geomspace(1.0, 30_000.0, 61)

# Box inputs (pace-adjusted per 36, plus shooting percentages and GS%²).
INPUTS = (
    "gs2",
    "pts",
    "trb",
    "ast",
    "stl",
    "blk",
    "tov",
    "pf",
    "fta",
    "fg2a",
    "fg3a",
    "fg2_pct",
    "fg3_pct",
    "ft_pct",
)
# S5 boxPIPM (spec §3.2): input -> (OPI, DPI); intercepts separately.
BOX_PIPM = {
    "gs2": (0.632, 1.924),
    "pts": (1.144, 0.049),
    "trb": (0.143, 0.259),
    "ast": (0.705, 0.192),
    "stl": (0.597, 1.694),
    "blk": (-0.013, 1.393),
    "tov": (-1.695, -0.874),
    "pf": (-0.059, 0.251),
    "fta": (-0.308, 0.055),
    "fg2a": (-0.910, -0.191),
    "fg3a": (-0.612, -0.138),
}
BOX_PIPM_INTERCEPT = (-5.621, -3.521)
SIDE_INPUTS = {
    "off": (
        "pts",
        "fg2a",
        "fg3a",
        "fta",
        "ast",
        "tov",
        "trb",
        "fg2_pct",
        "fg3_pct",
        "ft_pct",
        "gs2",
    ),
    "def": ("stl", "blk", "trb", "pf", "gs2"),
}
RIDGE_ALPHAS = (0.0, 0.1, 1.0, 10.0, 100.0, 1000.0)
DEV_FOLDS = (2021, 2022)

# #382 aligned build (Experimental).
ALIGNED_CONTRACT = "lebron-box-prior-issue-382-aligned-v1"
ALIGNED_ROLES_BUILD = Path("data/processed/lebron-roles-v4-aligned")
ALIGNED_ROLES_MANIFEST_SHA256 = "b17f669bc31dc2822f3a3fbd6601d8bdc7450fdfe17d031a8eb0dbf3ab6adc32"
# Weights sum to 1, so these are α per unit of total weight; the grid excludes 0.
ALIGNED_RIDGE_ALPHAS = (1e-5, 3e-5, 1e-4, 3e-4, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3, 1.0)
ALIGNED_SIDE_INPUTS = {
    "off": tuple(c for c in SIDE_INPUTS["off"] if c != "pts"),
    "def": SIDE_INPUTS["def"],
}
# #392 isolated candidate (Experimental): #382's early-season smoothing with the v3 roles,
# and a 2026 offense ridge without the shooting percentages, whose information ``pts`` and
# the attempts already carry (pts = 2·fg2a·fg2% + 3·fg3a·fg3% + fta·ft%). Weights keep mean 1.
SMOOTHED_CONTRACT = "lebron-box-prior-issue-392-smoothed-v1"
SMOOTHED_SIDE_INPUTS = {
    "off": tuple(c for c in SIDE_INPUTS["off"] if not c.endswith("_pct")),
    "def": SIDE_INPUTS["def"],
}
# #395 isolated candidate (Experimental): the #392 early-season smoothing alone.
SMOOTHING_ONLY_CONTRACT = "lebron-box-prior-issue-395-smoothing-only-v1"
PER36_PAD_MINUTES = 7_200.0  # about 15 games of player-minutes
GS_PAD_APPEARANCES = 300.0  # about one night of player appearances
CENTER_PAD_POSS = 20_000.0  # about one night of player possessions


# --- Inputs -----------------------------------------------------------------------------------


@dataclass
class Season:
    """Player-game box rows for one season, sorted by player, date and game."""

    year: int
    player: NDArray[np.int64]
    game: NDArray[np.str_]
    day: NDArray[np.datetime64]
    team: NDArray[np.str_]
    minutes: FloatArray
    poss: FloatArray
    started: FloatArray  # 1, 0, or NaN when the opening lineup is unknown
    counts: FloatArray  # (rows, len(COUNTS))
    team_games: dict[str, Any]


def _prefixes() -> str:
    return "(" + ", ".join(_quote(p) for p in roles.ROLE_GAME_PREFIXES) + ")"


def load_season(
    db: duckdb.DuckDBPyConnection, raw: Path, year: int, digests: dict[str, str]
) -> Season:
    snapshot, player_sha, team_sha = BOX_PINS[year]
    folder = raw / roles._label(year) / snapshot
    player, team = folder / "player_game_logs.parquet", folder / "team_game_logs.parquet"
    digests[str(player.relative_to(raw))] = _verify(player, player_sha)
    digests[str(team.relative_to(raw))] = _verify(team, team_sha)
    rows = db.execute(
        f"""
        SELECT player_id::BIGINT, lpad(game_id::VARCHAR, 10, '0') AS g, game_date::DATE,
          team_id::VARCHAR, min::DOUBLE, coalesce(poss, 0)::DOUBLE,
          (fgm - fg3m)::DOUBLE, (fga - fg3a)::DOUBLE, fg3m::DOUBLE, fg3a::DOUBLE, ftm::DOUBLE,
          fta::DOUBLE, ast::DOUBLE, (oreb + dreb)::DOUBLE, stl::DOUBLE, blk::DOUBLE, tov::DOUBLE,
          pf::DOUBLE
        FROM read_parquet({_quote(str(player))})
        WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) IN {_prefixes()} AND coalesce(min, 0) > 0
        ORDER BY 1, 3, 2
        """
    ).fetchall()
    cols = list(zip(*rows, strict=True))
    team_rows = db.execute(
        f"""
        SELECT lpad(t.game_id::VARCHAR, 10, '0'), t.game_date::DATE, t.team_id::VARCHAR,
          t.pts::DOUBLE, o.pts::DOUBLE, t.poss::DOUBLE, t.min::DOUBLE
        FROM read_parquet({_quote(str(team))}) t
        JOIN read_parquet({_quote(str(team))}) o
          ON o.game_id = t.game_id AND o.team_id = t.opp_team_id
        WHERE substr(lpad(t.game_id::VARCHAR, 10, '0'), 1, 3) IN {_prefixes()}
        ORDER BY 2, 1, 3
        """
    ).fetchall()
    tcols = list(zip(*team_rows, strict=True))
    return Season(
        year=year,
        player=np.asarray(cols[0], dtype=np.int64),
        game=np.asarray(cols[1]),
        day=np.asarray(cols[2], dtype="datetime64[D]"),
        team=np.asarray(cols[3]),
        minutes=np.asarray(cols[4], dtype=np.float64),
        poss=np.asarray(cols[5], dtype=np.float64),
        started=np.full(len(rows), np.nan),
        counts=np.column_stack([np.asarray(c, dtype=np.float64) for c in cols[6:]]),
        team_games={
            "game": np.asarray(tcols[0]),
            "day": np.asarray(tcols[1], dtype="datetime64[D]"),
            "team": np.asarray(tcols[2]),
            "pts": np.asarray(tcols[3], dtype=np.float64),
            "opp_pts": np.asarray(tcols[4], dtype=np.float64),
            "poss": np.asarray(tcols[5], dtype=np.float64),
        },
    )


def attach_starts(
    db: duckdb.DuckDBPyConnection, processed: Path, season: Season, digests: dict[str, str]
) -> None:
    """Mark starters from the pilot's opening lineups (period 1, first stint, clock zero)."""
    source = next(s for s in season_sources() if s.year == season.year)
    pilot = processed / source.label / source.pilot_build
    _verify(pilot / "manifest.json", source.pilot_manifest_sha256)
    listed = {
        a["filename"]: a["sha256"]
        for a in json.loads((pilot / "manifest.json").read_bytes())["output_artifacts"]
    }
    paths = {}
    for name in ("stint", "lineup"):
        paths[name] = pilot / f"{name}.parquet"
        digests[str(paths[name].relative_to(processed))] = _verify(
            paths[name], listed[f"{name}.parquet"]
        )
    lineups: dict[tuple[str, str], set[int]] = {}
    for gid, team, players in db.execute(
        f"""
        SELECT s.game_id, l.team_id, l.player_ids
        FROM read_parquet({_quote(str(paths["stint"]))}) s
        JOIN read_parquet({_quote(str(paths["lineup"]))}) l
          ON s.game_id = l.game_id AND s.stream_revision = l.stream_revision
          AND l.lineup_id IN (s.home_lineup_id, s.away_lineup_id)
        WHERE s.stint_seq = 1 AND s.period = 1 AND s.start_elapsed_ms = 0
        """
    ).fetchall():
        if len(players) == 5:
            lineups[(str(gid).zfill(10), str(team))] = {int(p) for p in players}
    for i in range(len(season.player)):
        five = lineups.get((str(season.game[i]), str(season.team[i])))
        if five is not None:
            season.started[i] = 1.0 if int(season.player[i]) in five else 0.0


def num_den(counts: FloatArray, poss: FloatArray) -> tuple[FloatArray, FloatArray]:
    """Numerators and denominators of the padded statistics, one column per ``STATS`` entry."""
    col = {name: counts[..., i] for i, name in enumerate(COUNTS)}
    col["poss"] = poss
    num = np.stack([col[n] for _, n, _, _ in PADDED], axis=-1)
    den = np.stack([col[d] for _, _, d, _ in PADDED], axis=-1)
    return num, den


# --- Padding ----------------------------------------------------------------------------------


def _ratio(top: FloatArray, bottom: FloatArray) -> FloatArray:
    """Elementwise top / bottom, 0 where the denominator is empty."""
    return np.asarray(np.where(bottom > 0, top / np.where(bottom > 0, bottom, 1.0), 0.0))


def archetype_mu(num: FloatArray, den: FloatArray, member: FloatArray) -> FloatArray:
    """Membership-weighted ratio of sums: (K, stats). Empty archetypes get the league rate."""
    league = _ratio(num.sum(0), den.sum(0))
    top = member.T @ num
    bottom = member.T @ den
    return np.where(bottom > 1e-9, top / np.maximum(bottom, 1e-12), league[None, :])


def padded_rates(num: FloatArray, den: FloatArray, x: FloatArray, mu: FloatArray) -> FloatArray:
    """(count + X·μ) / (denominator + X); ``x`` and ``mu`` broadcast per player and stat."""
    return np.asarray((num + x * mu) / (den + x), dtype=np.float64)


def cutoff_rows(season: Season) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray]:
    """Per player-game: sums before the game and from the game to season end."""
    num, den = num_den(season.counts, season.poss)
    before_n, before_d = np.zeros_like(num), np.zeros_like(den)
    rest_n, rest_d = np.zeros_like(num), np.zeros_like(den)
    starts = np.flatnonzero(np.r_[True, season.player[1:] != season.player[:-1]])
    ends = np.r_[starts[1:], len(season.player)]
    for a, b in zip(starts, ends, strict=True):
        cn, cd = np.cumsum(num[a:b], 0), np.cumsum(den[a:b], 0)
        before_n[a + 1 : b], before_d[a + 1 : b] = cn[:-1], cd[:-1]
        rest_n[a:b], rest_d[a:b] = cn[-1] - before_n[a:b], cd[-1] - before_d[a:b]
    return before_n, before_d, rest_n, rest_d


# --- Box mappings -----------------------------------------------------------------------------


def box_inputs(rates: FloatArray, gs: FloatArray, per36: float) -> FloatArray:
    """(players, INPUTS): pace-adjusted per-36 counts, percentages and GS%²."""
    r = {name: rates[:, i] for i, name in enumerate(STATS)}
    pts = 2 * r["fg2a"] * r["fg2_pct"] + 3 * r["fg3a"] * r["fg3_pct"] + r["fta"] * r["ft_pct"]
    values = {
        "gs2": gs**2,
        "pts": pts * per36,
        "fg2_pct": r["fg2_pct"],
        "fg3_pct": r["fg3_pct"],
        "ft_pct": r["ft_pct"],
        **{
            s: r[s] * per36
            for s in ("trb", "ast", "stl", "blk", "tov", "pf", "fta", "fg2a", "fg3a")
        },
    }
    return np.column_stack([values[name] for name in INPUTS])


def classic_box(inputs: FloatArray) -> tuple[FloatArray, FloatArray]:
    off = np.full(len(inputs), BOX_PIPM_INTERCEPT[0])
    dfn = np.full(len(inputs), BOX_PIPM_INTERCEPT[1])
    for name, (o, d) in BOX_PIPM.items():
        off = off + o * inputs[:, INPUTS.index(name)]
        dfn = dfn + d * inputs[:, INPUTS.index(name)]
    return off, dfn


@dataclass(frozen=True)
class Ridge:
    columns: tuple[int, ...]
    mean: FloatArray
    sd: FloatArray
    beta: FloatArray
    intercept: float
    alpha: float
    rows: int

    def predict(self, inputs: FloatArray) -> FloatArray:
        z = (inputs[:, self.columns] - self.mean) / self.sd
        return np.asarray(self.intercept + z @ self.beta, dtype=np.float64)

    def to_json(self) -> dict[str, Any]:
        return {
            "inputs": [INPUTS[c] for c in self.columns],
            "mean": [round(float(v), 6) for v in self.mean],
            "sd": [round(float(v), 6) for v in self.sd],
            "beta": [round(float(v), 6) for v in self.beta],
            "intercept": round(self.intercept, 6),
            "alpha": self.alpha,
            "rows": self.rows,
        }


def fit_ridge(
    side: str,
    inputs: FloatArray,
    y: FloatArray,
    w: FloatArray,
    alpha: float,
    aligned: bool = False,
    smoothed: bool = False,
) -> Ridge:
    """Possession-weighted ridge on standardized inputs; the intercept is not penalized.

    Weights are normalized to mean 1, so the penalty's relative strength falls with the number
    of rows. ``aligned`` (#382) normalizes them to sum 1 instead and drops offense ``pts``.
    ``smoothed`` (#392) keeps mean-1 weights and drops the offense shooting percentages."""
    table = ALIGNED_SIDE_INPUTS if aligned else SMOOTHED_SIDE_INPUTS if smoothed else SIDE_INPUTS
    columns = tuple(INPUTS.index(c) for c in table[side])
    x = inputs[:, columns]
    w = w / w.sum() if aligned else w / w.mean()
    mean = (w[:, None] * x).sum(0) / w.sum()
    sd = np.sqrt((w[:, None] * (x - mean) ** 2).sum(0) / w.sum())
    sd = np.where(sd > 1e-12, sd, 1.0)
    z = (x - mean) / sd
    ybar = float((w * y).sum() / w.sum())
    gram = z.T @ (w[:, None] * z) + alpha * np.eye(len(columns))
    beta = np.linalg.solve(gram, z.T @ (w * (y - ybar)))
    return Ridge(columns, mean, sd, beta, ybar, alpha, len(y))


# --- Core -------------------------------------------------------------------------------------


@dataclass
class State:
    """Everything one evaluation needs, for the players of one window."""

    num: FloatArray
    den: FloatArray
    poss: FloatArray
    gs: FloatArray
    per36: float
    member: dict[str, FloatArray]  # config -> (players, K)
    mu: dict[str, FloatArray]  # config -> (K, stats)
    league_mu: FloatArray
    x: dict[str, FloatArray]  # config -> (K, stats), variant (ii)
    team_minutes: FloatArray  # (players, teams)
    team_rating: FloatArray  # (teams, 2): offense, defense relative to league per 100
    # Centering weights; defaults to ``poss``. Before any current-season possession (an as-of
    # season's opening day) the previous season's possessions are used instead.
    center_weight: FloatArray | None = None


def padded_inputs(state: State) -> dict[tuple[str, str], FloatArray]:
    out: dict[tuple[str, str], FloatArray] = {}
    for cfg in CONFIGS:
        m = state.member[cfg]
        mu_arch = m @ state.mu[cfg]
        for var in VARIANTS:
            if var == "iv":
                with np.errstate(divide="ignore", invalid="ignore"):
                    rates = state.num / state.den
                pct = [STATS.index(s) for s in ("fg2_pct", "fg3_pct", "ft_pct")]
                rates[:, pct] = np.where(state.den[:, pct] > 0, rates[:, pct], state.league_mu[pct])
                rates[state.poss <= 0] = np.nan
            elif var == "iii":
                rates = padded_rates(state.num, state.den, S7_X, state.league_mu)
            elif var == "i":
                rates = padded_rates(state.num, state.den, S7_X, mu_arch)
            else:
                rates = padded_rates(state.num, state.den, m @ state.x[cfg], mu_arch)
            out[(cfg, var)] = box_inputs(rates, state.gs, state.per36)
    return out


def _center(values: FloatArray, weight: FloatArray) -> FloatArray:
    ok = np.isfinite(values) & (weight > 0)
    if not ok.any():
        return values
    return values - float((values[ok] * weight[ok]).sum() / weight[ok].sum())


def _team_adjust(values: FloatArray, state: State, side: int) -> FloatArray:
    """BPM-style: shift each team's players so their minute-weighted sum matches the team."""
    tm = state.team_minutes
    team_total = tm.sum(0)
    filled = np.where(np.isfinite(values), values, 0.0)
    implied = 5 * (filled @ tm) / np.maximum(team_total, 1e-9)
    shift = np.where(team_total > 0, (state.team_rating[:, side] - implied) / 5, 0.0)
    own = tm.sum(1)
    adj = np.where(own > 0, (tm @ shift) / np.maximum(own, 1e-9), 0.0)
    return values + adj


def evaluate(
    state: State, models: Mapping[str, Mapping[str, Ridge]] | None
) -> tuple[dict[str, FloatArray], dict[tuple[str, str], FloatArray]]:
    """Box values for every arm: centered, ``_raw`` and the primary ``_team`` ablation."""
    feats = padded_inputs(state)
    cols: dict[str, FloatArray] = {}
    for (cfg, var), x in feats.items():
        if cfg == "classic":
            off, dfn = classic_box(x)
        elif models is not None:
            off, dfn = models[var]["off"].predict(x), models[var]["def"].predict(x)
        else:
            off = dfn = np.full(len(x), np.nan)
        for side, raw in (("off", off), ("def", dfn)):
            name = f"{cfg}_{var}_{side}"
            cols[name + "_raw"] = raw
            weight = state.poss if state.center_weight is None else state.center_weight
            cols[name] = _center(raw, weight)
            if var == "ii":
                cols[name + "_team"] = _team_adjust(cols[name], state, 0 if side == "off" else 1)
    return cols, feats


# --- Build ------------------------------------------------------------------------------------


MemberTable = dict[int, dict[str, FloatArray]]


def harden(member: FloatArray) -> FloatArray:
    """One-hot at the most probable archetype (first on ties): #318's hard-role ablation."""
    out = np.zeros_like(member)
    out[np.argmax(member)] = 1.0
    return out


def _load_roles(
    build: Path, hard: bool = False, manifest_sha256: str = ROLES_MANIFEST_SHA256
) -> tuple[dict[int, MemberTable], dict[tuple[int, str], dict[str, FloatArray]]]:
    manifest_path = build / "manifest.json"
    _verify(manifest_path, manifest_sha256)
    manifest = json.loads(manifest_path.read_bytes())
    for name, digest in manifest["outputs_sha256"].items():
        _verify(build / name, digest)
    with duckdb.connect() as db:
        desc = db.execute(
            "SELECT season_start_year, player_id, classic_role, "
            + ", ".join(f"p{k:02d}" for k in range(K))
            + f" FROM read_parquet({_quote(str(build / 'descriptive.parquet'))})"
        ).fetchall()
        asof = db.execute(
            "SELECT season_start_year, player_id, game_id, "
            + ", ".join(f"c{k:02d}" for k in range(K))
            + ", "
            + ", ".join(f"p{k:02d}" for k in range(K))
            + f" FROM read_parquet({_quote(str(build / 'asof.parquet'))})"
        ).fetchall()
    d: dict[int, MemberTable] = defaultdict(dict)
    for row in desc:
        onehot = np.zeros(K)
        onehot[roles.ROLES.index(row[2])] = 1.0
        soft = np.asarray(row[3:], dtype=np.float64)
        d[int(row[0])][int(row[1])] = {
            "classic": onehot,
            "2026": harden(soft) if hard else soft,
        }
    a: dict[tuple[int, str], dict[str, FloatArray]] = {}
    for row in asof:
        classic = np.asarray(row[3 : 3 + K], dtype=np.float64)
        modern = np.asarray(row[3 + K :], dtype=np.float64)
        a[(int(row[1]), str(row[2]))] = {
            "classic": harden(classic) if hard else classic,
            "2026": harden(modern) if hard else modern,
        }
    return dict(d), a


def _load_rescored(build: Path) -> dict[tuple[int, int], MemberTable]:
    """#382 aligned roles: (parent season, season) -> player -> membership under that parent."""
    cols = ", ".join([f"c{k:02d}" for k in range(K)] + [f"p{k:02d}" for k in range(K)])
    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT parent_season, season_start_year, player_id, {cols} "
            f"FROM read_parquet({_quote(str(build / 'rescored.parquet'))})"
        ).fetchall()
    out: dict[tuple[int, int], MemberTable] = defaultdict(dict)
    for row in rows:
        out[(int(row[0]), int(row[1]))][int(row[2])] = {
            "classic": np.asarray(row[3 : 3 + K], dtype=np.float64),
            "2026": np.asarray(row[3 + K :], dtype=np.float64),
        }
    return dict(out)


def _members(
    players: Sequence[int], table: Mapping[int, Mapping[str, FloatArray]]
) -> dict[str, FloatArray]:
    out = {}
    for cfg in CONFIGS:
        out[cfg] = np.array([table[p][cfg] if p in table else np.full(K, 1.0 / K) for p in players])
    return out


def _season_totals(
    season: Season,
) -> tuple[NDArray[np.int64], FloatArray, FloatArray, FloatArray, FloatArray, FloatArray]:
    players, inverse = np.unique(season.player, return_inverse=True)
    counts = np.zeros((len(players), len(COUNTS)))
    np.add.at(counts, inverse, season.counts)
    poss = np.bincount(inverse, season.poss, len(players))
    minutes = np.bincount(inverse, season.minutes, len(players))
    known = np.isfinite(season.started)
    starts = np.bincount(inverse, np.where(known, season.started, 0.0), len(players))
    games = np.bincount(inverse, known.astype(float), len(players))
    return players, counts, poss, minutes, starts, games


def _team_state(
    season: Season,
    players: NDArray[np.int64],
    player_rows: NDArray[np.bool_],
    team_rows: NDArray[np.bool_],
) -> tuple[FloatArray, FloatArray]:
    teams = np.unique(season.team_games["team"])
    index = {t: i for i, t in enumerate(teams)}
    pindex = {int(p): i for i, p in enumerate(players)}
    tm = np.zeros((len(players), len(teams)))
    for i in np.flatnonzero(player_rows):
        tm[pindex[int(season.player[i])], index[str(season.team[i])]] += season.minutes[i]
    tg = season.team_games
    pts = np.bincount([index[t] for t in tg["team"][team_rows]], tg["pts"][team_rows], len(teams))
    opp = np.bincount(
        [index[t] for t in tg["team"][team_rows]], tg["opp_pts"][team_rows], len(teams)
    )
    poss = np.bincount([index[t] for t in tg["team"][team_rows]], tg["poss"][team_rows], len(teams))
    league = float(pts.sum()) / max(float(poss.sum()), 1e-9) * 100
    with np.errstate(divide="ignore", invalid="ignore"):
        off = np.where(poss > 0, pts / poss * 100 - league, 0.0)
        dfn = np.where(poss > 0, league - opp / poss * 100, 0.0)
    return tm, np.column_stack([off, dfn])


def descriptive_state(
    season: Season,
    member_table: Mapping[int, Mapping[str, FloatArray]],
    x: Mapping[str, FloatArray],
) -> tuple[NDArray[np.int64], State, FloatArray]:
    players, counts, poss, minutes, starts, games = _season_totals(season)
    num, den = num_den(counts, poss)
    member = _members(players.tolist(), member_table)
    league_gs = starts.sum() / max(games.sum(), 1.0)
    gs = np.where(games > 0, starts / np.maximum(games, 1.0), league_gs)
    tm, rating = _team_state(
        season,
        players,
        np.ones(len(season.player), bool),
        np.ones(len(season.team_games["team"]), bool),
    )
    state = State(
        num=num,
        den=den,
        poss=poss,
        gs=gs,
        per36=float(season.poss.sum() / season.minutes.sum() * 36),
        member=member,
        mu={cfg: archetype_mu(num, den, member[cfg]) for cfg in CONFIGS},
        league_mu=num.sum(0) / den.sum(0),
        x=dict(x),
        team_minutes=tm,
        team_rating=rating,
    )
    return players, state, minutes


def fit_parent_x(
    seasons: Mapping[int, Season],
    member_tables: Mapping[int, Mapping[int, Mapping[str, FloatArray]]],
    fit_years: Sequence[int],
) -> dict[str, FloatArray]:
    """Variant (ii) X per archetype for each config, from the parent's ended seasons."""
    out = {}
    for cfg in CONFIGS:
        parts = []
        for y in fit_years:
            s = seasons[y]
            bn, bd, rn, rd = cutoff_rows(s)
            players, counts, poss, *_ = _season_totals(s)
            mu = archetype_mu(
                *num_den(counts, poss), _members(players.tolist(), member_tables[y])[cfg]
            )
            member = np.array(
                [member_tables[y].get(int(p), {}).get(cfg, np.full(K, 1.0 / K)) for p in s.player]
            )
            parts.append((bn, bd, rn, rd, member, mu))
        out[cfg] = fit_archetype_x(parts)
    return out


def fit_archetype_x(parts: Sequence[tuple[FloatArray, ...]]) -> FloatArray:
    """S7's rest-of-season criterion per archetype and statistic: (K, stats).

    Each part holds one season's player-game cutoffs: sums before the game (``bn``, ``bd``), sums
    from the game to season end (``rn``, ``rd``), memberships and that season's archetype μ. For
    archetype k and a statistic, X minimizes Σ m_k · rd · (rn/rd − (bn + X·μ_k)/(bd + X))² over
    ``X_GRID``; an archetype with no rows keeps S7's X.
    """
    total = np.zeros((K, len(STATS), len(X_GRID)))
    for bn, bd, rn, rd, member, mu in parts:
        for k in range(K):
            weight = member[:, k]
            use = weight > 1e-3
            for j in range(len(STATS)):
                ok = use & (rd[:, j] > 0)
                if not ok.any():
                    continue
                c, d = bn[ok, j][:, None], bd[ok, j][:, None]
                r, e = rn[ok, j][:, None], rd[ok, j][:, None]
                est = (c + X_GRID[None, :] * mu[k, j]) / (d + X_GRID[None, :])
                total[k, j] += (weight[ok][:, None] * (r - e * est) ** 2 / e).sum(0)
    best = X_GRID[np.argmin(total, axis=2)]
    empty = total.sum(2) == 0
    return np.where(empty, S7_X[None, :], best)


# --- Targets and the lebron-2026 fit -----------------------------------------------------------


Targets = dict[str, dict[tuple[int, int], tuple[float, float, float, float]]]


def load_targets(root: Path, digests: dict[str, str]) -> tuple[Targets, dict[str, int]]:
    """``origin -> {(season, player): (off, def, off_poss, def_poss)}`` and each origin's close."""
    _verify(root / "manifest.json", TARGETS_MANIFEST_SHA256)
    listed = json.loads((root / "manifest.json").read_bytes())["outputs"]
    path = root / "targets.csv"
    digests[str(path)] = _verify(path, listed["targets.csv"])
    out: Targets = defaultdict(dict)
    closes: dict[str, int] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            origin, season = row["origin"], int(row["target_season"])
            closes[origin] = max(closes.get(origin, season), season)
            off_p, def_p = float(row["offense_possessions"]), float(row["defense_possessions"])
            if min(off_p, def_p) < MIN_TARGET_POSSESSIONS:
                continue
            out[origin][(season, int(row["player_id"]))] = (
                float(row["offense"]),
                float(row["defense"]),
                off_p,
                def_p,
            )
    return dict(out), closes


def _origin(closes: Mapping[str, int], reference: str, season: int) -> str | None:
    """The latest origin of ``reference`` that closes ``season`` or earlier."""
    eligible = [(c, o) for o, c in closes.items() if o.startswith(reference + "@") and c <= season]
    return max(eligible)[1] if eligible else None


def _design(
    rows: Mapping[tuple[int, int], tuple[float, float, float, float]],
    features: Mapping[int, Mapping[int, FloatArray]],
    seasons: Sequence[int] | None = None,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, list[tuple[int, int]]]:
    keys = sorted(
        k
        for k in rows
        if k[0] in features and k[1] in features[k[0]] and (seasons is None or k[0] in seasons)
    )
    x = np.array([features[s][p] for s, p in keys])
    y = np.array([rows[k] for k in keys])
    return x, y[:, 0], y[:, 1], y[:, 2], y[:, 3], keys


def _rmse(y: FloatArray, pred: FloatArray, w: FloatArray) -> float:
    return math.sqrt(float((w * (y - pred) ** 2).sum() / w.sum()))


def _score(
    off: FloatArray,
    dfn: FloatArray,
    y_off: FloatArray,
    y_def: FloatArray,
    w_off: FloatArray,
    w_def: FloatArray,
) -> dict[str, float]:
    w_tot = 0.5 * (w_off + w_def)
    return {
        "off_rmse": round(_rmse(y_off, off, w_off), 4),
        "def_rmse": round(_rmse(y_def, dfn, w_def), 4),
        "total_rmse": round(_rmse(y_off + y_def, off + dfn, w_tot), 4),
        "off_r": round(float(np.corrcoef(y_off, off)[0, 1]), 4),
        "def_r": round(float(np.corrcoef(y_def, dfn)[0, 1]), 4),
        "total_r": round(float(np.corrcoef(y_off + y_def, off + dfn)[0, 1]), 4),
        "rows": len(y_off),
    }


def development_folds(
    targets: Targets,
    closes: Mapping[str, int],
    features: Mapping[tuple[str, str], Mapping[int, Mapping[int, FloatArray]]],
    centering: Mapping[int, FloatArray],
    aligned: bool = False,
    smoothed: bool = False,
) -> dict[str, Any]:
    """DARKO M9.4 folds: train on the contiguous origin closing *s*−1, score season *s*.

    Predictions are re-centered within the validation season before scoring, as every output
    is. ``centering[s]`` holds that season's possessions, in the order of ``features``.
    """

    def centered(
        values: FloatArray, season: int, keys: Sequence[tuple[int, int]], pool: FloatArray
    ) -> FloatArray:
        del keys
        poss = centering[season]
        return values - float((np.nan_to_num(pool) * poss).sum() / poss.sum())

    report: dict[str, Any] = {"alpha_search": {}, "arms": {}}
    alphas: dict[str, float] = {}
    for side_i, side in enumerate(("off", "def")):
        best = None
        for alpha in ALIGNED_RIDGE_ALPHAS if aligned else RIDGE_ALPHAS:
            se, wsum = 0.0, 0.0
            for season in DEV_FOLDS:
                train_o = _origin(closes, "contiguous", season - 1)
                valid_o = _origin(closes, "contiguous", season)
                assert train_o and valid_o and closes[valid_o] == season
                feats = features[("2026", "ii")]
                x, yo, yd, wo, wd, _ = _design(targets[train_o], feats)
                model = fit_ridge(
                    side, x, (yo, yd)[side_i], (wo, wd)[side_i], alpha, aligned, smoothed
                )
                vx, vyo, vyd, vwo, vwd, keys = _design(targets[valid_o], feats, (season,))
                pool = model.predict(np.array(list(feats[season].values())))
                pred = centered(model.predict(vx), season, keys, pool)
                y, w = (vyo, vyd)[side_i], (vwo, vwd)[side_i]
                se += float((w * (y - pred) ** 2).sum())
                wsum += float(w.sum())
            rmse = math.sqrt(se / wsum)
            report["alpha_search"][f"{side}_{alpha:g}"] = round(rmse, 4)
            if best is None or rmse < best[0]:
                best = (rmse, alpha)
        assert best is not None
        alphas[side] = best[1]
    report["selected_alpha"] = alphas
    for cfg in CONFIGS:
        for var in VARIANTS:
            folds = {}
            for season in DEV_FOLDS:
                train_o = _origin(closes, "contiguous", season - 1)
                valid_o = _origin(closes, "contiguous", season)
                assert train_o and valid_o
                feats = features[(cfg, var)]
                vx, vyo, vyd, vwo, vwd, keys = _design(targets[valid_o], feats, (season,))
                pool_x = np.array(list(feats[season].values()))
                if cfg == "classic":
                    po, pd = classic_box(vx)
                    so, sd = classic_box(pool_x)
                else:
                    x, yo, yd, wo, wd, _ = _design(targets[train_o], feats)
                    mo = fit_ridge("off", x, yo, wo, alphas["off"], aligned, smoothed)
                    md = fit_ridge("def", x, yd, wd, alphas["def"], aligned, smoothed)
                    po, pd, so, sd = (
                        mo.predict(vx),
                        md.predict(vx),
                        mo.predict(pool_x),
                        md.predict(pool_x),
                    )
                po = centered(po, season, keys, np.nan_to_num(so))
                pd = centered(pd, season, keys, np.nan_to_num(sd))
                ok = np.isfinite(po) & np.isfinite(pd)
                folds[roles._label(season)] = _score(
                    po[ok], pd[ok], vyo[ok], vyd[ok], vwo[ok], vwd[ok]
                )
            report["arms"][f"{cfg}_{var}"] = folds
    zero = {}
    for season in DEV_FOLDS:
        valid_o = _origin(closes, "contiguous", season)
        assert valid_o
        _, vyo, vyd, vwo, vwd, _ = _design(targets[valid_o], features[("2026", "ii")], (season,))
        zero[roles._label(season)] = {
            "off_rmse": round(_rmse(vyo, 0 * vyo, vwo), 4),
            "def_rmse": round(_rmse(vyd, 0 * vyd, vwd), 4),
            "total_rmse": round(_rmse(vyo + vyd, 0 * vyo, 0.5 * (vwo + vwd)), 4),
        }
    report["zero_baseline"] = zero
    return report


def dated_models(
    targets: Targets,
    closes: Mapping[str, int],
    features: Mapping[tuple[str, str], Mapping[int, Mapping[int, FloatArray]]],
    alphas: Mapping[str, float],
    seasons: Sequence[int],
    aligned: bool = False,
    smoothed: bool = False,
) -> tuple[dict[int, dict[str, dict[str, Ridge]] | None], dict[str, str | None]]:
    """Per output season: ridge fits at the latest extended origin closing *s*−1 or earlier."""
    cache: dict[str, dict[str, dict[str, Ridge]]] = {}
    out: dict[int, dict[str, dict[str, Ridge]] | None] = {}
    used: dict[str, str | None] = {}
    for season in seasons:
        origin = _origin(closes, "extended", season - 1)
        used[roles._label(season)] = origin
        if origin is None:
            out[season] = None
            continue
        if origin not in cache:
            cache[origin] = {}
            for var in VARIANTS:
                x, yo, yd, wo, wd, _ = _design(targets[origin], features[("2026", var)])
                cache[origin][var] = {
                    "off": fit_ridge("off", x, yo, wo, alphas["off"], aligned, smoothed),
                    "def": fit_ridge("def", x, yd, wd, alphas["def"], aligned, smoothed),
                }
        out[season] = cache[origin]
    return out, used


# --- As-of clock ------------------------------------------------------------------------------


def _today_weight(prior_poss: FloatArray, who: NDArray[np.int64]) -> FloatArray:
    """Centering weights before any current-season possession: only the players of today's games,
    by previous-season possessions (equal weights if none of them played last season)."""
    weight = np.zeros(len(prior_poss))
    weight[who] = prior_poss[who]
    if weight.sum() <= 0:
        weight[who] = 1.0
    return weight


def _padded_center(prior_poss: FloatArray, seen: NDArray[np.bool_]) -> FloatArray:
    """#382: ``CENTER_PAD_POSS`` pseudo-possessions over the players seen so far this season, by
    previous-season possessions (equal weights if none of them played last season)."""
    weight = np.where(seen, prior_poss, 0.0)
    if weight.sum() <= 0:
        weight = seen.astype(np.float64)
    return np.asarray(CENTER_PAD_POSS * weight / weight.sum(), dtype=np.float64)


def asof_season(
    season: Season,
    previous: Season,
    prev_members: Mapping[int, Mapping[str, FloatArray]],
    asof_members: Mapping[tuple[int, str], Mapping[str, FloatArray]],
    x: Mapping[str, FloatArray],
    models: Mapping[str, Mapping[str, Ridge]] | None,
    aligned: bool = False,
    smoothed: bool = False,
) -> tuple[dict[str, list[Any]], list[tuple[Any, ...]]]:
    """One row per player-game from the player's earlier games; μ rows per date and config.

    ``prev_members`` is the previous season's membership: its descriptive roles, or with
    ``aligned`` (#382) re-scored under this season's parent. ``aligned`` also pads per-36 pace,
    league GS% and the centering weights toward the previous season early on, as does
    ``smoothed`` (#392) without the re-scoring."""
    players, inverse = np.unique(season.player, return_inverse=True)
    n = len(players)
    teams = np.unique(season.team_games["team"])
    tindex = {t: i for i, t in enumerate(teams)}
    p_players, p_counts, p_poss, *_ = _season_totals(previous)
    prev_poss = dict(zip(p_players.tolist(), p_poss.tolist(), strict=True))
    # Opening day: today's players only, weighted by previous-season possessions.
    opening_weight = np.array([prev_poss.get(int(p), 0.0) for p in players])
    p_num, p_den = num_den(p_counts, p_poss)
    p_member = _members(p_players.tolist(), prev_members)
    prev_top = {cfg: p_member[cfg].T @ p_num for cfg in CONFIGS}
    prev_bottom = {cfg: p_member[cfg].T @ p_den for cfg in CONFIGS}
    prev_per36 = float(previous.poss.sum() / previous.minutes.sum() * 36)
    # Share of appearances that are starts, a fallback before any start is known.
    fallback_gs = 5 * len(previous.team_games["team"]) / len(previous.player)

    counts, poss, minutes = np.zeros((n, len(COUNTS))), np.zeros(n), np.zeros(n)
    starts, known = np.zeros(n), np.zeros(n)
    member = {cfg: np.full((n, K), 1.0 / K) for cfg in CONFIGS}
    seen = np.zeros(n, dtype=bool)
    tm = np.zeros((n, len(teams)))
    t_pts, t_opp, t_poss = np.zeros(len(teams)), np.zeros(len(teams)), np.zeros(len(teams))
    tg = season.team_games

    rows: dict[str, list[Any]] = defaultdict(list)
    mu_rows: list[tuple[Any, ...]] = []
    days = np.unique(season.day)
    for day in days:
        today = np.flatnonzero(season.day == day)
        who = inverse[today]
        for i, r in zip(who, today, strict=True):
            m = asof_members[(int(season.player[r]), str(season.game[r]))]
            for cfg in CONFIGS:
                member[cfg][i] = m[cfg]
        num, den = num_den(counts, poss)
        mu = {
            cfg: np.where(
                prev_bottom[cfg] + member[cfg].T @ den > 1e-9,
                (prev_top[cfg] + member[cfg].T @ num)
                / np.maximum(prev_bottom[cfg] + member[cfg].T @ den, 1e-12),
                _ratio(p_num.sum(0) + num.sum(0), p_den.sum(0) + den.sum(0))[None, :],
            )
            for cfg in CONFIGS
        }
        league_poss = t_poss.sum()
        lg = t_pts.sum() / league_poss * 100 if league_poss > 0 else 0.0
        with np.errstate(divide="ignore", invalid="ignore"):
            rating = np.column_stack(
                [
                    np.where(t_poss > 0, t_pts / t_poss * 100 - lg, 0.0),
                    np.where(t_poss > 0, lg - t_opp / t_poss * 100, 0.0),
                ]
            )
        seen[who] = True
        if aligned or smoothed:
            pad = GS_PAD_APPEARANCES
            league_gs = (starts.sum() + pad * fallback_gs) / (known.sum() + pad)
            pad = PER36_PAD_MINUTES
            per36 = float((poss.sum() + pad * prev_per36 / 36) / (minutes.sum() + pad) * 36)
            center = poss + _padded_center(opening_weight, seen)
        else:
            league_gs = starts.sum() / known.sum() if known.sum() > 0 else fallback_gs
            per36 = float(poss.sum() / minutes.sum() * 36) if minutes.sum() > 0 else prev_per36
            center = poss if poss.sum() > 0 else _today_weight(opening_weight, who)
        state = State(
            num=num,
            den=den,
            poss=poss,
            gs=np.where(known > 0, starts / np.maximum(known, 1.0), league_gs),
            per36=per36,
            member=member,
            mu=mu,
            league_mu=_ratio(p_num.sum(0) + num.sum(0), p_den.sum(0) + den.sum(0)),
            x=dict(x),
            team_minutes=tm,
            team_rating=rating,
            center_weight=center,
        )
        cols, feats = evaluate(state, models)
        rows["player_id"].extend(season.player[today].tolist())
        rows["game_id"].extend(season.game[today].tolist())
        rows["game_date"].extend(season.day[today].tolist())
        rows["poss_before"].extend(poss[who].tolist())
        rows["gs_pct"].extend(state.gs[who].tolist())
        for name, values in cols.items():
            rows[name].extend(values[who].tolist())
        for cfg in CONFIGS:
            for j, inp in enumerate(INPUTS):
                rows[f"{cfg}_ii_in_{inp}"].extend(feats[(cfg, "ii")][who, j].tolist())
            for k in range(K):
                mu_rows.append((season.year, day, cfg, k, *mu[cfg][k].tolist()))
        mu_rows.append((season.year, day, "league", -1, *state.league_mu.tolist()))
        # Then add today's games.
        np.add.at(counts, who, season.counts[today])
        np.add.at(poss, who, season.poss[today])
        np.add.at(minutes, who, season.minutes[today])
        sk = np.isfinite(season.started[today])
        np.add.at(starts, who[sk], season.started[today][sk])
        np.add.at(known, who[sk], 1.0)
        for i, r in zip(who, today, strict=True):
            tm[i, tindex[str(season.team[r])]] += season.minutes[r]
        tday = np.flatnonzero(tg["day"] == day)
        for r in tday:
            t = tindex[str(tg["team"][r])]
            t_pts[t] += tg["pts"][r]
            t_opp[t] += tg["opp_pts"][r]
            t_poss[t] += tg["poss"][r]
    rows["season_start_year"] = [season.year] * len(rows["player_id"])
    return rows, mu_rows


# --- Run --------------------------------------------------------------------------------------


def run(
    data_root: Path,
    out: Path,
    hard_roles: bool = False,
    aligned: bool = False,
    smoothed: bool = False,
    smoothing_only: bool = False,
) -> dict[str, Any]:
    """Build the prior. ``hard_roles`` makes every membership one-hot (#318 ablation only);
    ``aligned`` is #382's Experimental build, ``smoothed`` #392's isolated candidate and
    ``smoothing_only`` #395's (see the module docstring)."""
    if sum((hard_roles, aligned, smoothed, smoothing_only)) > 1:
        raise ValueError("hard_roles, aligned, smoothed and smoothing_only are separate builds")
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    raw, processed = data_root / "raw", data_root / "processed"
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    digests: dict[str, str] = {}
    roles_build, roles_sha = (
        (ALIGNED_ROLES_BUILD, ALIGNED_ROLES_MANIFEST_SHA256)
        if aligned
        else (ROLES_BUILD, ROLES_MANIFEST_SHA256)
    )
    desc_members, asof_members = _load_roles(data_root.parent / roles_build, hard_roles, roles_sha)
    rescored = _load_rescored(data_root.parent / roles_build) if aligned else {}
    digests[str(roles_build / "manifest.json")] = roles_sha
    targets, closes = load_targets(data_root.parent / TARGETS, digests)
    outputs = sorted(s.year for s in season_sources())
    db = duckdb.connect()
    seasons = {y: load_season(db, raw, y, digests) for y in roles.SEASONS}
    for y in outputs:
        attach_starts(db, processed, seasons[y], digests)

    parents: dict[int, dict[str, Any]] = {}
    for y in outputs:
        fit_years = roles.parent_window(y, roles.SEASONS)
        # Aligned: the window's seasons under parent y; 2004-05's in-sample parent is unchanged.
        tables = (
            {f: rescored[(y, f)] for f in fit_years}
            if aligned and fit_years != (y,)
            else desc_members
        )
        parents[y] = {"fit_seasons": fit_years, "x": fit_parent_x(seasons, tables, fit_years)}

    desc_state: dict[int, tuple[NDArray[np.int64], State, FloatArray]] = {}
    features: dict[tuple[str, str], dict[int, dict[int, FloatArray]]] = defaultdict(dict)
    for y in outputs:
        players, state, minutes = descriptive_state(seasons[y], desc_members[y], parents[y]["x"])
        desc_state[y] = (players, state, minutes)
        for key, x in padded_inputs(state).items():
            features[key][y] = dict(zip(players.tolist(), x, strict=True))
    folds = development_folds(
        targets, closes, features, {y: desc_state[y][1].poss for y in outputs}, aligned, smoothed
    )
    models, origins = dated_models(
        targets, closes, features, folds["selected_alpha"], outputs, aligned, smoothed
    )

    desc_cols: dict[str, list[Any]] = defaultdict(list)
    for y in outputs:
        players, state, minutes = desc_state[y]
        cols, feats = evaluate(state, models[y])
        desc_cols["season_start_year"].extend([y] * len(players))
        desc_cols["player_id"].extend(players.tolist())
        desc_cols["minutes"].extend(minutes.tolist())
        desc_cols["poss"].extend(state.poss.tolist())
        desc_cols["gs_pct"].extend(state.gs.tolist())
        for name, values in cols.items():
            desc_cols[name].extend(values.tolist())
        for cfg in CONFIGS:
            for j, inp in enumerate(INPUTS):
                desc_cols[f"{cfg}_ii_in_{inp}"].extend(feats[(cfg, "ii")][:, j].tolist())

    asof_cols: dict[str, list[Any]] = defaultdict(list)
    mu_rows: list[tuple[Any, ...]] = []
    for y in outputs:
        if y == roles.SEASONS[0]:
            continue  # #315 as-of roles start in 2005-06
        rows, mus = asof_season(
            seasons[y],
            seasons[y - 1],
            rescored[(y, y - 1)] if aligned else desc_members[y - 1],
            asof_members,
            parents[y]["x"],
            models[y],
            aligned,
            smoothed or smoothing_only,  # the early-season padding only; the ridge is default
        )
        for col_name, col_values in rows.items():
            asof_cols[col_name].extend(col_values)
        mu_rows.extend(mus)

    def arrays(cols: Mapping[str, list[Any]]) -> dict[str, NDArray[Any]]:
        out_cols: dict[str, NDArray[Any]] = {}
        for name, values in cols.items():
            if name == "game_date":
                out_cols[name] = np.asarray(values, dtype="datetime64[D]")
            elif name in ("season_start_year", "player_id"):
                out_cols[name] = np.asarray(values, dtype=np.int64)
            elif name == "game_id":
                out_cols[name] = np.asarray(values, dtype=str)
            else:
                out_cols[name] = np.round(np.asarray(values, dtype=np.float64), 10)
        return out_cols

    desc_path, asof_path, mu_path = (
        staging / "descriptive.parquet",
        staging / "asof.parquet",
        staging / "asof_mu.parquet",
    )
    roles._write_parquet(db, arrays(desc_cols), desc_path, "season_start_year, player_id", staging)
    roles._write_parquet(
        db,
        arrays(asof_cols),
        asof_path,
        "season_start_year, player_id, game_date, game_id",
        staging,
    )
    mu_cols = list(zip(*mu_rows, strict=True))
    roles._write_parquet(
        db,
        {
            "season_start_year": np.asarray(mu_cols[0], dtype=np.int64),
            "game_date": np.asarray(mu_cols[1], dtype="datetime64[D]"),
            "config": np.asarray(mu_cols[2], dtype=str),
            "archetype": np.asarray(mu_cols[3], dtype=np.int64),
            **{
                stat: np.round(np.asarray(mu_cols[4 + j], dtype=np.float64), 10)
                for j, stat in enumerate(STATS)
            },
        },
        mu_path,
        "season_start_year, game_date, config, archetype",
        staging,
    )
    parents_json = {
        "development_folds": folds,
        "dated_origins": origins,
        "seasons": {
            roles._label(y): {
                "fit_seasons": list(parents[y]["fit_seasons"]),
                "x_ii": {
                    cfg: [[round(float(v), 2) for v in row] for row in parents[y]["x"][cfg]]
                    for cfg in CONFIGS
                },
                "league_mu_descriptive": [round(float(v), 6) for v in desc_state[y][1].league_mu],
                "mu_descriptive": {
                    cfg: [[round(float(v), 6) for v in row] for row in desc_state[y][1].mu[cfg]]
                    for cfg in CONFIGS
                },
                "ridge": None
                if models[y] is None
                else {
                    var: {side: m.to_json() for side, m in sides.items()}
                    for var, sides in (models[y] or {}).items()
                },
            }
            for y in outputs
        },
    }
    (staging / "parents.json").write_text(json.dumps(parents_json, indent=2, sort_keys=True) + "\n")
    manifest: dict[str, Any] = {
        "contract": ALIGNED_CONTRACT
        if aligned
        else SMOOTHED_CONTRACT
        if smoothed
        else SMOOTHING_ONLY_CONTRACT
        if smoothing_only
        else CONTRACT,
        "code_sha256": _sha256(Path(__file__)),
        "constants": {
            "stats": list(STATS),
            "s7_x": S7_X.tolist(),
            "x_grid": [float(X_GRID[0]), float(X_GRID[-1]), len(X_GRID)],
            "inputs": list(INPUTS),
            "box_pipm": {k: list(v) for k, v in BOX_PIPM.items()},
            "box_pipm_intercept": list(BOX_PIPM_INTERCEPT),
            "side_inputs": {k: list(v) for k, v in SIDE_INPUTS.items()},
            "ridge_alphas": list(RIDGE_ALPHAS),
            "dev_folds": list(DEV_FOLDS),
            "min_target_possessions": MIN_TARGET_POSSESSIONS,
            "game_prefixes": list(roles.ROLE_GAME_PREFIXES),
        },
        "inputs_sha256": dict(sorted(digests.items())),
        "outputs_sha256": {
            path.name: _sha256(path)
            for path in (desc_path, asof_path, mu_path, staging / "parents.json")
        },
    }
    if hard_roles:
        manifest["constants"]["hard_roles"] = True
    if aligned:
        manifest["constants"].update(
            {
                "aligned_issue_382": True,
                "ridge_alphas": list(ALIGNED_RIDGE_ALPHAS),
                "ridge_weights": "sum to 1",
                "side_inputs": {k: list(v) for k, v in ALIGNED_SIDE_INPUTS.items()},
                "per36_pad_minutes": PER36_PAD_MINUTES,
                "gs_pad_appearances": GS_PAD_APPEARANCES,
                "center_pad_poss": CENTER_PAD_POSS,
            }
        )
    if smoothed:
        manifest["constants"].update(
            {
                "smoothed_issue_392": True,
                "side_inputs": {k: list(v) for k, v in SMOOTHED_SIDE_INPUTS.items()},
                "per36_pad_minutes": PER36_PAD_MINUTES,
                "gs_pad_appearances": GS_PAD_APPEARANCES,
                "center_pad_poss": CENTER_PAD_POSS,
            }
        )
    if smoothing_only:
        manifest["constants"].update(
            {
                "smoothing_only_issue_395": True,
                "per36_pad_minutes": PER36_PAD_MINUTES,
                "gs_pad_appearances": GS_PAD_APPEARANCES,
                "center_pad_poss": CENTER_PAD_POSS,
            }
        )
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


# --- Summary ----------------------------------------------------------------------------------


def _pair(off: float | None, dfn: float | None) -> list[float] | None:
    if off is None or dfn is None or not (math.isfinite(off) and math.isfinite(dfn)):
        return None
    return [round(off, 4), round(dfn, 4)]


def summarize(build: Path) -> dict[str, Any]:
    """Aggregate diagnostics only: fold scores, magnitudes, variant agreement, X tables."""
    manifest_bytes = (build / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    for name, digest in manifest["outputs_sha256"].items():
        _verify(build / name, digest)
    parents = json.loads((build / "parents.json").read_text())
    db = duckdb.connect()
    desc = f"read_parquet({_quote(str(build / 'descriptive.parquet'))})"
    asof = f"read_parquet({_quote(str(build / 'asof.parquet'))})"
    arms = [f"{cfg}_{var}" for cfg in CONFIGS for var in VARIANTS]
    magnitudes: dict[str, Any] = {}
    for (year,) in db.execute(
        f"SELECT DISTINCT season_start_year FROM {desc} ORDER BY 1"
    ).fetchall():
        entry: dict[str, Any] = {}
        for arm in arms:
            for side in ("off", "def"):
                col = f"{arm}_{side}"
                sd, shift, team_sd = db.execute(
                    f'SELECT sqrt(sum(poss * "{col}" * "{col}") / sum(poss)), '
                    f'sum(poss * "{col}_raw") / sum(poss), '
                    + (
                        f'sqrt(sum(poss * ("{col}_team" - "{col}")^2) / sum(poss))'
                        if arm.endswith("_ii")
                        else "NULL"
                    )
                    + f' FROM {desc} WHERE season_start_year = {year} AND isfinite("{col}")'
                ).fetchone() or (None, None, None)
                if sd is None:
                    continue
                entry[col] = {
                    "weighted_sd": round(sd, 3),
                    "centering_shift": round(shift, 3),
                    **({"team_adjustment_sd": round(team_sd, 3)} if team_sd is not None else {}),
                }
        agreement = {}
        for a, b in (
            ("classic_ii", "classic_iii"),
            ("classic_ii", "classic_iv"),
            ("classic_ii", "classic_i"),
            ("2026_ii", "2026_iii"),
            ("classic_ii", "2026_ii"),
        ):
            for side in ("off", "def"):
                r = db.execute(
                    f'SELECT corr("{a}_{side}", "{b}_{side}") FROM {desc} '
                    f"WHERE season_start_year = {year} AND poss >= 2000"
                ).fetchone()
                if r and r[0] is not None and math.isfinite(r[0]):
                    agreement[f"{a}~{b}_{side}"] = round(r[0], 4)
        magnitudes[roles._label(year)] = {"arms": entry, "agreement_qualified": agreement}
    asof_n = db.execute(f"SELECT count(*) FROM {asof}").fetchone()
    last = db.execute(
        f"""
        WITH a AS (
          SELECT *, row_number() OVER (PARTITION BY season_start_year, player_id
            ORDER BY game_date DESC, game_id DESC) AS rk FROM {asof})
        SELECT a.season_start_year, corr(a.classic_ii_off, d.classic_ii_off),
          corr(a.classic_ii_def, d.classic_ii_def),
          corr(a."2026_ii_off", d."2026_ii_off"), corr(a."2026_ii_def", d."2026_ii_def")
        FROM a JOIN {desc} d USING (season_start_year, player_id)
        WHERE rk = 1 AND d.poss >= 2000 GROUP BY 1 ORDER BY 1
        """
    ).fetchall()
    faces = {}
    for pid, name in roles.FACE_VALIDITY.items():
        rows = db.execute(
            f'SELECT season_start_year, classic_ii_off, classic_ii_def, "2026_ii_off", '
            f'"2026_ii_def" FROM {desc} WHERE player_id = {pid} AND poss >= 2000 ORDER BY 1'
        ).fetchall()
        faces[name] = [
            {
                "season": roles._label(r[0]),
                "classic_ii": [round(r[1], 2), round(r[2], 2)],
                "2026_ii": None
                if r[3] is None or not math.isfinite(r[3])
                else [round(r[3], 2), round(r[4], 2)],
            }
            for r in rows
        ]
    return {
        "contract": manifest["contract"],
        "build_manifest_sha256": sha256(manifest_bytes).hexdigest(),
        "constants": manifest["constants"],
        "development_folds": parents["development_folds"],
        "dated_origins": parents["dated_origins"],
        "x_ii": {s: v["x_ii"] for s, v in parents["seasons"].items()},
        "magnitudes": magnitudes,
        "asof_rows": asof_n[0] if asof_n else 0,
        # Per season, [offense, defense] for each configuration; null where a
        # configuration has no as-of values (2026 before 2006-07).
        "asof_last_vs_descriptive_r": {
            roles._label(r[0]): {
                "classic_ii": _pair(r[1], r[2]),
                "2026_ii": _pair(r[3], r[4]),
            }
            for r in last
        },
        "face_validity": faces,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--summary-only", action="store_true")
    parser.add_argument("--hard-roles", action="store_true", help="#318 ablation build only")
    parser.add_argument("--aligned", action="store_true", help="#382 Experimental build")
    parser.add_argument("--smoothed", action="store_true", help="#392 isolated candidate")
    parser.add_argument("--smoothing-only", action="store_true", help="#395 isolated candidate")
    args = parser.parse_args()
    if not args.summary_only:
        run(
            args.data_root,
            args.out,
            args.hard_roles,
            args.aligned,
            args.smoothed,
            args.smoothing_only,
        )
    if args.summary:
        summary = summarize(args.out)
        args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
