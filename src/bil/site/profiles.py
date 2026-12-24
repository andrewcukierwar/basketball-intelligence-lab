"""What the player pages show besides the rating: skills, type, comparisons, matchups (#797).

Everything describes finished games. Nothing here is an input to a forecast.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from math import floor
from pathlib import Path
from typing import Any

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.models import four_factors
from bil.site import library as lib
from bil.site import scale
from bil.site.source import SourceError, rows

Rows = list[dict[str, Any]]
SIDES = ("offense", "defense")
LAST_WEIGHT = 0.5  # last season's possessions, when this season's style is still unsure
COMPARED = 5
AGE_SPAN = 4.0  # years that count as one standard deviation
MIN_TYPE_MINUTES = 100
#: Rates on the page: name, sum over numerator, over denominator, scale, whether more is better
SKILLS: tuple[tuple[str, str, str, float, bool], ...] = (
    ("Points per 75", "pts", "possessions", 75, True),
    ("True shooting %", "pts", "2 * (fga + 0.44 * fta)", 100, True),
    ("Usage %", "used", "possessions", 100, True),
    ("Three-point tries per 75", "fg3a", "possessions", 75, True),
    ("Three-point %", "fg3m", "fg3a", 100, True),
    ("Free throw tries per 75", "fta", "possessions", 75, True),
    ("Assist %", "assisted", "possessions", 100, True),
    ("Turnovers per 75", "tov", "possessions", 75, False),
    ("Offensive rebound %", "offensive_boards", "possessions", 100, True),
    ("Defensive rebound %", "defensive_boards", "possessions", 100, True),
    ("Steals per 75", "stl", "possessions", 75, True),
    ("Blocks per 75", "blk", "possessions", 75, True),
    ("Fouls per 75", "pf", "possessions", 75, False),
)
KINDS = {
    "prballhandler": "Pick-and-roll, handling", "prrollman": "Pick-and-roll, rolling",
    "isolation": "Isolation", "postup": "Post-up", "spotup": "Spot-up", "handoff": "Handoff",
    "offscreen": "Off a screen", "cut": "Cut", "transition": "Transition",
    "offrebound": "Putback", "misc": "Other",
}  # fmt: skip
COMPONENTS = {
    "quality": "Shot quality", "making": "Shot making", "passing": "Passing",
    "rebound": "Rebounding", "turnover": "Turnovers", "foul": "Fouls",
    "free_throw": "Free throws", "expired": "End of clock",
}  # fmt: skip


@dataclass(frozen=True)
class Library:
    seasons: lib.Columns
    play_types: lib.Columns
    last: int

    @classmethod
    def open(cls, root: Path, season: int) -> Library:
        folder = root / "library"
        if not folder.exists():
            raise SourceError("no player library: run python -m bil.site.library")
        manifest = json.loads((folder / "manifest.json").read_text())
        for name, digest in manifest["files"].items():
            if sha256_file(folder / name) != digest:
                raise SourceError(f"{name} changed after the library was made")
        if manifest["last_season"] != season - 1:
            raise SourceError("the player library does not end with last season")
        seasons, kinds = (_columns(folder / f"{n}.parquet") for n in ("seasons", "play_types"))
        if "team_id" not in seasons:
            raise SourceError("the player library has no teams: make it again (#892)")
        if "offense" not in seasons:
            raise SourceError("the player library has no offense and defense: make it again (#921)")
        seasons |= scale.shown(seasons)
        return cls(seasons, kinds, season - 1)


def _columns(path: Path) -> lib.Columns:
    import pyarrow.parquet as pq  # type: ignore[import-untyped]

    return {k: np.array(v) for k, v in pq.read_table(path).to_pydict().items()}


def percentile(value: float, others: np.ndarray[Any, Any]) -> int:
    """Share of ``others`` below ``value``, counting ties as half."""
    below = (others < value).sum() + 0.5 * (others == value).sum()
    return round(100 * float(below) / max(len(others), 1))


def skills(logs: Path, before: str, regular: int) -> dict[int, Rows]:
    """This season's rates, each with its rank among players with ``regular`` minutes."""
    terms = ", ".join(
        f"100.0 * CAST({top} AS DOUBLE) / nullif({under}, 0) * {scale / 100} AS s{i}"
        for i, (_, top, under, scale, _) in enumerate(SKILLS)
    )
    found = rows(
        "WITH g AS (SELECT *, CASE WHEN poss >= 1 THEN poss ELSE min * 2.05 END AS p "
        "FROM read_parquet(?) WHERE game_id LIKE '002%' AND game_date < ? AND min > 0), "
        "t AS (SELECT player_id, sum(min) AS minutes, sum(p) AS possessions, sum(pts) AS pts, "
        "sum(fga) AS fga, sum(fta) AS fta, sum(fg3a) AS fg3a, sum(fg3m) AS fg3m, sum(tov) AS tov, "
        "sum(stl) AS stl, sum(blk) AS blk, sum(pf) AS pf, sum(p * usg_pct) AS used, "
        "sum(p * ast_pct) AS assisted, sum(p * oreb_pct) AS offensive_boards, "
        "sum(p * dreb_pct) AS defensive_boards FROM g GROUP BY 1) "
        f"SELECT player_id, minutes, {terms} FROM t",  # noqa: S608 - fixed names only
        logs, before,
    )  # fmt: skip
    out: dict[int, Rows] = {int(r["player_id"]): [] for r in found}
    for i, (name, *_, more) in enumerate(SKILLS):
        pool = np.array(
            [r[f"s{i}"] for r in found if r["minutes"] >= regular and r[f"s{i}"] is not None]
        )
        for r in found:
            value = r[f"s{i}"]
            if value is None or not len(pool):
                continue
            place = percentile(value, pool)
            out[int(r["player_id"])].append(
                {"name": name, "value": round(value, 1), "percentile": place if more else 100 - place}
            )  # fmt: skip
    return out


def current_style(
    logs: Path, before: str, season: int, library: Library, heights: Mapping[int, float]
) -> tuple[dict[int, int], lib.FloatArray]:
    """Style of everyone who has played, with half of last season's possessions added."""
    now = lib.season_sums(logs, season, before)
    past = library.seasons
    last = {int(p): i for i, p in enumerate(past["player_id"]) if past["season"][i] == library.last}
    sums = {k: now[k].astype(np.float64).copy() for k in lib.SUMS}
    for j, p in enumerate(now["player_id"].tolist()):
        if p in last:
            for k in lib.SUMS:
                sums[k][j] += LAST_WEIGHT * past[k][last[p]]
    tall = np.array([heights.get(p, np.nan) for p in now["player_id"].tolist()])
    z = lib.standard(lib.style(sums, tall), sums["minutes"])
    known = np.flatnonzero(sums["minutes"] >= MIN_TYPE_MINUTES)
    return {int(now["player_id"][j]): n for n, j in enumerate(known)}, z[known]


def comparisons(who: int, z: lib.FloatArray, age: float | None, library: Library) -> Rows:
    """The past seasons most like this one in style and age, at most one per other player."""
    past = library.seasons
    their = np.column_stack([past[f"z_{name}"] for name in lib.STYLE])
    gap = ((their - z) ** 2).sum(1)
    if age is not None:
        gap = gap + np.nan_to_num(((past["age"] - age) / AGE_SPAN) ** 2, nan=4.0)
    out: Rows = []
    seen = {who}
    for i in np.argsort(gap, kind="stable"):
        other = int(past["player_id"][i])
        if other in seen:
            continue
        seen.add(other)
        net = float(past["net"][i])
        out.append({
            "id": other, "name": str(past["name"][i]), "season": int(past["season"][i]),
            "age": None if np.isnan(past["age"][i]) else round(float(past["age"][i])),
            "similarity": round(100 * float(np.exp(-gap[i] / (2 * len(lib.STYLE))))),
            "net": None if np.isnan(net) else round(net, 1),
        })  # fmt: skip
        if len(out) == COMPARED:
            break
    return out


#: Defense only. Box scores say little about defense, so the model reads starters' minutes as good
#: and takes back what they earn by scoring. Apart, the two look like defensive skills (#888).
ROLE = ("minutes", "scoring", "threes", "playmaking")


def tenth(value: float) -> int:
    """``value`` in tenths, rounded as the browser rounds it."""
    return int(10 * Decimal(value).quantize(Decimal("0.1"), ROUND_HALF_UP))


def defense_parts(parts: Mapping[str, float], shown: float) -> dict[str, float]:
    """Join the role parts, and round all to tenths that add up to the rating as shown."""
    if abs(sum(parts.values()) - shown) > 0.006:  # ``shown`` has two decimals
        raise SourceError("the parts of a defense rating do not add up to it")
    joined = {k: v for k, v in parts.items() if k not in ROLE}
    if len(joined) < len(parts):
        joined["role"] = sum(parts[k] for k in ROLE if k in parts)
    return _tenths(joined, shown)


def _tenths(parts: Mapping[str, float], shown: float) -> dict[str, float]:
    """``parts`` in tenths that add up to ``shown`` as the page rounds it."""
    tenths = {k: floor(10 * v) for k, v in parts.items()}
    short = tenth(shown) - sum(tenths.values())
    for k in sorted(parts, key=lambda k: tenths[k] - 10 * parts[k])[:short]:
        tenths[k] += 1
    return {k: v / 10 for k, v in tenths.items()}


def factors(
    pieces: Mapping[str, Sequence[float]] | None, shown: Mapping[str, float]
) -> dict[str, dict[str, float]] | None:
    """A player's rating as four factors that add up to it (ADR-0119); ``None`` without a split."""
    if pieces is None or not np.isfinite([pieces[s] for s in SIDES]).all():
        return None
    out = {}
    for side, name in enumerate(SIDES):
        own = np.array([pieces[name]]) * scale.SIDES[name]
        made = four_factors.ledger(np.array([shown[name]]), own, side)[0]
        out[name] = _tenths(
            dict(zip(four_factors.FACTORS, made.tolist(), strict=True)), shown[name]
        )
    return out


def play_types(library: Library, least: int = 100) -> dict[int, dict[str, Rows]]:
    """Last season's play types: how often, and points per possession with its rank."""
    t = library.play_types
    out: dict[int, dict[str, Rows]] = {int(p): {} for p in t["player_id"]}
    for side, label in (("off", "offense"), ("def", "defense")):
        for kind, name in KINDS.items():
            if f"{side}_{kind}_poss" not in t:
                continue
            tries, points, share = (
                np.array(t[f"{side}_{kind}_{k}"], dtype=float) for k in ("poss", "pts", "share")
            )
            with np.errstate(invalid="ignore", divide="ignore"):
                worth = points / tries
            pool = worth[np.nan_to_num(tries) >= least / 2]
            for i, p in enumerate(t["player_id"].tolist()):
                if np.isnan(tries[i]) or np.nansum(t[f"{side}_poss_listed"][i]) < least:
                    continue
                place = percentile(worth[i], pool) if tries[i] >= 20 and len(pool) >= 20 else None
                if place is not None and side == "def":
                    place = 100 - place
                out[int(p)].setdefault(label, []).append({
                    "name": name, "share": round(float(share[i]), 3), "possessions": int(tries[i]),
                    "points": round(float(worth[i]), 2), "percentile": place,
                })  # fmt: skip
    for sides in out.values():
        for listed in sides.values():
            listed.sort(key=lambda r: -r["share"])
    return out


def matchups(
    path: Path, games: Sequence[str], offense: Mapping[int, float], spots: Mapping[int, str]
) -> dict[int, dict[str, Any]]:
    """Whom each player guarded this season: how good they were on offense, and their positions."""
    found = rows(
        "SELECT def_person_id AS d, off_person_id AS o, sum(matchup_minutes_sort) AS seconds, "
        "sum(partial_possessions) AS possessions, sum(player_points) AS points "
        "FROM read_parquet(?) WHERE list_contains(?, game_id) GROUP BY 1, 2",
        path, list(games),
    )  # fmt: skip
    out: dict[int, dict[str, Any]] = {}
    by: dict[int, Rows] = {}
    for r in found:
        by.setdefault(int(r["d"]), []).append(r)
    for d, faced in by.items():
        total = sum(r["possessions"] for r in faced)
        rated = [(r["possessions"], offense[int(r["o"])]) for r in faced if int(r["o"]) in offense]
        if total < 100 or not rated:
            continue
        spot = {"G": 0.0, "F": 0.0, "C": 0.0}
        for r in faced:
            for letter in (at := spots.get(int(r["o"]), "").split("-")):
                if letter in spot:
                    spot[letter] += r["possessions"] / len(at)
        placed = sum(spot.values()) or 1.0
        most = sorted(faced, key=lambda r: -r["possessions"])[:6]
        out[d] = {
            "possessions": round(total),
            "faced": round(sum(p * v for p, v in rated) / sum(p for p, _ in rated), 2),
            "positions": {k: round(v / placed, 2) for k, v in spot.items()},
            "most": [
                {"id": int(r["o"]), "possessions": round(r["possessions"]), "points": int(r["points"])}  # noqa: E501
                for r in most
            ],
        }  # fmt: skip
    levels = np.array([v["faced"] for v in out.values()])
    for v in out.values():
        v["percentile"] = percentile(v["faced"], levels)
    return out


def happened(impact: Rows, credit: Rows) -> dict[int, dict[str, Any]]:
    """#794's hindsight value this season: raw and luck-adjusted impact, and game credits.

    It says what a player's minutes were worth. It never feeds a rating or a forecast.
    """
    out: dict[int, dict[str, Any]] = {}
    for r in impact:
        g = {k.removeprefix("postgame_"): v for k, v in r.items()}
        out[int(g["player_id"])] = {
            "possessions": round(g["possessions"]), "sd": round(g["sd_net"], 2),
            "points": round(g["raw_points"], 1),
            **{k: {s: round(g[f"{k}_{s[:3]}"], 2) for s in ("offense", "defense", "net")}
               for k in ("raw", "adjusted", "luck")},
        }  # fmt: skip
    games: dict[int, Rows] = {}
    for r in credit:
        games.setdefault(int(r["player_id"]), []).append(r)
    for who, mine in games.items():
        mine.sort(key=lambda r: str(r["game_id"]))
        out.setdefault(who, {})["credit"] = {
            "games": len(mine),
            "wpa": round(sum(r["postgame_wpa_total"] for r in mine), 2),
            "points": round(sum(r["postgame_points_total"] for r in mine), 1),
            "parts": [
                {"name": label, "points": round(sum(r[f"postgame_points_{k}"] for r in mine), 1),
                 "wpa": round(sum(r[f"postgame_wpa_{k}"] for r in mine), 2)}
                for k, label in COMPONENTS.items()
            ],
            "log": [
                {"game_id": r["game_id"], "points": round(r["postgame_points_total"], 1),
                 "wpa": round(r["postgame_wpa_total"], 3)}
                for r in mine
            ],
        }  # fmt: skip
    return out
