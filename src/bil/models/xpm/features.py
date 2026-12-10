"""xPM box-score and demographic prior and the 90-day box layer (#353, spec §3.4, §3.5, §3.9).

**The twenty rates (§3.4).** Thirteen are ``bil.features.box`` ``box-v1`` rates and seven are new
(``NEW_FEATURES``, built with ``bil.features.box.Feature``). ``padded_rates`` computes all twenty
from window sums with S7 padding toward the league mean on the same clock,
``(count + X * mu) / (denominator + X)``. Per-36 rates pad in minutes: S7's possession X becomes
``X * 48 / (league possessions per 48)``. Derived rates are rebuilt from padded parts.

**Demographics (§3.4).** Age, age squared and a hinge at 34, height, draft slot, experience and a
missing flag, read from #307's ``RookieAttributes`` only where ``known_as_of <= day``. The draft
slot comes from the season-level NBA bios (``RookieAttributes.pick``). Without that file the draft
terms are constant zero and the mapping learns nothing from them (see docs).

**Mappings.** Two dated ridge mappings per side on #28's labels: ``prior-ahead`` (inputs from the
season before the label) and ``box-now`` (same-season inputs). An output season uses the fit at the
latest extended origin closing the season before it or earlier.

Usage:
    python -m bil.models.xpm.features <data_root> <out>
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

import bil.models.lebron.box_prior as lebron_box_prior
import bil.models.lebron.roles as roles
from bil.data.draft_history import DEFAULT_DRAFT_DIR
from bil.features.box import MS_PER_36, Appearance, Feature, _count, _per36
from bil.features.skill_history import season_start_year
from bil.models.darko.aging import load_birthdates
from bil.models.darko.rookie_prior import (
    RookieAttributes,
    _height,
    build_crosswalk_from_draft_history,
)
from bil.models.lebron.luck import BOX_PINS, _box_paths, _quote, _sha256, season_sources
from bil.models.xpm.rapm import MAX_AGE_DAYS, _git_commit, peak_rss_bytes, write_parquet

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

CONTRACT = "xpm-features-issue-353-v1"
DEV_END = date(2023, 7, 1)
FIRST_BOX_SEASON = 2003
MIN_LABEL_POSSESSIONS = 250
RIDGE_ALPHAS = (0.1, 1.0, 10.0, 100.0, 1000.0)
DEV_FOLDS = (2021, 2022)
LEAGUE_PAD_MINUTES = 12_000.0  # Original: about three league game nights of pooled prior-season mu
MPG_PAD_GAMES = 5.0
GS_PAD_GAMES = 10.0
AGE_HINGE = 34.0
PLAYER_AGE_LEDGER = Path("processed/player-age-v2-2026-11-29/player_age.parquet")
ROSTERS = Path("raw/player-identity-2026-11-29/sportsdataverse-rosters")
EPOCH_ORDINAL = date(1970, 1, 1).toordinal()

# Window-sum columns.
SUMS = (
    "minutes",
    "games",
    "g_known",
    "starts",
    "fg2m",
    "fg2a",
    "fg3m",
    "fg3a",
    "ftm",
    "fta",
    "ast",
    "oreb",
    "dreb",
    "stl",
    "blk",
    "tov",
    "pf",
    "poss",
)
COL = {name: i for i, name in enumerate(SUMS)}

# S7 stabilization constants. Possession X for per-36 rates; attempt X for percentages.
X_POSS = {
    "fg2a": 68.39,
    "fg3a": 29.29,
    "fga": 89.62,
    "fta": 197.58,
    "ast": 55.57,
    "tov": 425.69,
    "oreb": 60.52,
    "dreb": 60.52,
    "stl": 632.61,
    "blk": 151.22,
    "pf": 218.92,
}
X_ATT = {"fg2": 127.33, "fg3": 242.61, "ft": 24.11}

RATE_CODES = (
    "fg2_pct",
    "fg3_pct",
    "ft_pct",
    "fg3_share",
    "fga_per_36",
    "fta_per_36",
    "ast_per_36",
    "tov_per_36",
    "oreb_per_36",
    "dreb_per_36",
    "stl_per_36",
    "blk_per_36",
    "pf_per_36",
    "pts_per_36",
    "fg3a_per_36",
    "usage_per_36",
    "ts_pct",
    "fta_rate",
    "mpg",
    "gs_share",
)
assert len(RATE_CODES) == 20

# The seven new rates as bil.features.box Features (appearance-level definitions). ``mpg`` and
# ``gs_share`` are per-game quantities and are computed from window sums only.
NEW_FEATURES: tuple[Feature, ...] = (
    _per36("pts_per_36", "pts", "offense"),
    _per36("fg3a_per_36", "fg3a", "offense"),
    Feature(
        "usage_per_36",
        "offense",
        lambda r: None if None in (r.fga, r.fta, r.tov) else 100 * r.fga + 44 * r.fta + 100 * r.tov,  # type: ignore[operator]
        lambda r: r.minutes_ms,
        MS_PER_36 // 100,
    ),
    Feature(
        "ts_pct",
        "offense",
        lambda r: None if r.pts is None else 100 * r.pts,
        lambda r: None if None in (r.fga, r.fta) else 200 * r.fga + 88 * r.fta,  # type: ignore[operator]
        1,
    ),
    Feature("fta_rate", "offense", _count("fta"), _count("fga"), 1),
)

DEMO_COLUMNS = (
    "age_z",
    "age_z2",
    "age_hinge34",
    "height_z",
    "draft_logpick",
    "draft_undrafted",
    "experience",
    "attr_missing",
)
FLAG_COLUMN = "no_minutes"


# --- Box rows --------------------------------------------------------------------------------


@dataclass(slots=True)
class BoxTable:
    """Player-game rows of every season 2003-04 to 2025-26, sorted by date, game and player."""

    season: IntArray
    day: IntArray
    regular: NDArray[np.bool_]
    player: IntArray
    team: NDArray[np.str_]
    game: NDArray[np.str_]
    values: FloatArray  # (rows, len(SUMS)): the per-row contribution to every window sum

    def __len__(self) -> int:
        return int(self.day.size)


def _top_five_proxy(team_game: NDArray[np.str_], minutes: FloatArray) -> FloatArray:
    """PIPM's proxy for a start: the player's minutes rank in his team's top five in that game."""
    order = np.lexsort((-minutes, team_game))
    ranks = np.empty(len(minutes), dtype=np.int64)
    sorted_keys = team_game[order]
    starts = np.r_[0, np.flatnonzero(sorted_keys[1:] != sorted_keys[:-1]) + 1]
    sizes = np.diff(np.r_[starts, len(order)])
    ranks[order] = np.arange(len(order)) - np.repeat(starts, sizes)
    return (ranks < 5).astype(np.float64)


def load_box(data_root: Path, digests: dict[str, str]) -> BoxTable:
    """Pinned box logs (regular season and playoffs, minutes > 0) with opening-lineup starts."""
    raw, processed = data_root / "raw", data_root / "processed"
    prefixes = "(" + ", ".join(_quote(p) for p in roles.ROLE_GAME_PREFIXES) + ")"
    sources = {s.year: s for s in season_sources()}
    parts: list[dict[str, Any]] = []
    with duckdb.connect() as db:
        for year in sorted(BOX_PINS):
            _, player_sha, _ = BOX_PINS[year]
            player, _ = _box_paths(raw, year)
            digests[str(player)] = player_sha
            data = db.execute(
                f"""
                SELECT player_id::BIGINT AS player, lpad(game_id::VARCHAR, 10, '0') AS game,
                  datediff('day', DATE '1970-01-01', game_date::DATE)::BIGINT AS day,
                  team_id::VARCHAR AS team, min::DOUBLE AS minutes,
                  coalesce(poss, 0)::DOUBLE AS poss,
                  (fgm - fg3m)::DOUBLE AS fg2m, (fga - fg3a)::DOUBLE AS fg2a,
                  fg3m::DOUBLE AS fg3m, fg3a::DOUBLE AS fg3a, ftm::DOUBLE AS ftm,
                  fta::DOUBLE AS fta, ast::DOUBLE AS ast, oreb::DOUBLE AS oreb,
                  dreb::DOUBLE AS dreb, stl::DOUBLE AS stl, blk::DOUBLE AS blk,
                  tov::DOUBLE AS tov, pf::DOUBLE AS pf
                FROM read_parquet({_quote(str(player))})
                WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) IN {prefixes}
                  AND coalesce(min, 0) > 0
                ORDER BY game_date, 2, 1
                """
            ).fetchnumpy()
            n = len(data["player"])
            started = np.full(n, np.nan)
            if year in sources:
                shim = lebron_box_prior.Season(
                    year=year,
                    player=np.asarray(data["player"], dtype=np.int64),
                    game=np.asarray(data["game"]),
                    day=np.zeros(n, dtype="datetime64[D]"),
                    team=np.asarray(data["team"]),
                    minutes=np.asarray(data["minutes"], dtype=np.float64),
                    poss=np.asarray(data["poss"], dtype=np.float64),
                    started=started,
                    counts=np.zeros((n, 1)),
                    team_games={},
                )
                lebron_box_prior.attach_starts(db, processed, shim, digests)
            else:  # 2003-04, 2011-12, 2013-14 and 2017-18 have no pilot lineups
                started = _top_five_proxy(
                    np.char.add(np.asarray(data["game"]).astype(str), np.asarray(data["team"])),
                    np.asarray(data["minutes"], dtype=np.float64),
                )
                shim = None
            if shim is not None:
                started = shim.started
            data["started"] = started
            data["year"] = np.full(n, year)
            parts.append(data)
    cat = {k: np.concatenate([np.asarray(p[k]) for p in parts]) for k in parts[0]}
    started = cat["started"]
    known = np.isfinite(started)
    values = np.column_stack(
        [
            cat["minutes"],
            np.ones(len(known)),
            known.astype(np.float64),
            np.where(known, started, 0.0),
            *(cat[name] for name in SUMS[4:]),
        ]
    ).astype(np.float64)
    return BoxTable(
        season=cat["year"].astype(np.int64),
        day=cat["day"].astype(np.int64) + EPOCH_ORDINAL,
        regular=np.char.startswith(np.asarray(cat["game"]).astype(str), "002"),
        player=cat["player"].astype(np.int64),
        team=np.asarray(cat["team"]).astype(str),
        game=np.asarray(cat["game"]).astype(str),
        values=values,
    )


def window_sums(
    box: BoxTable, mask: NDArray[np.bool_], player_index: IntArray, players: int
) -> FloatArray:
    """Per-player sums of every ``SUMS`` column over the masked rows: (players, len(SUMS))."""
    out = np.zeros((players, len(SUMS)))
    which = player_index[mask]
    for j in range(len(SUMS)):
        out[:, j] = np.bincount(which, weights=box.values[mask, j], minlength=players)
    return out


# --- Rates -----------------------------------------------------------------------------------


def league_reference(sums: FloatArray, prior: FloatArray | None = None) -> FloatArray:
    """League totals of a window, pooled with a prior season's league totals when the window is
    thin: ``prior`` is rescaled to ``LEAGUE_PAD_MINUTES`` of minutes (Original, not tuned)."""
    league = np.asarray(sums.sum(axis=0), dtype=np.float64)
    if prior is not None and prior[COL["minutes"]] > 0:
        league = league + prior * (LEAGUE_PAD_MINUTES / prior[COL["minutes"]])
    return league


def _pad(count: FloatArray, base: FloatArray, x: float, mu: float) -> FloatArray:
    return np.asarray((count + x * mu) / (base + x), dtype=np.float64)


def padded_rates(sums: FloatArray, league: FloatArray, x_scale: float = 1.0) -> FloatArray:
    """The twenty padded rates, (players, 20) in ``RATE_CODES`` order. ``x_scale`` 0 = unpadded."""
    col = {name: sums[:, i] for name, i in COL.items()}
    lg = {name: float(league[i]) for name, i in COL.items()}
    minutes = col["minutes"]
    poss48 = 48.0 * lg["poss"] / lg["minutes"] if lg["minutes"] > 0 else 96.0

    def per36(count_name: str, x_poss: float) -> FloatArray:
        mu = lg[count_name] / lg["minutes"]
        x_min = x_scale * x_poss * 48.0 / poss48
        return 36.0 * _pad(col[count_name], minutes, x_min, mu)

    def attempts(made: str, att: str, x: float) -> FloatArray:
        mu = lg[made] / lg[att] if lg[att] > 0 else 0.0
        return _pad(col[made], col[att], x_scale * x, mu)

    fg2a = per36("fg2a", X_POSS["fg2a"])
    fg3a = per36("fg3a", X_POSS["fg3a"])
    fta = per36("fta", X_POSS["fta"])
    tov = per36("tov", X_POSS["tov"])
    fg2_pct = attempts("fg2m", "fg2a", X_ATT["fg2"])
    fg3_pct = attempts("fg3m", "fg3a", X_ATT["fg3"])
    ft_pct = attempts("ftm", "fta", X_ATT["ft"])
    # fga is padded on its own (row 5); the shot mix and derived rates use padded fg2a and fg3a.
    fga_direct = _per36_fga(col, lg, x_scale, poss48)
    fga_rebuilt = fg2a + fg3a
    pts = 2.0 * fg2a * fg2_pct + 3.0 * fg3a * fg3_pct + fta * ft_pct
    denominator = 2.0 * (fga_rebuilt + 0.44 * fta)
    mu_mpg = lg["minutes"] / lg["games"] if lg["games"] > 0 else 0.0
    mu_gs = lg["starts"] / lg["g_known"] if lg["g_known"] > 0 else 0.0
    rates = {
        "fg2_pct": fg2_pct,
        "fg3_pct": fg3_pct,
        "ft_pct": ft_pct,
        "fg3_share": np.where(fga_rebuilt > 0, fg3a / np.where(fga_rebuilt > 0, fga_rebuilt, 1), 0),
        "fga_per_36": fga_direct,
        "fta_per_36": fta,
        "ast_per_36": per36("ast", X_POSS["ast"]),
        "tov_per_36": tov,
        "oreb_per_36": per36("oreb", X_POSS["oreb"]),
        "dreb_per_36": per36("dreb", X_POSS["dreb"]),
        "stl_per_36": per36("stl", X_POSS["stl"]),
        "blk_per_36": per36("blk", X_POSS["blk"]),
        "pf_per_36": per36("pf", X_POSS["pf"]),
        "pts_per_36": pts,
        "fg3a_per_36": fg3a,
        "usage_per_36": fga_rebuilt + 0.44 * fta + tov,
        "ts_pct": np.where(denominator > 0, pts / np.where(denominator > 0, denominator, 1), 0),
        "fta_rate": np.where(fga_rebuilt > 0, fta / np.where(fga_rebuilt > 0, fga_rebuilt, 1), 0),
        "mpg": (minutes + x_scale * MPG_PAD_GAMES * mu_mpg)
        / (col["games"] + x_scale * MPG_PAD_GAMES),
        "gs_share": (col["starts"] + x_scale * GS_PAD_GAMES * mu_gs)
        / (col["g_known"] + x_scale * GS_PAD_GAMES),
    }
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.column_stack([np.asarray(rates[c], dtype=np.float64) for c in RATE_CODES])
    return out


def _per36_fga(
    col: Mapping[str, FloatArray], lg: Mapping[str, float], x_scale: float, poss48: float
) -> FloatArray:
    fga = col["fg2a"] + col["fg3a"]
    mu = (lg["fg2a"] + lg["fg3a"]) / lg["minutes"]
    x_min = x_scale * X_POSS["fga"] * 48.0 / poss48
    return np.asarray(36.0 * (fga + x_min * mu) / (col["minutes"] + x_min), dtype=np.float64)


# --- Attributes (#307's RookieAttributes) ------------------------------------------------------


def season_of(day: IntArray) -> IntArray:
    """NBA season start year of an ordinal day (a date from July on belongs to the new season),
    except July to November 2020: the 2019-20 bubble and playoffs ran to October 11, 2020."""
    days = [date.fromordinal(int(d)) for d in day]

    def one(d: date) -> int:
        if d.year == 2020 and 7 <= d.month <= 11:
            return 2019
        return d.year if d.month >= 7 else d.year - 1

    return np.array([one(d) for d in days], dtype=np.int64)


@dataclass(slots=True)
class AttributeTable:
    """Per-player arrays behind ``RookieAttributes``. Rows are sorted by player ID."""

    players: IntArray
    known_as_of: IntArray  # ordinal of RookieAttributes.known_as_of
    birth: FloatArray  # ordinal, NaN when unknown
    height: FloatArray  # inches, NaN when unknown
    pick: FloatArray  # NaN when the draft slot is unknown
    undrafted: FloatArray
    first_season: IntArray

    @classmethod
    def from_rookie(
        cls, attrs: Mapping[str, RookieAttributes], first_season: Mapping[str, int]
    ) -> AttributeTable:
        ids = sorted(attrs, key=int)
        records = [attrs[i] for i in ids]
        return cls(
            players=np.array([int(i) for i in ids], dtype=np.int64),
            known_as_of=np.array([a.known_as_of.toordinal() for a in records], dtype=np.int64),
            birth=np.array([a.birth_date.toordinal() if a.birth_date else np.nan for a in records]),
            height=np.array(
                [np.nan if a.height_inches is None else a.height_inches for a in records]
            ),
            pick=np.array([np.nan if a.pick is None else a.pick for a in records]),
            undrafted=np.array([float(a.draft_status == "undrafted") for a in records]),
            first_season=np.array([first_season[i] for i in ids], dtype=np.int64),
        )

    def position(self, players: IntArray) -> IntArray:
        """Row of each player, -1 when absent."""
        at = np.minimum(np.searchsorted(self.players, players), len(self.players) - 1)
        return np.asarray(np.where(self.players[at] == players, at, -1), dtype=np.int64)

    def demographics(
        self, players: IntArray, day: IntArray, impute: FloatArray | None = None
    ) -> FloatArray:
        """The eight ``DEMO_COLUMNS``. Attributes are read as of ``max(day, known_as_of)``, so a
        value never uses a record dated after the day it describes. Missing age or height is
        imputed from ``impute`` (training mean) and flagged. Age (the three age terms) and height
        are imputed independently: a known age is never replaced because height is missing
        (#425). A veteran with an unknown birth date (one or more seasons since debut) gets the
        rookie mean age plus those seasons, and its three age terms follow from that age (#454,
        Original; minute-weighted age rises about 0.95 years per season before 2023). Rookies
        and players without a record keep the column means. ``attr_missing`` flags either one
        missing.

        ``impute=None`` is the raw mode used only by ``impute_vector`` to compute the training
        means: missing columns are left at 0 and no veteran age is imputed. That is safe because
        ``impute_vector`` keeps only rows with known attributes (#465)."""
        at = self.position(players)
        present = at >= 0
        safe = np.where(present, at, 0)
        effective = np.maximum(day, self.known_as_of[safe])
        age = (effective - self.birth[safe]) / 365.2425
        age_z = (age - 21.0) / 3.0
        height_z = (self.height[safe] - 78.0) / 5.0
        age_missing = ~present | ~np.isfinite(age_z)
        height_missing = ~present | ~np.isfinite(height_z)
        missing = age_missing | height_missing
        pick = self.pick[safe]
        draft = np.where(np.isfinite(pick), np.log1p(pick) / 4.0, 0.0)
        undrafted = np.where(present, self.undrafted[safe], 0.0)
        draft = np.where(undrafted > 0, np.log1p(60.0) / 4.0, draft)
        seasons_in = np.where(
            present,
            np.minimum(15, np.maximum(0, season_of(effective) - self.first_season[safe])),
            0,
        )
        experience = np.log1p(seasons_in).astype(np.float64)
        out = np.column_stack(
            [
                age_z,
                age_z**2,
                np.maximum(age - AGE_HINGE, 0.0) / 3.0,
                height_z,
                draft,
                undrafted,
                experience,
                missing.astype(np.float64),
            ]
        )
        for j, rows in ((0, age_missing), (1, age_missing), (2, age_missing), (3, height_missing)):
            out[rows, j] = 0.0 if impute is None else impute[j]
        veteran = age_missing & present & (seasons_in >= 1)
        if impute is not None and veteran.any():
            z = impute[0] + seasons_in[veteran] / 3.0
            out[veteran, 0] = z
            out[veteran, 1] = z**2
            out[veteran, 2] = np.maximum(21.0 + 3.0 * z - AGE_HINGE, 0.0) / 3.0
        return out


def load_attributes_without_draft(
    data_root: Path, box: BoxTable, digests: dict[str, str]
) -> AttributeTable:
    """#307 attributes for every box-log player 2003-26: debut date as ``known_as_of``, birth from
    the #217 ledger, height from the dated rosters, and no draft slot (``draft_status`` "missing"
    for everyone). Kept for the no-draft comparison; ``load_attributes`` is the primary."""
    first_day: dict[int, int] = {}
    first_year: dict[int, int] = {}
    for i in np.argsort(box.day, kind="stable"):
        p = int(box.player[i])
        if p not in first_day:
            first_day[p] = int(box.day[i])
            first_year[p] = int(box.season[i])
    ledger = data_root / PLAYER_AGE_LEDGER
    birth = load_birthdates(ledger)
    digests[str(ledger)] = _sha256(ledger)
    height: dict[str, int] = {}
    roster_first: dict[int, int] = {}
    with duckdb.connect() as db:
        for path in sorted((data_root / ROSTERS).glob("rosters_*.parquet")):
            end_year = int(path.stem.split("_")[1])
            digests[str(path)] = _sha256(path)
            for pid, text, exp in db.execute(
                "SELECT player_id, height, exp FROM read_parquet(?) WHERE player_id IS NOT NULL",
                [str(path)],
            ).fetchall():
                if end_year - 1 > first_year.get(int(pid), -1):
                    continue  # only rosters of the debut season or earlier (static-attribute rule)
                inches = _height(text)
                if inches is not None:
                    height.setdefault(str(pid), inches)
                if exp == "R" or str(exp).isdigit():
                    implied = (end_year - 1) - (0 if exp == "R" else int(exp))
                    roster_first[int(pid)] = min(roster_first.get(int(pid), implied), implied)
    attrs: dict[str, RookieAttributes] = {}
    first: dict[str, int] = {}
    for p, day in first_day.items():
        key = str(p)
        attrs[key] = RookieAttributes(
            key, date.fromordinal(day), birth.get(key), height.get(key), None, None, "missing"
        )
        first[key] = min(first_year[p], roster_first.get(p, first_year[p]))
    return AttributeTable.from_rookie(attrs, first)


def load_attributes(
    data_root: Path,
    box: BoxTable,
    digests: dict[str, str],
    draft_dir: Path | None = None,
) -> AttributeTable:
    """#307 attributes with the pinned draft history (#413): ``build_crosswalk_from_draft_history``
    on each player's debut row. A draft record is accepted only when its ``known_as_of`` is on or
    before the debut date; pre-1996 veterans stay "missing". Height is read from the debut
    season's roster and the first season from the rosters' ``exp``, never from later files."""
    draft_dir = draft_dir or data_root / DEFAULT_DRAFT_DIR
    careers: dict[str, list[Appearance]] = {}
    for i in np.argsort(box.day, kind="stable"):
        key = str(int(box.player[i]))
        if key not in careers:
            careers[key] = [
                Appearance(
                    str(box.game[i]), key, str(box.team[i]), "0", "regular",
                    date.fromordinal(int(box.day[i])), 1,
                    *([None] * 14),
                )
            ]  # fmt: skip
    ledger = data_root / PLAYER_AGE_LEDGER
    digests[str(ledger)] = _sha256(ledger)
    rosters = data_root / ROSTERS
    for path in sorted(rosters.glob("rosters_*.parquet")):
        digests[str(path)] = _sha256(path)
    crosswalk = build_crosswalk_from_draft_history(
        careers, draft_dir, rosters, load_birthdates(ledger), digests=digests
    )
    first = {
        pid: a.earlier_bio_season
        if a.earlier_bio_season is not None
        else season_start_year(careers[pid][0].game_id)
        for pid, a in crosswalk.items()
    }
    return AttributeTable.from_rookie(crosswalk, first)


# --- Season features -------------------------------------------------------------------------


@dataclass(slots=True)
class Context:
    """Everything a dated feature needs: box rows, player index, attributes, season totals."""

    box: BoxTable
    attrs: AttributeTable
    pids: IntArray
    pidx: IntArray
    season_sums: dict[int, FloatArray] = field(default_factory=dict)
    season_league: dict[int, FloatArray] = field(default_factory=dict)
    opener: dict[int, int] = field(default_factory=dict)

    @classmethod
    def build(cls, box: BoxTable, attrs: AttributeTable) -> Context:
        pids, pidx = np.unique(box.player, return_inverse=True)
        ctx = cls(box, attrs, pids, pidx.astype(np.int64))
        for s in (int(v) for v in np.unique(box.season)):
            ctx.season_sums[s] = window_sums(box, box.season == s, ctx.pidx, len(pids))
            ctx.season_league[s] = league_reference(ctx.season_sums[s])
            regular = (box.season == s) & box.regular
            if regular.any():
                ctx.opener[s] = int(box.day[regular].min())
        return ctx

    def rates(
        self, sums: FloatArray, league: FloatArray, ids: IntArray
    ) -> tuple[FloatArray, FloatArray]:
        """Padded rates and the no-minutes flag for ``ids`` (league mean rates when absent)."""
        at = np.minimum(np.searchsorted(self.pids, ids), len(self.pids) - 1)
        present = self.pids[at] == ids
        rows = np.where(present[:, None], sums[np.where(present, at, 0)], 0.0)
        flag = (rows[:, COL["minutes"]] <= 0).astype(np.float64)
        return padded_rates(rows, league), flag

    def demo_day(self, season: int, ids: IntArray) -> IntArray:
        """The demographic date of a season-level row: the opener (a debut later is applied by
        ``AttributeTable.demographics``)."""
        return np.full(ids.shape, self.opener.get(season, date(season, 10, 25).toordinal()))


def feature_matrix(
    ctx: Context,
    kind: str,
    season: int,
    ids: IntArray,
    *,
    demographics: bool,
    impute: FloatArray | None,
) -> FloatArray:
    """Mapping inputs for ``ids`` and label ``season``: ``prior-ahead`` reads season - 1 box rows,
    ``box-now`` the label season's. Columns: 20 rates, [8 demographics], no-minutes flag."""
    source = season - 1 if kind == "ahead" else season
    sums = ctx.season_sums.get(source)
    if sums is None:
        raise ValueError(f"no box rows for source season {source} (label season {season})")
    league = ctx.season_league[source]
    rates, flag = ctx.rates(sums, league, ids)
    parts = [rates]
    if demographics:
        parts.append(ctx.attrs.demographics(ids, ctx.demo_day(season, ids), impute))
    parts.append(flag[:, None])
    return np.column_stack(parts)


def column_names(demographics: bool) -> tuple[str, ...]:
    return (*RATE_CODES, *(DEMO_COLUMNS if demographics else ()), FLAG_COLUMN)


# --- Ridge mappings --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Ridge:
    names: tuple[str, ...]
    mean: FloatArray
    sd: FloatArray
    beta: FloatArray
    intercept: float
    alpha: float
    rows: int

    def predict(self, x: FloatArray) -> FloatArray:
        z = (x - self.mean) / self.sd
        return np.asarray(self.intercept + z @ self.beta, dtype=np.float64)

    def to_json(self) -> dict[str, Any]:
        return {
            "inputs": list(self.names),
            "mean": [float(v) for v in self.mean],
            "sd": [float(v) for v in self.sd],
            "beta": [float(v) for v in self.beta],
            "intercept": self.intercept,
            "alpha": self.alpha,
            "rows": self.rows,
        }


def fit_ridge(
    names: Sequence[str], x: FloatArray, y: FloatArray, w: FloatArray, alpha: float
) -> Ridge:
    """Possession-weighted ridge on standardized inputs (weights mean 1, intercept unpenalized),
    as the LEBRON box prior. A constant input has sd 1 and so gets coefficient 0."""
    if x.shape[0] == 0:
        raise ValueError("no training rows")
    w = w / w.mean()
    mean = (w[:, None] * x).sum(0) / w.sum()
    sd = np.sqrt((w[:, None] * (x - mean) ** 2).sum(0) / w.sum())
    sd = np.where(sd > 1e-12, sd, 1.0)
    z = (x - mean) / sd
    ybar = float((w * y).sum() / w.sum())
    gram = z.T @ (w[:, None] * z) + alpha * np.eye(x.shape[1])
    beta = np.linalg.solve(gram, z.T @ (w * (y - ybar)))
    return Ridge(tuple(names), mean, sd, beta, ybar, alpha, int(x.shape[0]))


Label = Mapping[tuple[int, int], tuple[float, float, float, float]]
Targets = dict[str, dict[tuple[int, int], tuple[float, float, float, float]]]
SIDES = ("off", "def")
MAPPINGS = ("ahead", "now")


@dataclass(slots=True)
class Parent:
    """One origin's fitted mappings for one variant: ``fits[(mapping, side)]``."""

    origin: str
    variant: str
    impute: FloatArray
    fits: dict[tuple[str, str], Ridge]
    label_seasons: tuple[int, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "origin": self.origin,
            "variant": self.variant,
            "label_seasons": list(self.label_seasons),
            "impute": [float(v) for v in self.impute],
            "fits": {f"{m}/{s}": r.to_json() for (m, s), r in sorted(self.fits.items())},
        }


def training_rows(
    ctx: Context,
    label: Label,
    kind: str,
    demographics: bool,
    impute: FloatArray | None,
    seasons: Sequence[int] | None = None,
) -> tuple[FloatArray, FloatArray, FloatArray, FloatArray, FloatArray, list[tuple[int, int]]]:
    """(x, y_off, y_def, w_off, w_def, keys) for an origin's labels, with the mapping's inputs."""
    by_season: dict[int, list[int]] = defaultdict(list)
    known = {int(p) for p in ctx.pids}
    for s, p in label:
        if (seasons is None or s in seasons) and p in known:
            by_season[s].append(p)
    xs: list[FloatArray] = []
    ys: list[tuple[float, float, float, float]] = []
    keys: list[tuple[int, int]] = []
    for s in sorted(by_season):
        ids = np.array(sorted(by_season[s]), dtype=np.int64)
        xs.append(feature_matrix(ctx, kind, s, ids, demographics=demographics, impute=impute))
        ys.extend(label[(s, int(p))] for p in ids)
        keys.extend((s, int(p)) for p in ids)
    y = np.array(ys)
    return np.vstack(xs), y[:, 0], y[:, 1], y[:, 2], y[:, 3], keys


def impute_vector(ctx: Context, label: Label) -> FloatArray:
    """Training mean of the demographic columns over first-season players with known age and
    height (Original); zeros when there are none."""
    rows: list[FloatArray] = []
    for s in sorted({k[0] for k in label}):
        ids = np.array(sorted(p for (t, p) in label if t == s), dtype=np.int64)
        demo = ctx.attrs.demographics(ids, ctx.demo_day(s, ids), None)
        ok = (demo[:, 7] == 0) & (demo[:, 6] < 1e-9)  # attributes known, experience 0
        if ok.any():
            rows.append(demo[ok])
    if not rows:
        return np.zeros(len(DEMO_COLUMNS))
    return np.asarray(np.vstack(rows).mean(axis=0), dtype=np.float64)


def fit_parent(
    ctx: Context, label: Label, origin: str, alpha: Mapping[str, float], *, demographics: bool
) -> Parent:
    """Fit all four ridges (two mappings, two sides) on an origin's labels."""
    impute = impute_vector(ctx, label)
    fits: dict[tuple[str, str], Ridge] = {}
    for kind in MAPPINGS:
        x, yo, yd, wo, wd, _ = training_rows(ctx, label, kind, demographics, impute)
        for side, y, w in (("off", yo, wo), ("def", yd, wd)):
            fits[(kind, side)] = fit_ridge(
                column_names(demographics), x, y, w, alpha[f"{kind}/{side}"]
            )
    seasons = tuple(sorted({k[0] for k in label}))
    return Parent(origin, "demo" if demographics else "box", impute, fits, seasons)


# --- Dated parents and alpha selection ---------------------------------------------------------


def origin_closing(closes: Mapping[str, int], reference: str, season: int) -> str | None:
    """The latest ``reference`` origin that closes ``season`` or earlier."""
    eligible = [(c, o) for o, c in closes.items() if o.startswith(reference + "@") and c <= season]
    return max(eligible)[1] if eligible else None


def select_alpha(
    ctx: Context,
    targets: Targets,
    closes: Mapping[str, int],
    grid: Sequence[float] = RIDGE_ALPHAS,
    folds: Sequence[int] = DEV_FOLDS,
) -> tuple[dict[str, float], dict[str, Any]]:
    """Per mapping and side, the alpha with the lowest pooled weighted RMSE over DARKO M9.4's
    development folds: train on the contiguous origin closing s-1, score s (demographic variant).
    Predictions are re-centered to the label-possession-weighted mean before scoring."""
    chosen: dict[str, float] = {}
    report: dict[str, Any] = {}
    for kind in MAPPINGS:
        for side_i, side in enumerate(SIDES):
            scores: dict[float, float] = {}
            for alpha in grid:
                se, ws = 0.0, 0.0
                for season in folds:
                    train_o = origin_closing(closes, "contiguous", season - 1)
                    valid_o = origin_closing(closes, "contiguous", season)
                    if train_o is None or valid_o is None or closes[valid_o] != season:
                        raise ValueError(f"no contiguous folds for {season}")
                    impute = impute_vector(ctx, targets[train_o])
                    x, yo, yd, wo, wd, _ = training_rows(ctx, targets[train_o], kind, True, impute)
                    model = fit_ridge(
                        column_names(True), x, (yo, yd)[side_i], (wo, wd)[side_i], alpha
                    )
                    vx, vyo, vyd, vwo, vwd, _ = training_rows(
                        ctx, targets[valid_o], kind, True, impute, (season,)
                    )
                    y, w = (vyo, vyd)[side_i], (vwo, vwd)[side_i]
                    pred = model.predict(vx)
                    pred = pred - float((w * pred).sum() / w.sum())
                    se += float((w * (y - pred) ** 2).sum())
                    ws += float(w.sum())
                scores[alpha] = float(np.sqrt(se / ws))
            chosen[f"{kind}/{side}"] = min(scores, key=lambda a: (scores[a], a))
            report[f"{kind}/{side}"] = {f"{a:g}": round(v, 5) for a, v in scores.items()}
    return chosen, report


def dated_parents(
    ctx: Context,
    targets: Targets,
    closes: Mapping[str, int],
    alpha: Mapping[str, float],
    seasons: Sequence[int],
) -> tuple[dict[int, dict[str, Parent] | None], dict[int, str | None]]:
    """For each output season, the demographic and box-only parents at the latest extended origin
    closing season - 1 or earlier (None when no such origin exists)."""
    cache: dict[str, dict[str, Parent]] = {}
    out: dict[int, dict[str, Parent] | None] = {}
    used: dict[int, str | None] = {}
    for season in seasons:
        origin = origin_closing(closes, "extended", season - 1)
        used[season] = origin
        if origin is None:
            out[season] = None
            continue
        if origin not in cache:
            cache[origin] = {
                "demo": fit_parent(ctx, targets[origin], origin, alpha, demographics=True),
                "box": fit_parent(ctx, targets[origin], origin, alpha, demographics=False),
            }
        out[season] = cache[origin]
    return out, used


# --- Falsification: does the demographic prior beat a box-only prior? --------------------------


def _slice_stats(
    err: dict[str, FloatArray], w: dict[str, FloatArray], mask: NDArray[np.bool_]
) -> dict[str, float]:
    out: dict[str, float] = {"rows": float(mask.sum())}
    for key in ("off", "def", "total"):
        ww = w[key][mask]
        out[f"{key}_mse"] = (
            float((ww * err[key][mask] ** 2).sum() / ww.sum()) if ww.sum() else np.nan
        )
    return out


def falsify_demographics(
    ctx: Context,
    targets: Targets,
    closes: Mapping[str, int],
    alpha: Mapping[str, float],
    *,
    resamples: int = 2000,
    seed: int = 353,
) -> dict[str, Any]:
    """Score ``prior-ahead`` with and without demographics on pre-2023 labels.

    Fold for season s: train on the latest extended origin closing s - 1 or earlier, score the
    labels of the extended origin that closes s. Slices: all players, rookies (no previous-season
    minutes), and low experience (at most two earlier seasons). The paired difference is the
    box-only minus demographic weighted MSE (positive favors the demographic prior), with a
    player-clustered bootstrap interval."""
    folds = sorted(
        c
        for o, c in closes.items()
        if o.startswith("extended@")
        and origin_closing(closes, "extended", c - 1) is not None
        and c < DEV_END.year
    )
    pooled: dict[str, dict[str, list[FloatArray]]] = {
        v: {"off": [], "def": [], "total": []} for v in ("demo", "box", "zero")
    }
    weights: dict[str, list[FloatArray]] = {"off": [], "def": [], "total": []}
    slices: dict[str, list[Any]] = {"all": [], "rookie": [], "low_experience": []}
    players: list[IntArray] = []
    per_fold: dict[str, Any] = {}
    for season in folds:
        train_o = origin_closing(closes, "extended", season - 1)
        valid_o = next(o for o, c in closes.items() if o.startswith("extended@") and c == season)
        assert train_o is not None and closes[train_o] < season and valid_o != train_o
        preds: dict[str, tuple[FloatArray, FloatArray]] = {}
        meta: tuple[FloatArray, ...] | None = None
        for variant, demographics in (("demo", True), ("box", False)):
            parent = fit_parent(ctx, targets[train_o], train_o, alpha, demographics=demographics)
            x, yo, yd, wo, wd, keys = training_rows(
                ctx, targets[valid_o], "ahead", demographics, parent.impute, (season,)
            )
            po = parent.fits[("ahead", "off")].predict(x)
            pd = parent.fits[("ahead", "def")].predict(x)
            preds[variant] = (po - (wo * po).sum() / wo.sum(), pd - (wd * pd).sum() / wd.sum())
            meta = (yo, yd, wo, wd)
            ids = np.array([k[1] for k in keys], dtype=np.int64)
            ahead_flag = x[:, -1]
        assert meta is not None
        yo, yd, wo, wd = meta
        demo_cols = ctx.attrs.demographics(ids, ctx.demo_day(season, ids), None)
        experience = np.rint(np.expm1(demo_cols[:, 6]))
        rookie = ahead_flag > 0
        low = experience <= 2
        preds["zero"] = (np.zeros_like(yo), np.zeros_like(yd))
        w_total = 0.5 * (wo + wd)
        for variant, (po, pd) in preds.items():
            pooled[variant]["off"].append(yo - po)
            pooled[variant]["def"].append(yd - pd)
            pooled[variant]["total"].append((yo + yd) - (po + pd))
        weights["off"].append(wo)
        weights["def"].append(wd)
        weights["total"].append(w_total)
        slices["all"].append(np.ones(len(ids), dtype=bool))
        slices["rookie"].append(rookie)
        slices["low_experience"].append(low)
        players.append(ids)
        per_fold[str(season)] = {
            "train_origin": train_o,
            "label_origin": valid_o,
            "rows": len(ids),
            "rookies": int(rookie.sum()),
            "low_experience": int(low.sum()),
        }
    cat = {v: {k: np.concatenate(a) for k, a in d.items()} for v, d in pooled.items()}
    w = {k: np.concatenate(a) for k, a in weights.items()}
    masks = {k: np.concatenate(a).astype(bool) for k, a in slices.items()}
    ids_all = np.concatenate(players)
    rng = np.random.default_rng(seed)
    uniq, inverse = np.unique(ids_all, return_inverse=True)
    result: dict[str, Any] = {"folds": per_fold, "alpha": dict(alpha), "slices": {}}
    for name, mask in masks.items():
        entry: dict[str, Any] = {}
        for variant in ("demo", "box", "zero"):
            entry[variant] = _slice_stats(cat[variant], w, mask)
        diffs: dict[str, Any] = {}
        for key in ("off", "def", "total"):
            ww = w[key] * mask
            d = (cat["box"][key] ** 2 - cat["demo"][key] ** 2) * ww
            point = float(d.sum() / ww.sum())
            num = np.bincount(inverse, weights=d, minlength=len(uniq))
            den = np.bincount(inverse, weights=ww, minlength=len(uniq))
            draws = []
            for _ in range(resamples):
                pick = rng.integers(0, len(uniq), len(uniq))
                draws.append(float(num[pick].sum()) / max(float(den[pick].sum()), 1e-12))
            lo, hi = np.percentile(draws, [2.5, 97.5])
            diffs[key] = {
                "box_minus_demo_mse": point,
                "ci95": [float(lo), float(hi)],
                "demo_better": bool(lo > 0),
            }
        entry["paired"] = diffs
        result["slices"][name] = entry
    return result


# --- Season-ahead prior and the rolling box layer ----------------------------------------------


def prior_rows(ctx: Context, parent: Mapping[str, Parent], season: int) -> dict[str, Any]:
    """``prior-ahead`` for every player with minutes in season - 1 or season, at the season opener
    (a debut later than the opener is the demographic date), for both variants."""
    here = ctx.season_sums.get(season)
    prev = ctx.season_sums.get(season - 1)
    seen = np.zeros(len(ctx.pids), dtype=bool)
    for sums in (here, prev):
        if sums is not None:
            seen |= sums[:, COL["minutes"]] > 0
    ids = ctx.pids[seen]
    out: dict[str, Any] = {
        "season": np.full(len(ids), season, dtype=np.int64),
        "player_id": ids,
    }
    for variant, demographics in (("demo", True), ("box", False)):
        p = parent[variant]
        x = feature_matrix(ctx, "ahead", season, ids, demographics=demographics, impute=p.impute)
        tag = "" if variant == "demo" else "box_"
        out[f"{tag}p_off"] = p.fits[("ahead", "off")].predict(x)
        out[f"{tag}p_def"] = p.fits[("ahead", "def")].predict(x)
    out["no_minutes"] = x[:, -1]
    demo = ctx.attrs.demographics(ids, ctx.demo_day(season, ids), parent["demo"].impute)
    out["experience"] = np.rint(np.expm1(demo[:, 6]))
    out["attr_missing"] = demo[:, 7]
    out["as_of_day"] = np.maximum(
        ctx.demo_day(season, ids), ctx.attrs.known_as_of[ctx.attrs.position(ids).clip(0)]
    ).astype(np.int64)
    out["after_opener"] = (out["as_of_day"] > ctx.demo_day(season, ids)).astype(np.float64)
    return out


def prior_as_of(rows: Mapping[str, Any], day: int) -> dict[str, Any]:
    """The season-ahead rows a consumer may use on ``day`` (ordinal): ``as_of_day <= day``.
    A rookie's row is dated at his debut, so it must not be read earlier."""
    keep = np.asarray(rows["as_of_day"]) <= day
    return {k: np.asarray(v)[keep] for k, v in rows.items()}


def rolling_box(
    ctx: Context,
    parent: Mapping[str, Parent],
    season: int,
    cutoff: date,
    window_days: int = 90,
) -> dict[str, Any]:
    """P (``prior-ahead``, demographics at ``cutoff``) and B90 (``box-now`` on the 90-day window)
    for the players known by ``cutoff``, both variants. The window is regular-season games in
    [max(cutoff - 90, opener), cutoff): a game on ``cutoff`` or later never enters."""
    box = ctx.box
    opener = ctx.opener[season]
    day = cutoff.toordinal()
    start = max(day - window_days, opener)
    in_window = (box.season == season) & box.regular & (box.day >= start) & (box.day < day)
    sums = window_sums(box, in_window, ctx.pidx, len(ctx.pids))
    if season - 1 not in ctx.season_sums:
        raise ValueError(f"no previous-season box rows for {season}")
    league = league_reference(sums, ctx.season_league[season - 1])
    so_far = window_sums(box, (box.season == season) & (box.day < day), ctx.pidx, len(ctx.pids))
    prev = ctx.season_sums.get(season - 1)
    recent = so_far[:, COL["minutes"]] > 0
    if prev is not None:
        recent |= prev[:, COL["minutes"]] > 0
    # A returning veteran who missed season - 1 stays in the universe while he has box minutes
    # inside R's 1,825-day exposure horizon before the cutoff (#425). Strictly before `cutoff`:
    # no future appearance this season decides membership.
    lately = window_sums(
        box, (box.day >= day - MAX_AGE_DAYS) & (box.day < day), ctx.pidx, len(ctx.pids)
    )
    recent |= lately[:, COL["minutes"]] > 0
    at = ctx.attrs.position(ctx.pids)
    known = np.where(at >= 0, ctx.attrs.known_as_of[at.clip(0)], np.iinfo(np.int64).max) <= day
    debut = np.where(at >= 0, ctx.attrs.known_as_of[at.clip(0)], 0) >= opener
    keep = known & (recent | debut)
    ids = ctx.pids[keep]
    out: dict[str, Any] = {
        "season": np.full(len(ids), season, dtype=np.int64),
        "cutoff": np.full(len(ids), day, dtype=np.int64),
        "player_id": ids,
        "minutes_90": sums[keep, COL["minutes"]],
    }
    assert prev is not None
    prior_sums = prev
    prior_league = ctx.season_league[season - 1]
    prior_rates = padded_rates(prior_sums[keep], prior_league)
    now_rates = padded_rates(sums[keep], league)
    flag_prior = (prior_sums[keep, COL["minutes"]] <= 0).astype(np.float64)
    flag_now = (sums[keep, COL["minutes"]] <= 0).astype(np.float64)
    for variant, demographics in (("demo", True), ("box", False)):
        p = parent[variant]
        tag = "" if variant == "demo" else "box_"
        extra = (
            [ctx.attrs.demographics(ids, np.full(len(ids), day, dtype=np.int64), p.impute)]
            if demographics
            else []
        )
        x_ahead = np.column_stack([prior_rates, *extra, flag_prior])
        x_now = np.column_stack([now_rates, *extra, flag_now])
        out[f"{tag}p_off"] = p.fits[("ahead", "off")].predict(x_ahead)
        out[f"{tag}p_def"] = p.fits[("ahead", "def")].predict(x_ahead)
        out[f"{tag}b90_off"] = p.fits[("now", "off")].predict(x_now)
        out[f"{tag}b90_def"] = p.fits[("now", "def")].predict(x_now)
    return out


# --- Build ------------------------------------------------------------------------------------

TARGETS_DIR = Path("processed/rapm_targets/issue-28-v1")
OUTPUT_SEASONS = tuple(range(2006, 2026))


def prepare(data_root: Path, digests: dict[str, str]) -> tuple[Context, Targets, dict[str, int]]:
    box = load_box(data_root, digests)
    ctx = Context.build(box, load_attributes(data_root, box, digests))
    targets, closes = lebron_box_prior.load_targets(data_root / TARGETS_DIR, digests)
    return ctx, targets, closes


def run_prior(data_root: Path, out: Path) -> dict[str, Any]:
    """Select alpha, fit the dated parents, run the falsification and write season-ahead priors."""
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    started = time.perf_counter()
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    digests: dict[str, str] = {}
    ctx, targets, closes = prepare(data_root, digests)
    alpha, alpha_report = select_alpha(ctx, targets, closes)
    parents, used = dated_parents(ctx, targets, closes, alpha, OUTPUT_SEASONS)
    falsification = falsify_demographics(ctx, targets, closes, alpha)
    no_draft = Context.build(ctx.box, load_attributes_without_draft(data_root, ctx.box, {}))
    falsification_no_draft = falsify_demographics(no_draft, targets, closes, alpha)
    columns: dict[str, list[FloatArray]] = defaultdict(list)
    for season in OUTPUT_SEASONS:
        parent = parents[season]
        if parent is None:
            continue
        for key, value in prior_rows(ctx, parent, season).items():
            columns[key].append(value)
    write_parquet(
        staging / "prior_ahead.parquet", {k: np.concatenate(v) for k, v in columns.items()}
    )
    unique = {
        o: p for s in OUTPUT_SEASONS if (p := parents[s]) is not None for o in [p["demo"].origin]
    }
    report = {
        "alpha": alpha,
        "alpha_search_rmse": alpha_report,
        "parent_origin_by_season": {str(s): o for s, o in used.items()},
        "parents": {
            o: {v: p.to_json() for v, p in pair.items()} for o, pair in sorted(unique.items())
        },
        "falsification": falsification,
        "falsification_no_draft": falsification_no_draft,
    }
    (staging / "parents.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n")
    manifest = {
        "contract": CONTRACT,
        "git_commit": _git_commit(),
        "code_sha256": {sys.modules[__name__].__name__: _sha256(Path(__file__))},
        "config": {
            "alphas": list(RIDGE_ALPHAS),
            "dev_folds": list(DEV_FOLDS),
            "min_label_possessions": MIN_LABEL_POSSESSIONS,
            "league_pad_minutes": LEAGUE_PAD_MINUTES,
            "output_seasons": list(OUTPUT_SEASONS),
            "draft_slot": "pinned SportsDataverse draft history (#413), known_as_of <= debut date",
            "selected_alpha": alpha,
        },
        "input_sha256": dict(sorted(digests.items())),
        "outputs": {
            "prior_ahead.parquet": _sha256(staging / "prior_ahead.parquet"),
            "parents.json": _sha256(staging / "parents.json"),
        },
        "python": platform.python_version(),
        "runtime_seconds": round(time.perf_counter() - started, 1),
        "peak_rss_bytes": peak_rss_bytes(),
    }
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run_prior(args.data_root, args.out)


if __name__ == "__main__":
    main()
