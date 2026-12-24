"""Advice for a Sleeper Lock-In league from JALEN's projections (#927).

``gather`` reads the league from Sleeper. ``advise`` is arithmetic on what it found and the site's own
pages, so tests need no network. Everything here only reads: nothing is ever changed in Sleeper.

Sleeper's public addresses say who is on which roster and what everyone scored. Which scores are locked
is only shown to a member, so that needs ``SLEEPER_AUTHORIZATION``, from the environment or the
repository's ``.env``. It is sent to sleeper.com and nowhere else, and never appears in an answer.
"""

import http.client
import json
import os
import re
import threading
import time
import unicodedata
import urllib.request
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

from bil.site import lockin

Row = dict[str, Any]
PUBLIC = "https://api.sleeper.app"
MEMBERS = "https://sleeper.com/graphql"
AGENT = {"User-Agent": "fantasy-page/1.0"}
MINUTE, HOUR = 60, 3600
#: how Sleeper's scoring names follow from the site's rates
SCORED = {
    "pts": {"pts": 1}, "reb": {"reb": 1}, "oreb": {"oreb": 1}, "dreb": {"reb": 1, "oreb": -1},
    "ast": {"ast": 1}, "stl": {"stl": 1}, "blk": {"blk": 1}, "to": {"tov": 1}, "tpm": {"fg3m": 1},
    "fgm": {"fgm": 1}, "fga": {"fga": 1}, "fgmi": {"fga": 1, "fgm": -1},
    "ftm": {"ftm": 1}, "fta": {"fta": 1}, "ftmi": {"fta": 1, "ftm": -1},
}  # fmt: skip
#: Sleeper's tags for a player who will miss the next game
SITTING = {"Out", "IR", "Sus", "NA", "DNR", "COV", "PUP"}
DOUBT = 0.5  # our guess of the chance to play with a day-to-day tag; no data here tests it
DROPS = 5  # of the user's players, the cheapest to give up
FITS = 8  # of the free agents at each position, kept besides the best 20 overall
OFF = {"postponed", "canceled", "cancelled"}  # games that will not be played on their day
BENCHES = {"BN", "IR", "RES", "TAXI"}


class SleeperError(Exception):
    """Sleeper did not answer, or the league cannot be used. The text is for the reader."""


# --- what Sleeper says -----------------------------------------------------------------------------

_kept: dict[str, tuple[float, Any]] = {}
_lock = threading.Lock()


def _ask(
    url: str, seconds: float, body: bytes | None = None, headers: Mapping[str, str] = {}
) -> Any:
    """An answer of Sleeper's, kept for ``seconds``."""
    key = url + (body or b"").decode()
    with _lock:
        if key in _kept and _kept[key][0] > time.monotonic():
            return _kept[key][1]
    request = urllib.request.Request(url, body, AGENT)
    for name, value in headers.items():
        request.add_unredirected_header(name, value)  # the key never follows a redirect
    try:
        with urllib.request.urlopen(request, timeout=15) as answer:
            found = json.load(answer)
    except HTTPError as error:
        raise SleeperError(f"Sleeper answered with error {error.code}") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise SleeperError("Sleeper did not answer. Try again in a minute.") from None
    with _lock:
        _kept[key] = (time.monotonic() + seconds, found)
    return found


def token() -> str | None:
    """The member's token. The name in ``.env`` may have spaces around it."""
    if value := os.environ.get("SLEEPER_AUTHORIZATION"):
        return value.strip()
    try:
        lines = (Path(__file__).parents[1] / ".env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        name, _, value = line.partition("=")
        if name.strip() == "SLEEPER_AUTHORIZATION" and value.strip():
            return value.strip().strip("'\"")
    return None


def _locks(league: str, week: int) -> list[Row] | None:
    """Every roster's starters and locked games, or nothing if Sleeper does not tell."""
    held = token()
    if not held:
        return None
    query = (
        f'query locks {{ matchup_legs(league_id: "{int(league)}", round: {int(week)}) '
        "{ roster_id starters starters_games } }"
    )
    try:
        found = _ask(
            MEMBERS, MINUTE / 2, json.dumps({"query": query}).encode(),
            {"Authorization": held, "Content-Type": "application/json"},
        )  # fmt: skip
        legs = found["data"]["matchup_legs"]
        assert isinstance(legs, list)
        return legs
    except (SleeperError, KeyError, TypeError, AssertionError):
        return None


def gather(league: str) -> Row:
    """All that ``advise`` needs from Sleeper."""
    if not re.fullmatch(r"\d{1,25}", league):
        raise SleeperError(
            "A league id has only digits. It is in the league's address on sleeper.com."
        )
    base = f"{PUBLIC}/v1/league/{league}"
    about = _ask(base, 5 * MINUTE)
    if not isinstance(about, dict) or about.get("sport") != "nba":
        raise SleeperError("Sleeper has no NBA league with this id")
    state = _ask(f"{PUBLIC}/v1/state/nba", 5 * MINUTE)
    season, week = str(about["season"]), int(state["week"])
    if state.get("season_type") != "regular" or str(state.get("season")) != season:
        raise SleeperError("This league is not in its regular season")
    return {
        "league": about, "week": week,
        "users": _ask(f"{base}/users", 5 * MINUTE),
        "rosters": _ask(f"{base}/rosters", MINUTE),
        "matchups": _ask(f"{base}/matchups/{week}", MINUTE / 2),
        "locks": _locks(league, week),
        "players": _ask(f"{PUBLIC}/v1/players/nba", HOUR),
        "stats": _ask(f"{PUBLIC}/stats/nba/{season}/{week}?season_type=regular", MINUTE),
        "schedule": _ask(f"https://api.sleeper.com/schedule/nba/regular/{season}", MINUTE),
        "trending": _ask(f"{PUBLIC}/v1/players/nba/trending/add?limit=100", HOUR),
    }  # fmt: skip


# --- the arithmetic --------------------------------------------------------------------------------


def plain(name: str) -> str:
    """A name without accents, dots, or Jr."""
    text = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D")).lower()
    words = re.sub(r"[^a-z ]", "", text.replace("-", " ")).split()
    if len(words) > 2 and words[-1] in {"jr", "sr", "ii", "iii", "iv", "v"}:
        words.pop()
    return " ".join(words)


def matched(players: Mapping[str, Row], ours: Iterable[Row]) -> dict[str, Row]:
    """Our projection of each Sleeper player. Two players of one name need the same team."""
    by: dict[str, list[Row]] = {}
    for p in ours:
        by.setdefault(plain(p["name"]), []).append(p)
    found: dict[str, Row] = {}
    named = Counter(plain(q.get("full_name") or "") for q in players.values() if q.get("team"))
    for sid, q in players.items():
        name = plain(q.get("full_name") or "")
        same = by.get(name, [])
        if len(same) > 1 or named[name] > 1 or not q.get("team"):
            same = [p for p in same if p["team"] == q.get("team")]
        if len(same) == 1:
            found[sid] = same[0]
    return found


def points(line: Mapping[str, float], scoring: Mapping[str, float]) -> float:
    """Fantasy points of our stats, per game or per 36 minutes."""
    total = sum(
        w * sum(c * float(line[k]) for k, c in SCORED[s].items())
        for s, w in scoring.items()
        if s in SCORED
    )
    return float(total)


class League:
    """One league at one moment. ``now`` decides which games have started."""

    def __init__(self, raw: Row, pages: Mapping[str, Row], now: datetime) -> None:
        self.raw, self.now = raw, now
        self.week = raw["week"]
        self.today = pages["edition"]["day"]
        self.through = pages["edition"]["data_through"]
        self.fitted = lockin.settings()
        self.scoring = {k: float(v) for k, v in raw["league"]["scoring_settings"].items() if v}
        self.slots = [s for s in raw["league"]["roster_positions"] if s not in BENCHES]
        self.players: Mapping[str, Row] = raw["players"]
        self.ours = matched(self.players, pages["fantasy"]["players"])
        tips = {(g["day"], g["home"]): g["tip"] for g in pages["schedule"]["games"]}
        self.slate: dict[str, dict[int, list[Row]]] = {}
        for g in sorted(raw["schedule"], key=lambda g: (g["date"], str(g["game_id"]))):
            if g["status"] in OFF:
                continue
            home, away = g["home"]["team"], g["away"]["team"]
            tip = tips.get((g["date"], home))
            begun = g["status"] != "pre_game" or (
                tip is not None and datetime.fromisoformat(tip) <= now
            )
            for team, other, at in ((home, away, "vs"), (away, home, "at")):
                self.slate.setdefault(team, {}).setdefault(int(g["week"]), []).append({
                    "id": str(g["game_id"]), "day": g["date"], "tip": tip, "opponent": f"{at} {other}",
                    "begun": begun, "over": g["status"] == "complete",
                })  # fmt: skip
        self.boxes: dict[tuple[str, str], float] = {}
        self.sides: dict[str, dict[str, str]] = {}  # each player's games, also missed ones, by team
        for s in raw["stats"]:
            line = s.get("stats") or {}
            self.sides.setdefault(str(s["player_id"]), {})[str(s["game_id"])] = s.get("team") or ""
            if line.get("min"):
                self.boxes[str(s["player_id"]), str(s["game_id"])] = round(
                    sum(w * float(line.get(k) or 0) for k, w in self.scoring.items()), 2
                )
        self.sheets: dict[str, Row] = {}

    def mean(self, p: Row, day: str) -> float:
        """Points in one game if the player plays. Today's game has its own forecast."""
        per36 = points(p["rates"], self.scoring)
        t = p["today"]
        if day != self.today or not t or t["active"] < 0.05:
            return float(per36 * p["minutes"] / 36)
        shots = {k: p["rates"][k] * t["minutes"] / 36 for k in ("fgm", "fga", "ftm", "fta", "oreb")}
        return points(shots | {k: t[k] / t["active"] for k in t if k in p["rates"]}, self.scoring)

    def sheet(self, sid: str) -> Row:
        """All about a player that does not depend on the roster."""
        if sid in self.sheets:
            return self.sheets[sid]
        q, p = self.players.get(sid, {}), self.ours.get(sid)
        team, tag = q.get("team"), q.get("injury_status")
        slate = self.slate.get(team or "", {})
        games = self._games(sid, team or "", slate.get(self.week, []))
        done, left = [g for g in games if g["over"]], [g for g in games if not g["begun"]]
        live = any(g["begun"] and not g["over"] for g in games)
        streak = self._streak(sid, p["missed"] if p else 0, games)
        # the last game's score can be locked until the next one tips
        last = done[-1] if done and not live else None
        news = 0.0 if tag in SITTING else DOUBT if tag else None
        if news is None and left and p and p["today"] and left[0]["day"] == self.today:
            news = p["today"]["active"]
        begun = [g for g in games if g["begun"]]
        before = date.fromisoformat(begun[-1]["day"]) if begun else None

        def ahead(some: list[Row], since: date | None, missed: int, first: float | None) -> float:
            if not p or not some:
                return 0.0
            days = [date.fromisoformat(g["day"]) for g in some]
            means = [self.mean(p, g["day"]) for g in some]
            return lockin.waiting(means, days, since, missed, self.fitted, first)

        after = slate.get(self.week + 1, [])
        out = streak + len(left) if news == 0 else streak
        # a rest-of-season week: a healthy player's week, times how often the player should be there
        there = min(1.0, p["share"] / self.fitted["plays"]["played"]) if p else 0.0
        coming = [slate[w] for w in slate if w > self.week]
        self.sheets[sid] = {
            "sid": sid, "id": p["id"] if p else None,
            "name": q.get("full_name") or f"Player {sid}", "team": team,
            "positions": q.get("fantasy_positions") or [], "tag": tag,
            "mean": p and round(points(p["rates"], self.scoring) * p["minutes"] / 36, 1),
            "live": live, "games": games,
            "scoring": next((self.boxes[sid, g["id"]] for g in games
                             if g["begun"] and not g["over"] and (sid, g["id"]) in self.boxes), None),
            "left": [{k: g[k] for k in ("day", "tip", "opponent")} for g in left],
            "last": last and {
                "day": last["day"], "opponent": last["opponent"],
                "points": self.boxes.get((sid, last["id"])),
            },
            "waiting": ahead(left, before, streak, news),
            # someone listed out now may still be out next week, by the usual chances of coming back
            "next": ahead(after, None, out, None if left or news is None else news),
            "next_games": len(after),
            "season": there * sum(ahead(w, None, 0, None) for w in coming) / max(len(coming), 1),
        }  # fmt: skip
        return self.sheets[sid]

    def _games(self, sid: str, team: str, own: list[Row]) -> list[Row]:
        """The player's week. After a trade, the old team's games until then and the new one's since."""
        seen = self.sides.get(sid, {})
        old = [
            g for other in {*seen.values()} - {team}
            for g in self.slate.get(other, {}).get(self.week, []) if seen.get(g["id"]) == other
        ]  # fmt: skip
        if not old:
            return own
        ids = {g["id"] for g in old}  # the two teams may meet
        new = [g for g in own if g["id"] not in ids and (not g["over"] or g["id"] in seen)]
        return sorted(old + new, key=lambda g: g["day"])

    def _streak(self, sid: str, missed: int, games: list[Row]) -> int:
        """Team games missed in a row until now: this week's boxes, and the edition before them."""
        count = 0
        for g in reversed([g for g in games if g["begun"]]):
            if (sid, g["id"]) in self.boxes:
                return count
            if not g["over"]:
                continue  # may still come in
            if g["day"] <= self.through:
                break
            count += 1
        return count + missed

    # --- one roster's week ---

    def squad(self, roster: Row) -> list[Row]:
        """Every player with the score so far, the value of waiting and what to do."""
        number = roster["roster_id"]
        leg = next((x for x in self.raw["locks"] or [] if str(x["roster_id"]) == str(number)), None)
        matchup: Row = next((m for m in self.raw["matchups"] if m["roster_id"] == number), {})
        starters = [str(s or 0) for s in (
            (leg and leg["starters"]) or matchup.get("starters") or roster.get("starters") or []
        )]  # fmt: skip
        locks = (leg and leg["starters_games"]) or {}
        locks = {
            str(k): str(v)
            for k, v in (json.loads(locks) if isinstance(locks, str) else locks).items()
        }
        away = {*(roster.get("reserve") or []), *(roster.get("taxi") or [])}
        out = []
        for sid in roster.get("players") or []:
            s = self.sheet(sid)
            slot = starters.index(sid) if sid in starters else None
            row = {k: s[k] for k in s if k not in ("games", "next", "season")} | {
                "slot": slot, "reserve": sid in away, "locked": None,
                "known": leg is not None, "deadline": s["left"][0] if s["left"] else None,
            }  # fmt: skip
            if sid in locks:
                game = next((g for g in s["games"] if g["id"] == locks[sid]), None)
                row["locked"] = {
                    "day": game and game["day"], "opponent": game and game["opponent"],
                    "points": self.boxes.get((sid, locks[sid]), 0.0),
                }  # fmt: skip
            row |= self._advice(row)
            out.append(row)
        order = {None: len(self.slots)}
        return sorted(
            out, key=lambda r: (r["reserve"], order.get(r["slot"], r["slot"]), -r["worth"])
        )

    @staticmethod
    def _advice(r: Row) -> Row:
        """What to do, and the points to expect from the player this week."""
        scored = r["last"] and r["last"]["points"]
        wait = r["waiting"]
        if r["locked"]:
            return {"advice": "locked", "worth": r["locked"]["points"], "edge": None}
        if r["slot"] is None:
            return {"advice": "bench", "worth": wait, "edge": None}
        if r["live"] and r["tag"] in SITTING and r["scoring"] is None:
            return {"advice": "ahead", "worth": wait, "edge": None}
        if r["live"]:
            # no final score to judge yet; the usual one stands in, unless the player is hurt
            usual = 0.0 if r["tag"] in SITTING else r["mean"] or 0.0
            return {
                "advice": "playing",
                "worth": max(wait, usual, r["scoring"] or 0.0),
                "edge": None,
            }
        if not r["left"]:
            return {"advice": "over", "worth": scored or 0.0, "edge": None}
        if scored is None:
            return {"advice": "ahead", "worth": wait, "edge": None}
        if r["mean"] is None:
            return {"advice": "unknown", "worth": scored, "edge": None}
        lock = scored >= wait
        return {
            "advice": "lock" if lock else "wait", "worth": max(scored, wait),
            "edge": round(scored - wait, 1),
        }  # fmt: skip

    def moves(self, squad: list[Row]) -> list[Row]:
        """Better starters from the bench, for slots whose score is not locked."""
        fixed = {r["slot"] for r in squad if r["slot"] is not None and (r["locked"] or r["live"])}
        open_ = [i for i in range(len(self.slots)) if i not in fixed]
        free = [r for r in squad if not r["reserve"] and not r["locked"] and not (
            r["live"] or (r["slot"] is None and not r["left"]))]  # fmt: skip
        now = {r["slot"]: r for r in free if r["slot"] is not None}
        # a starter stays unless the change is worth more than half a point
        total, chosen = lockin.lineup(
            [(r["sid"], r["positions"], r["worth"] + 0.5 * (r["slot"] is not None)) for r in free],
            [self.slots[i] for i in open_],
        )
        who = {r["sid"]: r for r in free}
        starting = {sid: open_[i] for i, sid in chosen.items()}
        come = [who[s] for s in starting if who[s]["slot"] is None]
        go = [r for r in now.values() if r["sid"] not in starting]
        gain = sum(r["worth"] for r in come) - sum(r["worth"] for r in go)
        if not come or gain < 0.5:
            return []
        return [
            {"in": [{"name": r["name"], "tag": r["tag"], "worth": round(r["worth"], 1),
                     "slot": self.slots[starting[r["sid"]]]} for r in come],
             "out": [{"name": r["name"], "tag": r["tag"], "worth": round(r["worth"], 1)} for r in go],
             "gain": round(gain, 1)}
        ]  # fmt: skip

    # --- pickups ---

    def pickups(self, squad: list[Row], taken: set[str]) -> Row:
        """What each free agent adds to the best lineup, for each player who could be dropped."""
        fixed = {r["slot"] for r in squad if r["slot"] is not None and (r["locked"] or r["live"])}
        spans: dict[str, tuple[list[str], list[lockin.Player]]] = {
            "week": (
                [s for i, s in enumerate(self.slots) if i not in fixed],
                [(r["sid"], r["positions"], r["worth"]) for r in squad
                 if not r["reserve"] and not r["locked"] and not r["live"]],
            )
        }  # fmt: skip
        for span in ("next", "season"):
            spans[span] = (self.slots, [
                (r["sid"], r["positions"], self.sheet(r["sid"])[span]) for r in squad
                if span == "season" or not r["reserve"]
            ])  # fmt: skip
        free = [
            self.sheet(sid) for sid, q in self.players.items()
            if sid in self.ours and sid not in taken and q.get("team")
        ]  # fmt: skip
        base = {k: lockin.lineup(players, slots)[0] for k, (slots, players) in spans.items()}
        slots, everyone = spans["season"]
        cost = [
            {"sid": r["sid"], "name": r["name"], "tag": r["tag"],
             "season": round(self.sheet(r["sid"])["season"], 1),
             "loss": round(base["season"] - lockin.lineup(
                 [p for p in everyone if p[0] != r["sid"]], slots)[0], 1)}
            for r in squad if not r["reserve"] and not r["locked"] and not r["live"]
        ]  # fmt: skip
        cost.sort(key=lambda c: (c["loss"], c["season"]))
        room = sum(s not in {"IR", "RES", "TAXI"} for s in self.raw["league"]["roster_positions"])
        full = sum(not r["reserve"] for r in squad) >= room
        choices: list[Row | None] = [*cost[:DROPS]] if full else [None, *cost[:DROPS]]
        tables: dict[str, dict[str, Row]] = {}
        for drop in choices:
            gone = drop["sid"] if drop else ""
            gains = {
                k: lockin.with_one_more(
                    [p for p in players if p[0] != gone], slots,
                    [(f["sid"], f["positions"], f["waiting" if k == "week" else k]) for f in free],
                )
                for k, (slots, players) in spans.items()
            }  # fmt: skip
            tables[gone] = {
                f["sid"]: {k: round(gains[k][f["sid"]] - base[k], 1) for k in spans} for f in free
            }
        wanted = {str(t["player_id"]): int(t["count"]) for t in self.raw["trending"]}
        keep: set[str] = set()
        for table in tables.values():
            for k in spans:
                order = sorted(table, key=lambda s: -table[s][k])
                keep |= set(order[:20])
                for at in lockin.SLOTS["UTIL"]:
                    keep |= set([s for s in order if at in self.sheets[s]["positions"]][:FITS])
        return {
            "room": not full,
            "drops": cost[:DROPS],
            "players": [
                {k: f[k] for k in ("sid", "id", "name", "team", "positions", "tag", "mean", "left")}
                | {"next_games": f["next_games"], "week": round(f["waiting"], 1),
                   "next": round(f["next"], 1), "season": round(f["season"], 1),
                   "added": wanted.get(f["sid"], 0),
                   "gains": {gone: t[f["sid"]] for gone, t in tables.items()}}
                for f in free if f["sid"] in keep
            ],
        }  # fmt: skip


def advise(raw: Row, pages: Mapping[str, Row], username: str, now: datetime) -> Row:
    """The Sleeper page: the week of one manager, and the free agents worth adding."""
    about = raw["league"]
    if about["settings"].get("game_mode") != 1:
        raise SleeperError("This page is for Lock-In leagues, where one game a week counts")
    wanted = username.casefold()
    owner = [u for u in raw["users"] if wanted in {
        str(u.get("username") or "").casefold(), str(u.get("display_name") or "").casefold()
    }]  # fmt: skip
    rosters = [r for r in raw["rosters"] if owner and (
        r.get("owner_id") == owner[0]["user_id"] or owner[0]["user_id"] in (r.get("co_owners") or []))]  # fmt: skip
    if len(rosters) != 1:
        raise SleeperError(f"Nobody called {username} has one roster in this league")
    held = League(raw, pages, now)
    if unknown := [s for s in held.slots if s not in lockin.SLOTS]:
        raise SleeperError(f"This page does not know the lineup slot {unknown[0]}")
    [mine] = rosters
    squad = held.squad(mine)
    names = {u["user_id"]: u.get("display_name") for u in raw["users"]}
    legs = {m["roster_id"]: m.get("matchup_id") for m in raw["matchups"]}
    pair = legs.get(mine["roster_id"])
    foe = next((r for r in raw["rosters"] if pair is not None and r["roster_id"] != mine["roster_id"]
                and legs.get(r["roster_id"]) == pair), None)  # fmt: skip
    taken = {str(p) for r in raw["rosters"] for p in r.get("players") or []}

    def total(rows: list[Row]) -> Row:
        starters = [r for r in rows if r["slot"] is not None]
        return {
            "expected": round(sum(r["worth"] for r in starters), 1),
            "locked": round(sum(r["locked"]["points"] for r in starters if r["locked"]), 2),
            "locks": sum(r["locked"] is not None for r in starters), "starters": len(held.slots),
        }  # fmt: skip

    budget = about["settings"].get("waiver_budget")
    return {
        "league": about["name"], "week": held.week, "slots": held.slots,
        "checked": now.isoformat(), "knows_locks": raw["locks"] is not None,
        "through": held.through, "scoring": held.scoring,
        "unscored": sorted(k for k in held.scoring if k not in SCORED),
        "you": {"name": names.get(mine.get("owner_id"))} | total(squad),
        "opponent": foe and {"name": names.get(foe.get("owner_id"))} | total(held.squad(foe)),
        "budget": budget and budget - (mine["settings"].get("waiver_budget_used") or 0),
        "squad": [
            {**r, "worth": round(r["worth"], 1), "waiting": round(r["waiting"], 1),
             "next": round(held.sheet(r["sid"])["next"], 1),
             "season": round(held.sheet(r["sid"])["season"], 1)}
            for r in squad
        ],
        "moves": held.moves(squad),
        "pickups": held.pickups(squad, taken),
    }  # fmt: skip
