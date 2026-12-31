"""Per-game counts for the daily EPM replica: play-by-play, matchups, tracking, possessions (#1047).

    python scripts/m15_epm_daily_inputs.py {plays,pairs,days,counts} SOURCES OUT

SOURCES is a JSON file of local paths: ``rows`` (player-games with rim and midrange twos), ``panels``
(possessions by season), ``raw`` (season folders with the play-by-play archives), ``late_plays``
(this season's play-by-play), ``pairs`` (list of matchup files), ``hustle``, ``late_tracking`` (folder
of box tracking files), ``exports``. All of it is private and stays out of the repository. No EPM
value is read here.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import pickle
import sys
import tarfile
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models import epm_daily as ed

EPOCH = date(1990, 1, 1).toordinal()
FIRST, LAST = 2011, 2027
GAME = 10_000_000
ZONES = ("rim", "short", "long", "corner", "above")
PLAYS = (
    *(f"{z}_{k}" for z in ZONES for k in ("tries", "made", "assisted")),
    "pullup_twos_made", "offensive_fouls", "fouls_off_shots", "turnovers", "live_turnovers",
)  # fmt: skip
TRACKED = {
    "reboundChancesOffensive": "trk_rebound_chances_offensive",
    "touches": "trk_touches",
    "defendedAtRimFieldGoalsMade": "trk_defended_at_rim_field_goals_made",
    "defendedAtRimFieldGoalsAttempted": "trk_defended_at_rim_field_goals_attempted",
}
HUSTLE = (*TRACKED.values(), "hus_contested_shots", "hus_contested_shots_2pt", "hus_charges_drawn",
          "hus_offensive_box_outs", "hus_defensive_box_outs")  # fmt: skip
PAIRS = ("fga", "threes", "fta", "assists", "turnovers")


def zone(x: float, y: float, feet: float, three: bool) -> str:
    if three:
        return "corner" if abs(x) >= 215 and y <= 95 else "above"
    return "rim" if (x * x + y * y) ** 0.5 <= 42 else "short" if feet < 14 else "long"


def count(rows: Iterable[dict[str, Any]]) -> np.ndarray:
    """Game, player and the counts of ``PLAYS`` from play-by-play of the third version."""
    at = {k: i for i, k in enumerate(PLAYS)}
    table: dict[tuple[int, int], np.ndarray] = {}
    for r in rows:
        kind, sub = r["actionType"].strip(), r["subType"].lower()
        if kind not in ("Made Shot", "Missed Shot", "Turnover", "Foul") or r["personId"] in ("0", ""):  # fmt: skip
            continue
        v = table.setdefault((int(r["gameId"]), int(r["personId"])), np.zeros(len(PLAYS)))
        if kind.endswith("Shot"):
            made, three = kind == "Made Shot", "3PT" in r["description"]
            z = zone(float(r["xLegacy"] or 0), float(r["yLegacy"] or 0), float(r["shotDistance"] or 0), three)  # fmt: skip
            v[at[f"{z}_tries"]] += 1
            v[at[f"{z}_made"]] += made
            v[at[f"{z}_assisted"]] += made and "AST)" in r["description"]
            v[at["pullup_twos_made"]] += made and not three and ("pull" in sub or "step back" in sub)  # fmt: skip
        elif kind == "Turnover":
            v[at["turnovers"]] += 1
            v[at["live_turnovers"]] += sub in ("bad pass", "lost ball")
        elif "offensive" in sub:
            v[at["offensive_fouls"]] += 1
        elif not any(w in sub for w in ("shooting", "loose", "tech")):
            v[at["fouls_off_shots"]] += 1
    return np.column_stack([np.array(list(table)), np.array(list(table.values()))])


def archive(path: Path) -> np.ndarray:
    with tarfile.open(path) as t:
        member = next(m for m in t if m.isfile())
        f = t.extractfile(member)
        assert f is not None
        return count(csv.DictReader(io.TextIOWrapper(f, "utf8")))


def plays(src: dict[str, Any], out: Path, workers: int) -> None:
    files = []
    for y in range(FIRST, LAST - 1):
        for po in ("", "po_"):
            found = sorted(Path(src["raw"]).glob(f"{y}-{(y + 1) % 100:02d}/*/nbastatsv3_{po}{y}.tar.xz"))  # fmt: skip
            files += found[:1]
    with ProcessPoolExecutor(workers) as pool:
        parts = list(pool.map(archive, files))
    parts.append(count(later(src["late_plays"])))
    if "more_plays" in src:  # play-in games and cup finals, which the archives leave out
        folder, games = src["more_plays"]
        chosen = ", ".join(map(str, json.loads(Path(games).read_text())))
        parts.append(count(later(f"{folder}/*.parquet", f"WHERE game_id::BIGINT IN ({chosen})")))
    np.save(out / "plays.npy", np.vstack(parts))


def later(path: str, where: str = "") -> list[dict[str, Any]]:
    """Play-by-play of the SportsDataverse release, with the names of the archives."""
    found: list[dict[str, Any]] = (
        duckdb.sql(f"""SELECT game_id::VARCHAR "gameId",
        action_type "actionType", coalesce(sub_type, '') "subType",
        coalesce(person_id, 0)::VARCHAR "personId", coalesce(description, '') description,
        x_legacy "xLegacy", y_legacy "yLegacy", shot_distance "shotDistance"
        FROM read_parquet('{path}', union_by_name=true) {where}""")
        .df()
        .to_dict("records")
    )
    return found


def tracking(folder: Path, fields: Iterable[str] = TRACKED) -> tuple[np.ndarray, np.ndarray]:
    fields = list(fields)
    keys, values = [], []
    for f in sorted(folder.glob("*.json")):
        box = json.loads(f.read_text())["boxScorePlayerTrack"]
        for side in ("homeTeam", "awayTeam"):
            for p in (box.get(side) or {}).get("players", []):
                keys.append(int(box["gameId"]) * GAME + p["personId"])
                values.append([p["statistics"][k] or 0 for k in fields])
    return np.array(keys), np.array(values, float)


def rows_of(keys: np.ndarray, want: np.ndarray) -> np.ndarray:
    """Where each wanted key is among the keys, -1 for nowhere."""
    order = np.argsort(keys, kind="stable")
    at = np.minimum(np.searchsorted(keys[order], want), len(keys) - 1)
    return np.where(keys[order][at] == want, order[at], -1)


class Table:
    """The player-games that were played, sorted by player and day."""

    def __init__(self, path: str):
        with np.load(path) as z:
            at = np.flatnonzero(z["m"] > 0)
            self.r = {k: z[k][at] for k in z.files}
        self.off, self.dfn = self.n("d_two_rate"), self.n("d_steals")
        self.games = ed.Games(self.r["player"], self.r["day"], (self.off + self.dfn) / 2)
        self.id = self.r["game"].astype(np.int64) * GAME + self.r["player"]

    def n(self, k: str) -> np.ndarray:
        return np.nan_to_num(self.r[k]).astype(float)


def to_box(count: np.ndarray, box: np.ndarray, season: np.ndarray) -> np.ndarray:
    """A count scaled to the box score's total of its season.

    The feeds changed what they count: matchups held 1.10 shots per shot of the box score until
    2025-26 and 0.98 since, free throws 0.75 and 0.97, shots faced at the rim 1.03 and 0.87.
    A factor is a season's unit, so it is taken from all of the season's games we hold.
    """
    n = int(season.max()) + 1
    ours, theirs = (np.bincount(season, np.nan_to_num(x), n) for x in (count, box))
    out: np.ndarray = count * np.where(ours > 0, theirs / np.maximum(ours, 1e-9), 1.0)[season]
    return out


def pairs(src: dict[str, Any], out: Path) -> None:
    """Matchup pairs with the player-game rows of both players, possessions counted once."""
    t = Table(src["rows"])
    files = " UNION ALL BY NAME ".join(f"SELECT * FROM '{p}'" for p in src["pairs"])
    d = duckdb.sql(f"""SELECT game_id::BIGINT game, off_player_id o, def_player_id d,
        possessions, field_goals_attempted fga, threes_attempted threes, free_throws_attempted fta,
        assists, turnovers FROM ({files}) WHERE possessions > 0""").fetchnumpy()
    o, e = (rows_of(t.id, d["game"] * GAME + d[k]) for k in "od")
    ok = (o >= 0) & (e >= 0)
    print("pairs with both players:", round(float(ok.mean()), 4))
    d = {k: np.asarray(v)[ok] for k, v in d.items()}
    games, at = np.unique(d["game"], return_inverse=True)
    here = np.flatnonzero(np.isin(t.r["game"], games))
    on = np.bincount(np.searchsorted(games, t.r["game"][here]), t.dfn[here], len(games))
    ratio = np.bincount(at, d["possessions"]) / on
    # Some games of 2018-19 count every possession twice
    scale = np.where(ratio > 1.5, 0.5, 1.0) * ((ratio > 0.5) & (ratio < 2.4))
    print("games", len(games), "counted twice", int((ratio > 1.5).sum()), "left out", int((scale == 0).sum()))  # fmt: skip
    np.savez(out / "pairs.npz", o=o[ok], d=e[ok], possessions=d["possessions"] * scale[at],
             **{k: d[k] * (scale[at] > 0) for k in PAIRS})  # fmt: skip


def season_days(job: tuple[str, Path, int]) -> str:
    """A season's possessions as daily equations; seats are positions among all players."""
    panels, out, y = job
    ids = np.load(out / "ids.npy")
    with np.load(Path(panels) / f"{y - 1}.npz") as z:
        q = {k: z[k] for k in z.files}
    order = np.argsort(q["day"], kind="stable")
    place = np.empty(len(order), np.int64)
    place[order] = np.arange(len(order))
    line = np.argsort(place[q["idx"]], kind="stable")
    c = q["ctx"][order]
    margin = c[:, 1] / 10
    late = (c[:, 4] + c[:, 5]) > 0
    context = np.column_stack([c[:, 0], margin, margin * late, ~q["reg"][order]]).astype(float)
    seats = np.concatenate([np.searchsorted(ids, q["off"]), len(ids) + np.searchsorted(ids, q["defn"])], 1)  # fmt: skip
    days = ed.day_pieces(q["day"][order].astype(np.int64) - EPOCH, context, q["Y"][order][:, :2].astype(float),
                         place[q["idx"]][line], q["base"][line], seats[line])  # fmt: skip
    small = {d: ed.Day(p.columns, p.gram.astype(np.float32), p.right) for d, p in days.items()}
    (out / f"days-{y}.pkl").write_bytes(pickle.dumps(small))
    return f"{y}: {len(days)} days"


def days(src: dict[str, Any], out: Path, workers: int) -> None:
    ids: set[int] = set()
    for y in range(FIRST, LAST + 1):
        with np.load(Path(src["panels"]) / f"{y - 1}.npz") as z:
            ids |= set(np.unique(z["off"]).tolist()) | set(np.unique(z["defn"]).tolist())
    np.save(out / "ids.npy", np.array(sorted(ids)))
    with ProcessPoolExecutor(workers) as pool:
        jobs = [(src["panels"], out, y) for y in range(FIRST, LAST + 1)]
        print(*pool.map(season_days, jobs), sep="; ")


def counts(src: dict[str, Any], out: Path) -> None:
    """Made and possible of every hidden stat that needs no rating, one row per player-game."""
    t = Table(src["rows"])
    game, n = t.r["game"], len(t.id)
    c: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    h = duckdb.sql(f"SELECT game_id::BIGINT * {GAME} + person_id k, {', '.join(HUSTLE)} FROM '{src['hustle']}'").fetchnumpy()  # fmt: skip
    at = rows_of(np.asarray(h["k"]), t.id)
    v = {k: np.where(at >= 0, np.ma.filled(h[k].astype(float), np.nan)[at], np.nan) for k in HUSTLE}
    key, late = tracking(Path(src["late_tracking"]))
    at = rows_of(key, t.id)
    for j, k in enumerate(TRACKED.values()):
        v[k] = np.where(at >= 0, late[at, j], v[k])
    names, of = np.unique(game, return_inverse=True)
    for prefix, sign in (("trk", "trk_touches"), ("hus", "hus_contested_shots")):
        # A game in which nobody touched the ball was not recorded; zeros there are no counts
        none = np.bincount(of, np.nan_to_num(v[sign]), len(names))[of] == 0
        for k in v:
            if k.startswith(prefix):
                v[k] = np.where(none, np.nan, v[k])
    tries, made = (v[f"trk_defended_at_rim_field_goals_{k}"] for k in ("attempted", "made"))
    box = np.where(np.isfinite(tries), t.n("n_rim_rate"), 0)
    scaled = to_box(tries, box, t.r["season"])
    made, tries = made * scaled / np.maximum(tries, 1), scaled
    c["rim made against"], c["rim tries against"] = (made, t.dfn), (tries, t.dfn)
    for name, k in (
                    ("offensive rebound chances", "trk_rebound_chances_offensive"),
                    ("contested twos", "hus_contested_shots_2pt"), ("charges", "hus_charges_drawn"),
                    ("offensive box-outs", "hus_offensive_box_outs"),
                    ("defensive box-outs", "hus_defensive_box_outs")):  # fmt: skip
        c[name] = (v[k], t.dfn)
    c["rim share against"] = (made, tries)
    for name, k in (("fouls", "fouls"), ("offensive chances", "oreb_chances"),
                    ("offensive rebounds won", "oreb_won"), ("midrange share", "mid_pct")):  # fmt: skip
        c[name] = (t.r[f"n_{k}"], t.r[f"d_{k}"])
    p = np.load(out / "pairs.npz")
    on = np.bincount(p["d"], p["possessions"], n)
    have = np.isin(game, np.unique(game[on > 0]))
    on = to_box(on, np.where(have, t.dfn, 0), t.r["season"])
    two, three = t.n("n_two_rate"), t.n("n_three_rate")
    box_of = {"fga": two + three, "threes": three, "fta": t.n("n_ft_rate"),
              "assists": t.n("n_assists"), "turnovers": t.n("n_turnovers")}  # fmt: skip
    g = {k: to_box(np.bincount(p["d"], p[k], n), x * have, t.r["season"]) for k, x in box_of.items()}  # fmt: skip
    for k in ("fga", "threes", "fta", "assists", "turnovers"):
        c[f"guarded {k}"] = (g[k], on)
    for k, x in (("fga", g["fga"]), ("twos", g["fga"] - g["threes"]), ("turnovers", g["turnovers"])):  # fmt: skip
        c[f"{k} against"] = (x, np.where(have, t.dfn, 0))
    for k, j in (("height", 0), ("center", 3), ("guard", 4)):
        c[f"guarded {k}"] = (np.bincount(p["d"], p["possessions"] * t.r["traits"][p["o"], j], n), np.bincount(p["d"], p["possessions"], n))  # fmt: skip
    a = np.load(out / "plays.npy")
    key = a[:, 0].astype(np.int64) * GAME + a[:, 1].astype(np.int64)
    at = rows_of(key, t.id)
    q = np.where((at >= 0)[:, None], a[at, 2:], 0)
    played = np.where(np.isin(game, np.unique(a[:, 0]).astype(np.int64)), t.off, 0)
    w = {k: q[:, i] for i, k in enumerate(PLAYS)}
    assisted = sum(w[f"{z}_assisted"] for z in ZONES)
    c["assisted shots"] = (assisted, played)
    c["unassisted shots"] = (sum(w[f"{z}_made"] for z in ZONES) - assisted, played)
    for name, k in (("rim tries", "rim_tries"), ("pull-up twos", "pullup_twos_made"),
                    ("offensive fouls", "offensive_fouls"), ("fouls off shots", "fouls_off_shots")):  # fmt: skip
        c[name] = (w[k], played)
    c["dead turnovers"] = (w["turnovers"] - w["live_turnovers"], played)
    print("play-by-play found for", round(float((at >= 0)[(played > 0) & (t.r["m"] > 5)].mean()), 4))  # fmt: skip
    x = np.zeros((n, 2 * len(c)), np.float32)
    for i, (made, of_) in enumerate(c.values()):
        ok = np.isfinite(made) & np.isfinite(of_)
        x[:, 2 * i], x[:, 2 * i + 1] = np.where(ok, made, 0), np.where(ok, of_, 0)
    np.save(out / "counts.npy", x)
    (out / "counts.json").write_text(json.dumps(list(c)))


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("mode", choices=("plays", "pairs", "days", "counts"))
    parser.add_argument("sources", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    a = parser.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    src = json.loads(a.sources.read_text())
    if a.mode in ("plays", "days"):
        {"plays": plays, "days": days}[a.mode](src, a.out, a.workers)
    else:
        {"pairs": pairs, "counts": counts}[a.mode](src, a.out)


if __name__ == "__main__":
    sys.exit(main())
