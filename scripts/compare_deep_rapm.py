"""Run deep_rapm's PlayByPlayV3 possession parser offline and compare it with a BIL build.

Research comparison for #133 (docs/research/v3-native-engine-comparison.md). deep_rapm
(https://github.com/aaronjdanielson/deep_rapm, MIT, (c) 2026 Aaron Danielson) is read from a
local clone and is not vendored. One line is added in memory to record the offense its state
machine holds at each action, and its network fetch stage is never imported or called.

    python scripts/compare_deep_rapm.py CLONE V3_ARCHIVE ROTATIONS BUILD TEAM_LOGS OUT.json

Inputs are archived V3 actions, Bill Mill game_rotations (the NBA GameRotation stints
deep_rapm prefers) and an already exposed development build. It reads no model rows or EPM.
"""

import json
import sys
import types
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

from bil.data.pilot_inputs import archive_rows, nba_game_id

RECORD_AFTER = (
    '        home, away = new_home, new_away\n\n        if atype == "Made Shot" and is_fg:\n'
)
RECORD = '        info.setdefault("owner", {})[(str(a.get("actionNumber")), atype)] = poss_team\n'
FETCH = "from nba_api.stats.endpoints import boxscoretraditionalv3, gamerotation, playbyplayv3"


def load_parser(clone: Path) -> types.ModuleType:
    source = (clone / "deep_rapm/data/game_nba_api.py").read_text(encoding="utf-8")
    if source.count(RECORD_AFTER) != 1 or source.count(FETCH) != 1:
        raise SystemExit("deep_rapm source differs from the inspected revision 0d9ac55")
    source = source.replace(FETCH, "boxscoretraditionalv3 = gamerotation = playbyplayv3 = None")
    head, tail = RECORD_AFTER.split("\n", 1)
    source = source.replace(RECORD_AFTER, head + "\n" + RECORD + tail)
    module = types.ModuleType("deep_rapm_v3")
    exec(compile(source, "deep_rapm/data/game_nba_api.py", "exec"), module.__dict__)
    return module


dr = load_parser(Path(sys.argv[1]))
v3, rot, build, teamlogs, out = map(Path, sys.argv[2:7])
con = duckdb.connect()
for t in ("game", "possession", "event"):
    con.read_parquet(str(build / f"{t}.parquet")).create_view(t)
meta = {
    g: dict(home_team_id=int(h), away_team_id=int(a), game_date=str(d))
    for g, h, a, d in con.execute(
        "select game_id, home_team_id, away_team_id, game_date from game "
        "qualify row_number() over (partition by game_id order by revision desc)=1"
    ).fetchall()
}
accepted = {g for (g,) in con.execute("select distinct game_id from possession").fetchall()}
# BIL owner of each decisive V3 action (by source_event_id) in accepted possessions
ours = {}
for g, num, off, st in con.execute("""
    select e.game_id, e.source_event_id, p.offense_team_id, p.status from event e join possession p
      on p.game_id=e.game_id and p.stream_revision=e.stream_revision and p.start_seq<=e.seq and p.end_seq>e.seq
    where e.kind in ('shot','turnover')""").fetchall():
    ours[(g, str(num))] = (int(off) if off else None, st)
bil_poss = dict(con.execute("select game_id, count(*) from possession group by 1").fetchall())
bil_acc = dict(
    con.execute(
        "select game_id, count(*) filter (status='accepted') from possession group by 1"
    ).fetchall()
)
nba_poss = dict(
    con.execute(
        f"select lpad(cast(game_id as varchar),10,'0'), sum(poss) from '{teamlogs}' group by 1"
    ).fetchall()
)
finals = {
    g: (int(h), int(a))
    for g, h, a in con.execute(
        "select game_id, home_final, away_final from game qualify row_number() over (partition by game_id order by revision desc)=1"
    ).fetchall()
}
stints = defaultdict(lambda: defaultdict(list))
for g, team, pid, i, o in con.execute(
    f"select game_id, team_id, player_id, in_time, out_time from '{rot}'"
).fetchall():
    stints[g][int(team)].append((i * 10.0, o * 10.0, int(pid)))
actions = defaultdict(list)
for row in archive_rows(v3):
    g = nba_game_id(row["gameId"])
    if g not in meta:
        continue
    a = dict(row)
    a["period"] = int(float(a["period"] or 1))
    a["teamId"] = int(float(a["teamId"] or 0))
    a["personId"] = int(float(a["personId"] or 0))
    a["isFieldGoal"] = int(float(a["isFieldGoal"] or 0))
    a["actionNumber"] = str(int(float(a["actionNumber"])))
    for k in ("actionType", "subType", "description"):
        a[k] = (a[k] or "").strip()
    actions[g].append(a)
tot = Counter()
per_game = {}
dis = []
for g in sorted(actions):
    acts = sorted(actions[g], key=lambda a: int(a["actionNumber"]))
    st = stints.get(g)
    poss, info = dr.parse_possessions(
        g, meta[g], acts, {k: v for k, v in st.items()} if st else None
    )
    owner = info.get("owner", {})
    c = Counter()
    for a in acts:
        if not (
            (a["actionType"] in ("Made Shot", "Missed Shot") and a["isFieldGoal"])
            or a["actionType"] == "Turnover"
        ):
            continue
        mine = ours.get((g, a["actionNumber"]))
        if mine is None or mine[1] != "accepted" or mine[0] is None:
            c["not_compared"] += 1
            continue
        c["compared"] += 1
        th = owner.get((a["actionNumber"], a["actionType"]))
        c["agree" if th == mine[0] else "disagree"] += 1
        if th != mine[0]:
            dis.append(
                [
                    g,
                    a["actionNumber"],
                    a["period"],
                    a["clock"],
                    a["actionType"],
                    a["teamId"],
                    mine[0],
                    th,
                ]
            )
    pts = Counter()
    for p in poss:
        pts[p["offense_team_id"]] += p["points"]
    h, aw = finals[g]
    m = meta[g]
    c["their_poss_kept"] = len(poss)
    c["their_skipped_lineup"] = info["skipped_lineup"]
    c["their_self_corrections"] = info["self_corrections"]
    c["their_points_gap"] = abs(pts[m["home_team_id"]] - h) + abs(pts[m["away_team_id"]] - aw)
    c["bil_poss"] = bil_poss.get(g, 0)
    c["bil_accepted"] = bil_acc.get(g, 0)
    c["nba_team_poss"] = int(nba_poss.get(g, 0) or 0)
    c["rotation"] = int(st is not None)
    c["bil_accepted_game"] = int(g in accepted)
    per_game[g] = dict(c)
    tot.update(c)
summary = dict(tot) | {
    "games": len(per_game),
    "ownership_agreement": tot["agree"] / tot["compared"],
    "quarantined_games": sum(1 for v in per_game.values() if not v["bil_accepted_game"]),
    "quarantined_points_exact": sum(
        1 for v in per_game.values() if not v["bil_accepted_game"] and v["their_points_gap"] == 0
    ),
    "games_with_disagreement": sum(1 for v in per_game.values() if v.get("disagree")),
    "games_points_exact": sum(1 for v in per_game.values() if v["their_points_gap"] == 0),
}
# The engine report's possession and points comparisons use BIL-accepted games only.
accepted = [v for v in per_game.values() if v["bil_accepted_game"]]
summary["accepted_only"] = {
    "games": len(accepted),
    "games_points_exact": sum(1 for v in accepted if v["their_points_gap"] == 0),
    **{
        key: sum(v.get(key, 0) for v in accepted)
        for key in (
            "their_poss_kept",
            "their_skipped_lineup",
            "their_self_corrections",
            "bil_poss",
            "nba_team_poss",
        )
    },
}
out.write_text(
    json.dumps({"summary": summary, "per_game": per_game, "disagreements": dis}, indent=1)
)
print(json.dumps(summary, indent=1))
