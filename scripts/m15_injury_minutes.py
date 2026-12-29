"""Do players back from injury, or on managed minutes, play less than projected? (#1002, step 1)

    python scripts/m15_injury_minutes.py UPSTREAM OUT

UPSTREAM holds ``minutes_v2_2027.parquet``. Reads the saved injury reports, which carry a published
time only, so the study is diagnostic. Seasons 2021-22 to 2023-24 decide; earlier ones only teach the
trial corrections. Margins are not read. The design is registered on #1002.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from bil.models.apex_upstream import minutes
from bil.models.apex_upstream.config import BuildConfig

ROOT = Path(__file__).resolve().parents[1]
CONTEXT = "data/processed/game-context-v4-coach-two-column-r3/game_context.parquet"
REPORTS = "data/processed/injury-unified-v1"
FIRST, DECIDE = 2019, (2022, 2023, 2024)
GROUPS = ("back after 1-2", "back after 3-9", "back after 10+", "one appearance since",
          "two appearances since", "injury management", "reconditioning", "rest")  # fmt: skip
ORDER = (5, 6, 7, 0, 1, 2, 3, 4)  # whose correction a player in several groups takes
WORDS = {
    "injury management": r"injury\s*management|\bmaintenance\b",
    "reconditioning": r"reconditioning",
    "rest": r"\brest\b",
}
DRAWS, LIMIT, ENOUGH, SEASON_ENOUGH, SHRINK = 4000, 1.0, 100, 30, 100


def load(upstream: Path, root: Path) -> pd.DataFrame:
    """Everyone listed at T-30, with the latest report published by then."""
    here = Path()
    cfg = BuildConfig(root, here, here, here, here, None, date(2026, 12, 27), frozenset())
    db = duckdb.connect()
    # The build's own tip times, from the finished seasons' context
    object.__setattr__(cfg, "out", (root / CONTEXT).parent)
    db.register("games", minutes._regular_and_playoff_games(cfg, db)[["game_id", "season_end", "tip_utc"]])  # fmt: skip
    return db.execute(f"""
        WITH subs AS (
            SELECT s.game_id, s.team_id::BIGINT team_id, s.source, s.published_at
            FROM '{root / REPORTS}/submissions.parquet' s JOIN games g USING (game_id)
            WHERE s.season_end BETWEEN {FIRST} AND {max(DECIDE)} AND s.state = 'reported'
              AND s.published_at <= g.tip_utc - INTERVAL '30 minutes'
            QUALIFY row_number() OVER (PARTITION BY game_id, team_id
                ORDER BY published_at DESC, (source = 'official_pdf') DESC) = 1),
        said AS (
            SELECT l.game_id, l.team_id, p.player_id::BIGINT player_id,
                   bool_or(p.status = 'out') AS is_out, string_agg(lower(p.reason), ' | ') AS reason
            FROM subs l JOIN '{root / REPORTS}/players.parquet' p
              ON l.game_id = p.game_id AND l.team_id = p.team_id::BIGINT
             AND l.source = p.source AND l.published_at = p.published_at
            WHERE p.player_id IS NOT NULL GROUP BY 1, 2, 3)
        SELECT m.season_end season, m.game_id, m.game_date, m.team_id, m.player_id, m.p_play,
               m.cond_min, m.min_t30, m.actual_min, m.actual_played,
               m.st_doubtful, m.st_questionable,
               subs.game_id IS NOT NULL AS report, coalesce(said.is_out, false) AS is_out, said.reason
        FROM '{upstream}/minutes_v2_2027.parquet' m
        LEFT JOIN subs USING (game_id, team_id) LEFT JOIN said USING (game_id, team_id, player_id)
        WHERE m.season_end BETWEEN {FIRST} AND {max(DECIDE)}
        ORDER BY m.season_end, m.team_id, m.player_id, m.game_date, m.game_id""").fetchdf()


def spells(d: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each row, from the team's earlier games: straight games out, and since an absence of three
    or more, how often he has played and whether that count still holds.

    ``d`` is sorted by season, team, player and day. A game without a report ends the count, and so
    does a game of the team for which he was not listed.
    """
    game = d.groupby(["season", "team_id"])["game_date"].rank("dense").astype(int).to_numpy()
    who = list(zip(d["season"], d["team_id"], d["player_id"], strict=True))
    is_out, report = d["is_out"].to_numpy(bool), d["report"].to_numpy(bool)
    played = d["actual_played"].to_numpy() == 1
    n = len(d)
    streak, since, held = np.zeros(n, int), np.zeros(n, int), np.zeros(n, bool)
    run, count, open_ = 0, 0, False
    for i in range(n):
        if i == 0 or who[i] != who[i - 1] or game[i] != game[i - 1] + 1:
            run, count, open_ = 0, 0, False
        streak[i], since[i], held[i] = run, count, open_
        if not report[i]:
            run, count, open_ = 0, 0, False
        elif is_out[i]:
            run += 1
            if run >= 3:
                count, open_ = 0, True
        else:
            run = 0
            count += int(open_ and played[i])
    return streak, since, held


def groups(d: pd.DataFrame) -> np.ndarray:
    streak, since, held = spells(d)
    can = d["report"].to_numpy(bool) & ~d["is_out"].to_numpy(bool)
    reason = d["reason"].fillna("")
    made = [
        can & (streak >= 1) & (streak <= 2),
        can & (streak >= 3) & (streak <= 9),
        can & (streak >= 10),
        can & held & (since == 1),
        can & held & (since == 2),
    ]
    made += [can & reason.str.contains(w, regex=True).to_numpy(bool) for w in WORDS.values()]
    return np.column_stack(made)


def excess(error: np.ndarray, cell: np.ndarray, member: np.ndarray, use: np.ndarray) -> np.ndarray:
    """Members' errors less the mean error of the other rows of their cell; nan without others."""
    n = int(cell.max()) + 1
    other = use & ~member
    size = np.bincount(cell[other], minlength=n)
    total = np.bincount(cell[other], error[other], minlength=n)
    mean = np.divide(total, size, out=np.full(n, np.nan), where=size > 0)
    at = use & member
    out: np.ndarray = error[at] - mean[cell[at]]
    return out


def contrast(error: np.ndarray, cell: np.ndarray, member: np.ndarray, use: np.ndarray,
             weight: np.ndarray, who: np.ndarray) -> np.ndarray:  # fmt: skip
    """``excess``'s mean for every row of ``weight``, which says how often each player is drawn."""
    _, c = np.unique(cell[use], return_inverse=True)
    n, k, mine = weight.shape[1], int(c.max()) + 1, member[use]

    def totals(on: np.ndarray, v: np.ndarray) -> np.ndarray:
        t = np.bincount(who[use][on] * k + c[on], v[on], n * k).reshape(n, k)
        out: np.ndarray = weight @ t
        return out

    one, e = np.ones(len(c)), error[use]
    group, group_n, other, other_n = (
        totals(on, v) for on, v in ((mine, e), (mine, one), (~mine, e), (~mine, one))
    )
    there = other_n > 0
    mean = np.divide(other, other_n, out=np.zeros_like(other), where=there)
    size = (group_n * there).sum(1)
    top = ((group - group_n * mean) * there).sum(1)
    result: np.ndarray = np.divide(top, size, out=np.full(len(size), np.nan), where=size > 0)
    return result


def holm(p: list[float]) -> list[float]:
    order, out, top = np.argsort(p), [0.0] * len(p), 0.0
    for i, j in enumerate(order):
        top = max(top, min(1.0, (len(p) - i) * p[j]))
        out[j] = top
    return out


def study(d: pd.DataFrame) -> dict[str, Any]:
    member, season = groups(d), d["season"].to_numpy()
    report = d["report"].to_numpy(bool) & ~d["is_out"].to_numpy(bool)
    played = d["actual_played"].to_numpy() == 1
    team = d.groupby(["game_id", "team_id"])["actual_min"].transform("sum").to_numpy()
    print("team minutes by the listed players:", np.quantile(team, [0, 0.01, 0.5, 1]).round(1))
    actual = np.nan_to_num(d["actual_min"].to_numpy(float))
    chance = np.minimum(d["p_play"].to_numpy() * 5, 4).astype(int)
    error, cell, use = {}, {}, {}
    for k, forecast in (("if he played", "cond_min"), ("overall", "min_t30")):
        f = d[forecast].to_numpy(float)
        error[k] = actual - f
        cell[k] = (season - FIRST) * 100 + np.minimum(f // 5, 9).astype(int) * 10
        use[k] = report & (played if k == "if he played" else True)
    cell["overall"] = cell["overall"] + chance
    deciding = np.isin(season, DECIDE)
    player = d["player_id"].to_numpy()
    names, who = np.unique(player, return_inverse=True)
    here = np.unique(who[deciding & report])
    draw = np.random.default_rng(1002).multinomial(
        len(here), np.full(len(here), 1 / len(here)), DRAWS
    )
    weight = np.zeros((DRAWS + 1, len(names)))
    weight[0], weight[np.ix_(range(1, DRAWS + 1), here)] = 1, draw
    said: dict[str, Any] = {"rows": int((report & deciding).sum()), "tests": {}}
    for j, name in enumerate(GROUPS):
        for k in error:
            on = use[k] & deciding
            at = on & member[:, j]
            gap = excess(error[k], cell[k], member[:, j], on)
            ok = ~np.isnan(gap)
            gap, when = gap[ok], season[at][ok]
            whole, *many = contrast(error[k], cell[k], member[:, j], on, weight, who)
            if not np.isclose(whole, gap.mean()):
                raise ArithmeticError("the draws are not of the reported mean")
            some = np.array(many)[~np.isnan(many)]
            limits = np.quantile(some, [0.025, 0.975]).tolist()
            p = max(2 * min(float((some <= 0).mean()), float((some >= 0).mean())), 1 / DRAWS)
            by = {int(s): [int((when == s).sum()), float(gap[when == s].mean())] for s in DECIDE if (when == s).any()}  # fmt: skip
            signs = {np.sign(v) for n, v in by.values() if n >= SEASON_ENOUGH}
            said["tests"][f"{name}, {k}"] = {
                "rows": len(gap), "players": len(np.unique(player[at][ok])), "without others": int((~ok).sum()),
                "projected": float((actual - error[k])[at].mean()), "actual": float(actual[at].mean()),
                "error": float(error[k][at].mean()), "against others": float(gap.mean()),
                "interval": limits, "p": p, "seasons": by, "one sign": len(signs) == 1,
                "played less projected chance": float((played - d["p_play"].to_numpy())[report & deciding & member[:, j]].mean()),
            }  # fmt: skip
    tests = said["tests"]
    for t, p in zip(tests.values(), holm([t["p"] for t in tests.values()]), strict=True):
        t["p, Holm"] = p
        low, high = t["interval"]
        if p < 0.05 and abs(t["against others"]) >= LIMIT and t["rows"] >= ENOUGH and t["one sign"]:
            t["reading"] = "needs a correction"
        else:
            t["reading"] = "already right" if -LIMIT < low and high < LIMIT else "unresolved"
    everyone = {k: error[k][use[k] & deciding] for k in error}
    said["everyone's mean error"] = {k: float(v.mean()) for k, v in everyone.items()}
    # Added after the result, to see where the difference comes from
    status = np.select([d["st_doubtful"] == 1, d["st_questionable"] == 1, d["reason"].notna()],
                       ["doubtful", "questionable", "probable or available"], "not on the report")  # fmt: skip
    back = np.where(member[:, :3].any(1), "first chance back", "others")
    part = d[report & deciding].groupby([back[report & deciding], status[report & deciding]])
    said["by today's status"] = {
        f"{a}, {b}": {"rows": len(v), "projected chance": float(v["p_play"].mean()),
                      "played": float(v["actual_played"].mean())}
        for (a, b), v in part
    }  # fmt: skip
    said["trial corrections"] = corrections(d, member, error, cell, use, actual)
    return said


def corrections(d: pd.DataFrame, member: np.ndarray, error: dict[str, np.ndarray],
                cell: dict[str, np.ndarray], use: dict[str, np.ndarray],
                actual: np.ndarray) -> dict[str, Any]:  # fmt: skip
    """Each season corrected with what earlier seasons showed, for all groups alike."""
    season = d["season"].to_numpy()
    said: dict[str, Any] = {}
    mine = np.full(len(d), -1)
    for j in reversed(ORDER):
        mine[member[:, j]] = j
    for k, forecast in (("if he played", "cond_min"), ("overall", "min_t30")):
        f = d[forecast].to_numpy(float)
        new = f.copy()
        for s in DECIDE:
            for j in range(len(GROUPS)):
                gap = excess(error[k], cell[k], member[:, j], use[k] & (season < s))
                gap = gap[~np.isnan(gap)]
                shift = gap.sum() / (len(gap) + SHRINK)
                new[(season == s) & (mine == j)] += shift
        new = np.maximum(new, 0)
        if k == "overall":
            whole = pd.Series(new).groupby([d["game_id"].to_numpy(), d["team_id"].to_numpy()]).transform("sum")  # fmt: skip
            new *= 240 / whole.to_numpy()
        gain = np.abs(actual - new) - np.abs(actual - f)
        # Added after the result: a mean correction is judged fairly by squared error
        square = (actual - new) ** 2 - (actual - f) ** 2
        on = np.isin(season, DECIDE) & d["report"].to_numpy(bool)
        if k == "if he played":
            on &= d["actual_played"].to_numpy() == 1
        said[k] = {"everyone": [int(on.sum()), float(np.abs(actual - f)[on].mean()), float(gain[on].mean())],
                   "in a group": [int((on & (mine >= 0)).sum()), float(np.abs(actual - f)[on & (mine >= 0)].mean()),
                                  float(gain[on & (mine >= 0)].mean())]}  # fmt: skip
        said[f"{k}, squared"] = {"everyone": [float(((actual - f)[on] ** 2).mean()), float(square[on].mean())]} | {
            name: float(square[on & member[:, j]].mean())
            for j, name in enumerate(GROUPS) if (on & member[:, j]).any()}  # fmt: skip
        said[k] |= {name: [int((on & member[:, j]).sum()), float(gain[on & member[:, j]].mean())]
                    for j, name in enumerate(GROUPS) if (on & member[:, j]).any()}  # fmt: skip
    return said


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    parser.add_argument("--count-only", action="store_true", help="group sizes, no outcome")
    parser.add_argument("upstream", type=Path)
    parser.add_argument("out", type=Path)
    a = parser.parse_args()
    d = load(a.upstream, a.repo_root)
    if a.count_only:
        size = groups(d)
        print(pd.DataFrame(size, columns=GROUPS).groupby(d["season"]).sum().to_string())
        print(d.groupby("season")["report"].mean().round(3).to_dict())
        return
    said = study(d)
    a.out.write_text(json.dumps(said, indent=1))
    print(json.dumps(said, indent=1))


if __name__ == "__main__":
    main()
