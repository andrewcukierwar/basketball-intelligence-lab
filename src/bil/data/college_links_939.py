"""More NBA players linked to their college lines and Combine measurements (#939).

    python -m bil.data.college_links_939 --mirror CLONE --pre-nba RAW --known LINES
        --combine FOLDER --out OUT

#674 links college lines through ESPN's ids, which misses most players who came to the NBA before
2018-19. Here a player is linked when his full name and the college in the league's player index
both equal those of a college line. The college's name in the box scores is learned from #674's
links. The first link also brings the player's lines at other colleges, by ESPN's college id.

A Combine row whose id never belonged to an NBA player is linked to the one player with the same
full name who came to the league that season or within eight years of it and whose listed height
fits. A player with nearly the same name is only reported. All values describe the time before a player's debut, and all links are made afterwards.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data.pilot_sources import sha256_file, write_json
from bil.data.pre_nba_priors import _one_to_one, ncaa_season_lines

VERSION = "college-links-939-v1"
COMMIT = "0e62f44f8853708ef914b52f08549787722e6138"  # of sportsdataverse/hoopR-nba-stats-raw
FIRST_DEBUT = 2011  # season end; the college box scores start in 2009-10
LONGEST = 10  # seasons from a college line to the debut
SPAN = 6  # seasons between a player's first and last college line
COMBINE_WAIT = 8  # seasons from the Combine to the debut
#: Inches of listed height over height without shoes. Teams listed players in shoes before 2019-20
TALLER = (-0.5, 3.0)
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
Row = dict[str, Any]


def key(name: str | None) -> str:
    """A name without accents, marks and suffixes."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().replace("-", " ")
    return " ".join(w for w in re.sub(r"[^a-z ]", "", text).split() if w not in SUFFIXES)


def table(clone: Path, name: str, made: dict[str, str]) -> list[Row]:
    """One of the league's answers in the mirror, at the pinned commit."""
    command = ["git", "-C", str(clone), "show", f"{COMMIT}:nba_stats/json/{name}.json"]
    body = subprocess.run(command, check=True, capture_output=True).stdout  # noqa: S603
    made[name] = hashlib.sha256(body).hexdigest()
    result = json.loads(body)["resultSets"][0]
    return [dict(zip(result["headers"], row, strict=True)) for row in result["rowSet"]]


def debut(player: Row) -> int:
    return int(player["FROM_YEAR"] or 0) + 1


def full_name(player: Row) -> str:
    return f"{player['PLAYER_FIRST_NAME']} {player['PLAYER_LAST_NAME']}"


def colleges(players: Mapping[int, Row], known: Iterable[Row], skip: int = 0) -> dict[str, str]:
    """The box scores' name of each college, from the last college of the players linked already."""
    last: dict[int, Row] = {}
    for r in known:
        p = r["player_id"]
        if p != skip and p in players and players[p]["COLLEGE"]:
            if p not in last or r["last_game_date"] > last[p]["last_game_date"]:
                last[p] = r
    votes: dict[str, Counter[str]] = defaultdict(Counter)
    for p, r in last.items():
        votes[players[p]["COLLEGE"]][r["ncaa_team"]] += 1
    out = {}
    for college, vote in votes.items():
        (first, n), *others = vote.most_common(2)
        if not others or n >= 2 * others[0][1]:
            out[college] = first
    return out


class Lines:
    """Every college season line, by name and team and by ESPN's college id."""

    def __init__(self, lines: Sequence[Row], espn: Mapping[tuple[int, str], str]) -> None:
        self.names: dict[tuple[str, str], list[Row]] = defaultdict(list)
        self.ids: dict[str, list[Row]] = defaultdict(list)
        self.teams = {r["ncaa_team"] for r in lines}
        for r in lines:
            r["espn_athlete_id"] = espn.get((r["ncaa_season_end"], r["ncaa_player_id"]))
            self.names[key(r["ncaa_name"]), r["ncaa_team"]].append(r)
            if r["espn_athlete_id"]:
                self.ids[r["espn_athlete_id"]].append(r)

    def find(self, player: Row, named: Mapping[str, str]) -> list[Row] | None:
        """The player's lines, or None if two students could be meant."""
        college = player["COLLEGE"]
        team = named.get(college) or (college if college in self.teams else None)
        first = debut(player)
        found = [
            r
            for r in self.names.get((key(full_name(player)), team or ""), [])
            if first - LONGEST <= r["ncaa_season_end"] < first
        ]
        for i in {r["espn_athlete_id"] for r in found if r["espn_athlete_id"]}:
            found += [r for r in self.ids[i] if r["ncaa_season_end"] < first and r not in found]
        seasons = [r["ncaa_season_end"] for r in found]
        students = {(r["ncaa_season_end"], r["ncaa_player_id"]) for r in found}
        espn = {r["espn_athlete_id"] for r in found if r["espn_athlete_id"]}
        if found and (len(students) > len(set(seasons)) or max(seasons) - min(seasons) >= SPAN or len(espn) > 1):  # noqa: E501  # fmt: skip
            return None
        return sorted(found, key=lambda r: (r["ncaa_season_end"], r["ncaa_team_id"]))


def link(players: Mapping[int, Row], lines: Lines, known: Sequence[Row]) -> tuple[list[Row], Row]:
    """Lines of players that #674 does not have, and how the rule does on those it has."""
    have: dict[int, set[tuple[int, str]]] = defaultdict(set)
    for r in known:
        have[r["player_id"]].add((r["ncaa_season_end"], r["ncaa_player_id"]))
    named = colleges(players, known)
    out: list[Row] = []
    count: Counter[str] = Counter()
    for p, player in sorted(players.items()):
        if debut(player) < FIRST_DEBUT or not player["COLLEGE"]:
            continue
        # A known player's own link does not teach the rule his college's name
        found = lines.find(player, colleges(players, known, p) if p in have else named)
        if p in have:
            count["known_players"] += 1
            count["known_players_found"] += bool(found)
            for r in found or []:
                right = (r["ncaa_season_end"], r["ncaa_player_id"]) in have[p]
                other = any(y == r["ncaa_season_end"] for y, _ in have[p])
                count["same" if right else "different" if other else "not_in_674"] += 1
        elif found is None:
            count["unclear_players"] += 1
        elif found:
            count["new_players"] += 1
            out += [{"player_id": p, **r} for r in found]
    owner = {(r["ncaa_season_end"], r["ncaa_player_id"]): r["player_id"] for r in known}
    twice = Counter((r["ncaa_season_end"], r["ncaa_player_id"], r["ncaa_team_id"]) for r in out)
    taken = {r["player_id"] for r in out if twice[r["ncaa_season_end"], r["ncaa_player_id"], r["ncaa_team_id"]] > 1  # noqa: E501
             or (r["ncaa_season_end"], r["ncaa_player_id"]) in owner}  # fmt: skip
    count["players_with_anothers_line"] = len(taken)
    return [r for r in out if r["player_id"] not in taken], dict(count)


def inches(text: str | None) -> float | None:
    found = re.fullmatch(r"(\d)-(\d+)", (text or "").strip())
    return 12.0 * int(found[1]) + int(found[2]) if found else None


def near(name: str, year: int, barefoot: float | None, players: Mapping[int, Row]) -> list[str]:
    """Players of those years who may be the same person under another spelling."""
    first, _, last = key(name).partition(" ")
    out = []
    for p, player in players.items():
        if not 0 <= debut(player) - 1 - year <= COMBINE_WAIT:
            continue
        theirs, _, other = key(full_name(player)).partition(" ")
        surname = SequenceMatcher(None, last, other).ratio()
        nickname = last == other and first[:1] == theirs[:1]
        tall = inches(player["HEIGHT"])
        fits = not tall or not barefoot or TALLER[0] <= tall - barefoot <= TALLER[1]
        if fits and (nickname or (first == theirs and surname >= 0.8)):
            out.append(f"{full_name(player)} ({p})")
    return out


def combine(quarantine: Sequence[Row], names: Mapping[tuple[int, int], str], players: Mapping[int, Row]) -> list[Row]:  # noqa: E501  # fmt: skip
    """Each quarantined Combine row with the player it belongs to, or why it stays."""
    by_name: dict[str, list[int]] = defaultdict(list)
    for p, player in players.items():
        by_name[key(full_name(player))].append(p)
    out = []
    for r in quarantine:
        name, barefoot = names[r["player_id"], r["draft_year"]], r["height_wo_shoes"]
        same = by_name[key(name)]
        timely = [p for p in same if 0 <= debut(players[p]) - 1 - r["draft_year"] <= COMBINE_WAIT]
        fits = []
        for p in timely:
            if p == r["player_id"]:
                fits.append(p)  # his own id, which #674's list of players lacked
                continue
            tall = inches(players[p]["HEIGHT"])
            if tall and barefoot and TALLER[0] <= tall - barefoot <= TALLER[1]:
                fits.append(p)
        alias = [] if timely else near(name, r["draft_year"], barefoot, players)
        why = "linked" if len(fits) == 1 else "several players" if fits else "height" if timely else "near name" if alias else "years" if same else "no such name"  # noqa: E501  # fmt: skip
        out.append({**r, "source_player_id": r["player_id"], "name": name, "status": why, "near": ", ".join(alias),
                    "player_id": fits[0] if why == "linked" else None})  # fmt: skip
    return out


def rows(path: Path) -> list[Row]:
    found: list[Row] = pq.read_table(path).to_pylist()
    return found


def espn_ids(raw: Path) -> dict[tuple[int, str], str]:
    out = {}
    for path in sorted(raw.glob("mbb_player_crosswalk_*.parquet")):
        year = int(path.stem[-4:])
        with duckdb.connect() as db:
            pairs = db.execute(
                "SELECT DISTINCT ncaa_player_id::VARCHAR, espn_athlete_id::VARCHAR FROM read_parquet(?) "  # noqa: E501
                "WHERE ncaa_player_id IS NOT NULL AND espn_athlete_id IS NOT NULL",
                [str(path)],
            ).fetchall()
        out.update({(year, a): b for a, b in _one_to_one(pairs)[0].items()})
    return out


def build(mirror: Path, raw: Path, known: Path, measured: Path, out: Path) -> Row:
    pinned: dict[str, str] = {}
    players = {int(p["PERSON_ID"]): p for p in table(mirror, "playerindex/2027", pinned)}
    lines: list[Row] = []
    for path in sorted(raw.glob("ncaa_mbb_player_box_*.parquet")):
        season = ncaa_season_lines(path, int(path.stem[-4:]))
        lines += [r for r in season if (r["mins"] or 0) > 0]  # some games list opponents by mistake
    old = rows(known)
    new, checked = link(players, Lines(lines, espn_ids(raw)), old)
    quarantine = rows(measured / "combine_quarantine.parquet")
    names = {
        (int(r["PLAYER_ID"]), y - 1): r["PLAYER_NAME"]
        for y in range(2001, 2028)
        for r in table(mirror, f"draftcombinestats/{y}", pinned)
    }
    found = combine(quarantine, names, players)
    before, added = {r["player_id"] for r in old}, {r["player_id"] for r in new}
    share: dict[int, Counter[str]] = defaultdict(Counter)
    for p, player in players.items():
        if (y := debut(player)) >= FIRST_DEBUT:
            share[y].update(players=1, before=p in before, now=p in before | added)
    out.mkdir(parents=True)
    schema = pq.read_schema(known)
    pq.write_table(pa.Table.from_pylist(new, schema=schema), out / "ncaa_player_season.parquet")
    pq.write_table(pa.Table.from_pylist(found), out / "combine.parquet")
    inputs = [*sorted(raw.glob("*.parquet")), known, measured / "combine_quarantine.parquet"]
    made: Row = {
        "version": VERSION, "mirror_commit": COMMIT, "mirror": pinned,
        "inputs": {p.name: sha256_file(p) for p in inputs},
        "files": {p.name: sha256_file(p) for p in sorted(out.glob("*.parquet"))},
        "college": checked, "lines": len(new),
        "debuts": {str(y): dict(c) for y, c in sorted(share.items())},
        "combine": dict(Counter(r["status"] for r in found)),
    }  # fmt: skip
    write_json(out / "manifest.json", made)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for flag in ("mirror", "pre-nba", "known", "combine", "out"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    a = parser.parse_args()
    made = build(a.mirror, a.pre_nba, a.known, a.combine, a.out)
    print(json.dumps({k: made[k] for k in ("college", "lines", "debuts", "combine")}, indent=1))


if __name__ == "__main__":
    main()
