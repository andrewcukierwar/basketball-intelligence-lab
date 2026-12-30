"""The skills package of the EPM replica: context, related skills, rim and other twos (#1047).

    python scripts/m15_skills_context.py shots SKILLS OUT
    python scripts/m15_skills_context.py lists SKILLS OUT --upstream UPSTREAM
    python scripts/m15_skills_context.py fit SKILLS OUT [--seasons 2019 2020 2021] [--stats ...]
    python scripts/m15_skills_context.py score SKILLS OUT [--seasons 2019 2020 2021]

SKILLS is the output of ``m15_stage2.py skills``: the rows and the present skills. ``shots`` counts
each player's twos at the rim from the season shot files. ``fit`` prints no loss. ``score`` compares
with the present skills, given the same opponent and context, by the rules frozen on #1047. No EPM
value and no market data is read.
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import m15_stage2 as stage2
import m15_thin_slice as thin
import numpy as np

from bil.data.player_games import SHARES
from bil.models import game_values_1038 as gv
from bil.models import skills_1031 as sk
from bil.models import skills_1047 as sc
from bil.models.lebron.roles import _csv_rows

ROOT = Path(__file__).resolve().parents[1]
NEW = {"rim_rate": ("rim", "off_poss"), "rim_pct": ("rim_made", "rim"), "mid_rate": ("other", "off_poss"), "mid_pct": ("other_made", "other")}  # fmt: skip
NEW_SHARES = ("rim_pct", "mid_pct")
OLD = stage2.ALL  # the skills that feed the ratings
ARMS = {"full against present": ("full", "control"), "context against present": ("context", "control"),
        "full against context": ("full", "context"), "knowing the context": ("control", "old")}  # fmt: skip
SLACK = 0.01  # of what the present skill gains on the league rate


def shots(job: tuple[Path, int]) -> np.ndarray:
    """Game, player, rim attempts and makes, all twos and makes, from a season's shot files."""
    raw, year = job
    parts = []
    for po in ("", "po_"):
        # Seasons can hold several captures of the same pinned file; the first by name serves
        found = sorted(
            (raw / f"{year}-{(year + 1) % 100:02d}").glob(f"*/shotdetail_{po}{year}.tar.xz")
        )
        for r in _csv_rows(found[0]):
            if r["SHOT_TYPE"].startswith("2"):
                parts.append((int(r["GAME_ID"]), int(r["PLAYER_ID"]), r["SHOT_ZONE_BASIC"] == "Restricted Area", r["SHOT_MADE_FLAG"] == "1"))  # fmt: skip
    a = np.array(parts, dtype=np.int64)
    key, of = np.unique(a[:, 0] * 10_000_000 + a[:, 1], return_inverse=True)
    rim, made = a[:, 2], a[:, 3]
    return np.column_stack([key, *(np.bincount(of, v).astype(np.int64) for v in (rim, rim * made, np.ones(len(a)), made))])  # fmt: skip


def seen(r: dict[str, np.ndarray], table: np.ndarray) -> np.ndarray:
    """The shot file's counts on the rows; nobody without a two is in it."""
    key = r["game"] * 10_000_000 + r["player"]
    spot = np.minimum(np.searchsorted(table[:, 0], key), len(table) - 1)
    out: np.ndarray = np.where((table[spot, 0] == key)[:, None], table[spot, 1:], 0).astype(float)
    return out


def loaded(skills: Path, out: Path) -> tuple[dict[str, np.ndarray], sk.Games]:
    r = dict(np.load(skills / "rows.npz"))
    c = sc.split(r["d_two_pct"], r["n_two_pct"], seen(r, np.load(out / "shots.npy")))
    for s, (n, d) in NEW.items():
        r[f"n_{s}"], r[f"d_{s}"] = c[n], c[d] if d in c else np.where(np.isnan(c[n]), np.nan, r["d_two_rate"])  # fmt: skip
    return r, sk.Games(*(r[k] for k in ("player", "day", "season", "playoffs", "opponent", "poss", "age", "traits")))  # fmt: skip


def lists(upstream: Path, skills: Path, out: Path, last: int = 2024) -> None:
    """Who was expected in every team's game: the T-30 table, before 2016-17 the last ten games."""
    r = np.load(skills / "rows.npz")
    c = duckdb.execute(f"""SELECT game_id::BIGINT game, team_id team, player_id player, min_t30 AS minutes,
            date_diff('day', DATE '1990-01-01', game_date::DATE) AS day
        FROM '{upstream}/minutes_v2_2027.parquet' WHERE season_end <= {last}
        QUALIFY row_number() OVER (PARTITION BY game_id, player_id ORDER BY min_t30 DESC, team_id) = 1""").fetchnumpy()
    late = {k: np.asarray(v) for k, v in c.items()}
    past = np.flatnonzero((r["season"] < thin.T30) & (r["m"] > 0))
    row, who, size = gv.recent_minutes(r["team"][past], r["day"][past], r["player"][past], r["m"][past])  # fmt: skip
    row = past[row]
    made = {k: np.r_[r[k][row], late[k]] for k in ("team", "day")}
    made |= {"player": np.r_[who, late["player"]], "minutes": np.r_[size, late["minutes"]]}
    # A listed player's side is the one of the list, whoever he then played for
    key = late["game"] * 10_000_000 + late["player"]
    order = np.argsort(key)
    want = r["game"] * 10_000_000 + r["player"]
    spot = order[np.minimum(np.searchsorted(key[order], want), len(key) - 1)]
    team = np.where(key[spot] == want, late["team"][spot], r["team"])
    host = np.unique((r["game"] * 10_000_000_000 + r["team"])[r["home"]])
    home = np.isin(r["game"] * 10_000_000_000 + team, host)
    made["side"] = made["team"] * 100_000 + made["day"]
    np.savez(out / "lists.npz", **made, row_side=team * 100_000 + r["day"], row_home=home)


def against(skills: Path, s: str) -> np.ndarray:
    """A present skill against the league of the day."""
    with np.load(skills / f"skill-{s}.npz") as z:
        rate, league = z["rate"], z["league"]
    if s in SHARES:
        return np.asarray(rate - league)
    return np.asarray(np.clip(np.log(np.maximum(rate, 1e-6) / np.maximum(league, 1e-6)), -3, 3))


def surroundings(r: dict[str, np.ndarray], skills: Path, out: Path, own: np.ndarray, stat: str) -> tuple[np.ndarray, list[str]]:  # fmt: skip
    """The columns of context, and their names. A skill that is a column already is not added twice."""
    with np.load(out / "lists.npz") as z:
        e = sc.Lists(z["side"], z["player"], z["minutes"])
        side, home, day = z["row_side"], z["row_home"], z["day"]
    team_day, back = np.unique(side, return_inverse=True)
    second = np.r_[False, np.diff(team_day) == 1][back]
    # What was known of an expected player that morning: his latest row. Rows of the day itself exist
    # for everyone on a T-30 list, but before 2016-17 only for those who then played
    late = day >= r["day"][r["season"] == thin.T30].min()
    key = r["player"] * 100_000 + r["day"]
    at = np.searchsorted(key, e.player * 100_000 + day + late) - 1
    known = (at >= 0) & (r["player"][np.maximum(at, 0)] == e.player)
    cost = {"two_rate": 1.0, "three_rate": 1.0, "ft_rate": 0.44, "turnovers": 1.0}
    use = {s: np.load(skills / f"skill-{s}.npz") for s in cost}
    mine, usual = (sum(cost[s] * use[s][k] for s in cost) for k in ("rate", "league"))
    values = {"usage": np.log(np.maximum(mine, 1e-6) / np.maximum(usual, 1e-6)),
              "three_rate": against(skills, "three_rate"), "assists": against(skills, "assists")}  # fmt: skip
    if stat not in values:
        values["same skill"] = own
    columns = [home - 0.5, second.astype(float)]
    for v in values.values():
        columns.append(sc.mates(e, np.where(known, v[at], 0.0), side, r["player"]))
    return np.column_stack(columns), ["home", "second game in two days", *(f"teammates: {k}" for k in values)]  # fmt: skip


def one(job: tuple[str, Path, Path, tuple[int, ...], tuple[str, ...]]) -> dict[str, Any]:
    stat, skills, out, seasons, arms = job
    r, g = loaded(skills, out)
    share = stat in SHARES or stat in NEW_SHARES
    s = sk.Stat(r[f"n_{stat}"], r[f"d_{stat}"], share)
    lg = sk.league(g, s)
    opp = sk.opponent(g, s, lg)
    first = int(g.season[s.held].min()) + 1
    if stat in NEW:
        # The present engine on a new stat: its control, and the start of its slopes
        old = np.full(len(lg), np.nan)
        for season in range(max(first, min(seasons) - sc.SEASONS), max(seasons) + 1):
            p = sk.prepare(g, s, lg, opp, season)
            at, value, _ = sk.apply(g, s, p, sk.tune(g, s, lg, p, season), season)
            old[at] = value
        own = old - lg if share else np.log(np.maximum(old, 1e-6) / np.maximum(lg, 1e-6))
    else:
        old, own = np.load(skills / f"skill-{stat}.npz")["rate"], against(skills, stat)
    level, names = surroundings(r, skills, out, own, stat)
    before = sc.usual(g.player, g.day, level, r["m"] > 0)
    related = {k: against(skills, k) for k in sc.RELATED if k != stat}
    keep = {k: np.full(len(lg), np.nan) for k in ("control", "context", "context neutral", "full", "full neutral")}  # fmt: skip
    said: dict[str, Any] = {}
    for season in seasons:
        if season < first:
            continue  # a stat without an earlier season
        for arm in arms:
            more = related if arm == "full" else {}
            row, made = sc.season_of(g, s, lg, opp, old, level, before, more, season)
            keep[arm][row], keep[f"{arm} neutral"][row], keep["control"][row] = made.known, made.neutral, made.control  # fmt: skip
            said.setdefault(str(season), {})[arm] = {
                "half-life days, possessions, pull": (10**made.fit.params).tolist(), "context": dict(zip(names, made.slopes[1:].tolist(), strict=True)),
                "related": dict(zip(more, made.fit.mean[len(made.fit.mean) - len(more):].tolist(), strict=True))}  # fmt: skip
    np.savez(out / f"skill-{stat}.npz", league=lg, opponent=opp, old=old, **keep)
    (out / f"{stat}.json").write_text(json.dumps(said, indent=1))
    return {"stat": stat, "share": share}


def drawn(change: np.ndarray, gain: np.ndarray, pick: np.ndarray) -> tuple[np.ndarray, float]:
    """Change over gain for all weeks, then for each draw of whole weeks; and how often the floor held.

    The gain of a draw counts as at least half the gain of all weeks, so that a small or negative one
    can neither blow up a change nor turn its sign.
    """
    whole = gain.sum()
    if whole <= 0:
        raise ValueError("no unit: the present skill does not beat the league rate")
    base = gain[pick].sum(1)
    many = change[pick].sum(1) / np.maximum(base, whole / 2)
    return np.r_[change.sum() / whole, many], float((base < whole / 2).mean())


def score(skills: Path, out: Path, seasons: tuple[int, ...]) -> dict[str, Any]:
    r, g = loaded(skills, out)
    use = np.isin(g.season, seasons)
    weeks, week = np.unique(g.day[use] // 7, return_inverse=True)
    pick = np.random.default_rng(1047).integers(0, len(weeks), (4000, len(weeks)))
    said: dict[str, Any] = {}
    sums: dict[str, list[np.ndarray]] = {}
    for stat in (*OLD, *NEW):
        share = stat in SHARES or stat in NEW_SHARES
        n, d = r[f"n_{stat}"][use], r[f"d_{stat}"][use]
        with np.load(out / f"skill-{stat}.npz") as z:
            f = {k: z[k][use] for k in ("full", "context", "control", "old", "league")}
        ok = ~np.isnan(n) & (np.nan_to_num(d) > 0) & ~np.isnan(sum(f.values()))
        lost = {}
        for k, v in f.items():
            rate = np.clip(v[ok], 1e-6, 0.99 if share else None)
            lost[k] = np.bincount(week[ok], sk.loss(n[ok], d[ok], rate, share), len(weeks))
        gain = lost["league"] - lost["old"]
        said[stat] = {
            "rows": int(ok.sum()),
            "present skill beats the league rate": bool(gain.sum() > 0),
        }
        if gain.sum() <= 0:
            continue
        for name, (a, b) in ARMS.items():
            x, said[stat]["draws at the floor"] = drawn(lost[a] - lost[b], gain, pick)
            said[stat][name] = [float(x[0]), *np.quantile(x[1:], [0.025, 0.975]).tolist()]
            if stat in OLD:
                sums.setdefault(name, []).append(x)
    said["package"] = {"skills": len(sums["full against present"])}
    for name, xs in sums.items():
        mean = np.mean(xs, axis=0)
        said["package"][name] = [float(mean[0]), *np.quantile(mean[1:], [0.025, 0.975]).tolist()]
    p = said["package"]
    full = p["full against present"][0] < 0 and p["full against context"][0] < 0
    context = p["context against present"][0] < 0 or p["context against present"][2] <= SLACK
    p["kept"] = "full" if full else "context" if context else "present"
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("mode", choices=("shots", "lists", "fit", "score"))
    parser.add_argument("skills", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--upstream", type=Path, help="for lists")
    parser.add_argument("--stats", nargs="+", default=[*NEW, *OLD], choices=(*NEW, *OLD))
    parser.add_argument("--seasons", type=int, nargs="+", default=[2019, 2020, 2021])
    parser.add_argument(
        "--arms", nargs="+", default=["context", "full"], choices=("context", "full")
    )
    parser.add_argument("--workers", type=int, default=4)
    a = parser.parse_args()
    seasons = tuple(a.seasons)
    if max(seasons) > 2024:
        raise SystemExit("2024-25 and later stay closed")
    a.out.mkdir(parents=True, exist_ok=True)
    if a.mode == "lists":
        lists(a.upstream, a.skills, a.out)
        return
    if a.mode == "score":
        said = score(a.skills, a.out, seasons)
        (a.out / f"score-{min(seasons)}-{max(seasons)}.json").write_text(json.dumps(said, indent=1))
        for k, v in said.items():
            print(k, json.dumps(json.loads(json.dumps(v), parse_float=lambda q: round(float(q), 4))))  # fmt: skip
        return
    with ProcessPoolExecutor(a.workers) as pool:
        if a.mode == "shots":
            jobs = [(a.repo_root / "data/raw", y) for y in range(1996, 2024)]
            table = np.concatenate(list(pool.map(shots, jobs)))
            np.save(a.out / "shots.npy", table[np.argsort(table[:, 0])])
            return
        for said in pool.map(one, [(s, a.skills, a.out, seasons, tuple(a.arms)) for s in a.stats]):
            print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()
