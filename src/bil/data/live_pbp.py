"""Save the plays of today's games while they are on, for ``bil.live.watch`` (#940).

The maintainer runs this, not agents (ADR-0051)::

    python -m bil.data.live_pbp --live DIR --feed FOLDER

It asks ESPN's public game summary for each of today's games from shortly before the tip until a few
minutes after the end, writes the plays in the league's live format to ``FOLDER/<game id>.json``
and updates the forecasts at once, so nothing else has to run. ``--source nba`` asks cdn.nba.com
instead, which is the league's own file (pass ``--transport urlsession`` on macOS per ADR-0141).

An answer that is missing, damaged or about another game changes no file. The file then grows old,
and the page says so.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import time
import zlib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from http.client import HTTPException
from pathlib import Path
from typing import Any

from bil.data.local_capture import (
    CDN_PBP_TEMPLATE,
    ESPN_SCOREBOARD_URL,
    ESPN_SUMMARY_TEMPLATE,
    FetchResponse,
    LocalCaptureError,
    PoliteClient,
    urllib_fetch,
    urlsession_fetcher,
)
from bil.live import feed, watch
from bil.live.tipoff import ET
from bil.site.source import Edition

EVERY = 15.0  # seconds between two requests for one game
EARLY = timedelta(minutes=5)  # before the tip
AFTER = timedelta(minutes=10)  # past the end, for late corrections
LONGEST = timedelta(hours=6)  # after the tip, for a game that never ends
IDLE = 30.0
REFUSED = (401, 403, 429)  # answers after which nothing is asked for a while
PAUSE = 600.0
TIMEOUT = 5  # a game that hangs holds up the others
#: ESPN's abbreviations that differ from the league's
ESPN_TEAM = {
    "GS": "GSW",
    "NO": "NOP",
    "NY": "NYK",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
}
CLOCK = re.compile(r"(?:(\d+):(\d\d)|(\d+(?:\.\d+)?))")
SHOTS = re.compile(r"(\D*?) ?(\d of \d)?")  # "2 of 2", "Flagrant 1 of 2" or "Technical"
TURNOVERS = {"Traveling"}  # the others have "Turnover" in their name
#: fouls that count toward the bonus, and the league's word for each
FOULS = {
    "Personal Foul": "", "Shooting Foul": "shooting", "Loose Ball Foul": "loose ball",
    "Personal Take Foul": "take", "Transition Take Foul": "transition take",
    "Flagrant Foul Type 1": "flagrant-type-1", "Flagrant Foul Type 2": "flagrant-type-2",
    "Away from Play Foul": "away-from-play", "Clear Path Foul": "clear-path",
}  # fmt: skip
#: ESPN calls the free throws after these fouls ordinary, but the ball comes back afterwards
RETURNS = ("Away from Play Foul", "Transition Take Foul", "Flagrant Foul Type 1",
           "Flagrant Foul Type 2", "Clear Path Foul")  # fmt: skip
#: What a damaged answer can raise
PROBLEMS = (OSError, HTTPException, EOFError, zlib.error, ValueError, KeyError, TypeError, AttributeError, IndexError, LocalCaptureError)  # noqa: E501  # fmt: skip


class FeedError(ValueError):
    """An answer that cannot be used."""


def _clock(text: str) -> str:
    found = CLOCK.fullmatch(text)
    if not found:
        raise FeedError(f"clock {text!r}")
    minutes, seconds = (found[1], float(found[2])) if found[1] else ("0", float(found[3]))
    return f"PT{int(minutes):02d}M{seconds:05.2f}S"


def _what(p: Mapping[str, Any], last: tuple[str, str]) -> dict[str, Any]:
    """ESPN's play type in the league's words. ``last`` is the newest foul and its clock."""
    kind = " ".join(str(p["type"]["text"]).split())
    made = "Made" if p["scoringPlay"] else "Missed"
    if kind.startswith("Free Throw"):
        about, turn = SHOTS.fullmatch(kind.removeprefix("Free Throw - ")).groups()  # type: ignore[union-attr]
        if not about and last[1] == p["clock"]["displayValue"] and last[0] in RETURNS:
            about = FOULS[last[0]]
        about = about.lower().replace("clear path", "clear-path")
        return {
            "actionType": "freethrow",
            "subType": turn or "1 of 1",
            "descriptor": "flagrant" if about.startswith("flagrant") else about,
            "shotResult": made,
        }
    if kind == "End Game":
        return {"actionType": "game", "subType": "end"}
    if p["shootingPlay"]:
        worth = int(p["scoreValue"] if p["scoringPlay"] else p.get("pointsAttempted") or 2)
        return {"actionType": {2: "2pt", 3: "3pt"}[worth], "shotResult": made}
    if kind.endswith("Rebound"):
        return {"actionType": "rebound", "subType": kind.split()[0].lower()}
    if "Turnover" in kind or kind in TURNOVERS:
        return {"actionType": "turnover"}
    if kind in FOULS:
        return {"actionType": "foul", "subType": "personal", "descriptor": FOULS[kind]}
    if kind == "Jumpball":
        return {"actionType": "jumpball"}
    return {"actionType": "other", "subType": kind}


def league(summary: Mapping[str, Any], game_id: str, home: int, away: int) -> dict[str, Any]:
    """ESPN's summary of a game as the league's live play-by-play file.

    ESPN sends no line for the start of a period, so each gets one, and none for a correction: a
    changed line keeps its wallclock. ``Collector`` stamps ``edited`` on the last action whenever
    ESPN delivers genuinely new content without a newer wallclock.
    """
    [game] = summary["header"]["competitions"]
    teams = {
        c["homeAway"]: (str(c["team"]["id"]), int(c.get("score") or 0)) for c in game["competitors"]
    }
    ids = {teams["home"][0]: home, teams["away"][0]: away}
    out: list[dict[str, Any]] = []

    def add(p: Mapping[str, Any], **what: Any) -> None:
        team = ids[str(p["team"]["id"])] if p.get("team") else 0
        out.append({
            "actionNumber": int(p["sequenceNumber"]), "orderNumber": len(out),
            "period": int(p["period"]["number"]), "clock": _clock(p["clock"]["displayValue"]),
            "timeActual": p["wallclock"], "teamId": team, "possession": team,
            "scoreHome": str(p["homeScore"]), "scoreAway": str(p["awayScore"]), **what,
        })  # fmt: skip

    period, last = 0, ("", "")
    plays: Sequence[Mapping[str, Any]] = summary.get("plays") or []
    for p in plays:
        while period < int(p["period"]["number"]):
            period += 1
            start = "PT12M00.00S" if period <= 4 else "PT05M00.00S"
            add(p, actionType="period", subType="start", period=period, clock=start, teamId=0)
        what = _what(p, last)
        if what["actionType"] == "foul":
            last = " ".join(p["type"]["text"].split()), p["clock"]["displayValue"]
        add(p, **what)
    ended = bool(game["status"]["type"]["completed"])
    if ended and out and out[-1]["actionType"] != "game":
        score = {"scoreHome": str(teams["home"][1]), "scoreAway": str(teams["away"][1])}
        add(plays[-1], actionType="game", subType="end", clock="PT00M00.00S", teamId=0, **score)
    return {"game": {"gameId": game_id, "actions": out}}


def packed(url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
    """A summary is half a megabyte, and a tenth of that compressed."""
    r = urllib_fetch(url, {**headers, "Accept-Encoding": "gzip"}, timeout)
    if r.headers.get("content-encoding") == "gzip":
        return FetchResponse(r.status, gzip.decompress(r.body), r.headers, r.final_url)
    return r


def polite(transport: str = "urllib") -> PoliteClient:
    """The next look is the retry."""
    if transport == "urlsession":
        return PoliteClient(fetcher=urlsession_fetcher, timeout=TIMEOUT, max_retries=1)
    if transport == "urllib":
        return PoliteClient(fetcher=packed, timeout=TIMEOUT, max_retries=1)
    raise ValueError(f"unknown transport: {transport!r}")


def _actions_digest(actions: Sequence[Mapping[str, Any]]) -> str:
    """Stable hash of ESPN actions ignoring any synthetic ``edited`` stamp."""
    stripped = [{k: v for k, v in a.items() if k != "edited"} for a in actions]
    return hashlib.sha256(json.dumps(stripped, sort_keys=True).encode()).hexdigest()[:16]


@dataclass
class Game:
    id: str
    tip: datetime
    home: int
    away: int
    names: tuple[str, str]  # home, away
    asked: float = float("-inf")
    ended: datetime | None = None
    last_raw_digest: str | None = None
    last_raw_version: datetime | None = None
    last_version: datetime | None = None
    last_sent: dict[str, Any] | None = None
    seen_raw_digests: set[str] = field(default_factory=set)

    def due(self, now: datetime) -> bool:
        end = self.ended + AFTER if self.ended else self.tip + LONGEST
        return self.tip - EARLY <= now < end


@dataclass
class Collector:
    live: Path
    feed: Path
    client: PoliteClient
    source: str = "espn"
    every: float = EVERY
    clock: Callable[[], datetime] = watch.now_utc
    monotonic: Callable[[], float] = time.monotonic
    changed: Callable[[], Any] = lambda: None  # after each saved file
    games: dict[str, Game] = field(default_factory=dict)
    events: dict[str, str] = field(default_factory=dict)  # ESPN's id of each game
    pointer: str = ""
    paused: float = float("-inf")  # until when
    count: Counter[str] = field(default_factory=Counter)
    trouble: dict[str, str] = field(default_factory=dict)

    def slate(self) -> None:
        text = (self.live / "latest.json").read_text()
        if text == self.pointer:
            return
        now = self.clock()
        held = {i: g for i, g in self.games.items() if g.due(now)}
        for r in Edition.open(self.live).table("games"):
            g = Game(
                r["game_id"], datetime.fromisoformat(r["tip_utc"]), r["home_team_id"],
                r["away_team_id"], (r["home"], r["away"]),
            )  # fmt: skip
            old = self.games.get(g.id)
            if old:
                g.asked, g.ended = old.asked, old.ended
                g.last_raw_digest = old.last_raw_digest
                g.last_raw_version = old.last_raw_version
                g.last_version = old.last_version
                g.last_sent, g.seen_raw_digests = old.last_sent, old.seen_raw_digests
            held[g.id] = g
        self.games, self.pointer = held, text

    def _find(self, day: date) -> None:
        """ESPN's ids of a day's games, matched by their two teams."""
        answer = self.client.get(f"{ESPN_SCOREBOARD_URL}?dates={day:%Y%m%d}")
        for e in json.loads(answer.body)["events"]:
            at = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
            [c] = e["competitions"]
            said = [x["team"]["abbreviation"] for x in c["competitors"]]
            names = {ESPN_TEAM.get(n, n) for n in said}
            for g in self.games.values():
                if set(g.names) == names and abs(at - g.tip) < timedelta(hours=12):
                    self.events[g.id] = str(e["id"])

    def _ask(self, g: Game) -> dict[str, Any]:
        if self.source == "nba":
            url = CDN_PBP_TEMPLATE.format(game_id=g.id)
            sent: dict[str, Any] = json.loads(self.client.get(url).body)
            if sent["game"]["gameId"] != g.id:
                raise FeedError("another game's file")
            return sent
        if g.id not in self.events:
            self._find(g.tip.astimezone(ET).date())
        event = self.events.get(g.id)
        if event is None:
            raise FeedError("ESPN's scoreboard does not list the game")
        summary = json.loads(self.client.get(ESPN_SUMMARY_TEMPLATE.format(event_id=event)).body)
        if str(summary["header"]["id"]) != event:
            raise FeedError("another game's summary")
        [game] = summary["header"]["competitions"]
        said = {c["homeAway"]: c["team"]["abbreviation"] for c in game["competitors"]}
        if tuple(ESPN_TEAM.get(said[k], said[k]) for k in ("home", "away")) != g.names:
            raise FeedError("ESPN has another home team")
        return league(summary, g.id, g.home, g.away)

    def _seed_from_disk(self, g: Game) -> None:
        """Recover the last saved version and digest after a collector restart."""
        if g.last_raw_digest is not None:
            return
        path = self.feed / f"{g.id}.json"
        if not path.exists():
            return
        try:
            existing: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            game_obj = existing["game"]
            if str(game_obj["gameId"]) != g.id:
                return
            actions = game_obj["actions"]
            if not actions:
                return
            g.last_version = feed.version(actions)
            g.last_raw_version = feed.happened(actions)
            g.last_raw_digest = _actions_digest(actions)
            g.seen_raw_digests.add(g.last_raw_digest)
            g.last_sent = existing
        except PROBLEMS:
            return

    def _reconcile_espn(self, g: Game, sent: dict[str, Any]) -> dict[str, Any]:
        """Stamp ``edited`` when ESPN modifies or ends a game without advancing wallclock.

        Raw ``timeActual`` timestamps (``feed.happened``) are tracked separately from stamped
        versions so unseen older snapshots and post-restart rollbacks are rejected instead of
        being stamped over newer state. Note: an unseen older snapshot sharing the exact same
        newest ``timeActual``, or a genuine A -> B -> A revert at the same wallclock, remains
        ambiguous and is held until new content arrives.
        """
        self._seed_from_disk(g)
        actions: list[dict[str, Any]] = sent["game"]["actions"]
        if not actions:
            if g.last_raw_digest is not None:
                raise FeedError("ESPN lost its plays")
            return sent
        raw_digest = _actions_digest(actions)
        if raw_digest == g.last_raw_digest and g.last_sent is not None:
            return g.last_sent
        raw_ver = feed.happened(actions)
        if g.last_raw_version is not None and (raw_ver is None or raw_ver < g.last_raw_version):
            raise FeedError("ESPN sent an older snapshot")
        if raw_digest in g.seen_raw_digests:
            raise FeedError("ESPN sent an older snapshot")
        ver = feed.version(actions)
        if g.last_version is not None and ver <= g.last_version:
            bumped = max(self.clock().astimezone(UTC), g.last_version + timedelta(milliseconds=1))
            actions[-1]["edited"] = bumped.isoformat(timespec="milliseconds").replace("+00:00", "Z")
            ver = feed.version(actions)
        g.last_raw_digest = raw_digest
        g.seen_raw_digests.add(raw_digest)
        g.last_sent = sent
        g.last_version = ver
        if raw_ver is not None:
            g.last_raw_version = max(g.last_raw_version, raw_ver) if g.last_raw_version else raw_ver
        return sent

    def look(self) -> int:
        """Ask about each game that is due. Returns how many files were saved."""
        self.slate()
        saved = 0
        for g in list(self.games.values()):
            now = self.monotonic()
            if now < self.paused or not g.due(self.clock()) or now - g.asked < self.every:
                continue
            g.asked = now
            try:
                sent = self._ask(g)
                if self.source == "espn":
                    sent = self._reconcile_espn(g, sent)
                actions = sent["game"]["actions"]
                self._save(g.id, sent)
            except PROBLEMS as error:
                self.count["failed"] += 1
                self.trouble[g.id] = f"{type(error).__name__}: {error}"[:200]
                if getattr(error, "code", None) in REFUSED:
                    self.paused = self.monotonic() + PAUSE
                continue
            saved += 1
            self.count["saved"] += 1
            self.trouble.pop(g.id, None)
            over = bool(actions) and actions[-1]["actionType"] == "game"
            g.ended = (g.ended or self.clock()) if over else None  # an end can be taken back
            self.changed()
        return saved

    def _save(self, game: str, sent: Mapping[str, Any]) -> None:
        """Written again at every look, since the file's age shows that the feed lives."""
        temporary = self.feed / f".{game}.new"
        temporary.write_text(json.dumps(sent), encoding="utf-8")
        os.replace(temporary, self.feed / f"{game}.json")

    def wait(self) -> float:
        """Seconds until the next look."""
        now = self.monotonic()
        if now < self.paused:
            return min(IDLE, self.paused - now)
        nexts = [g.asked + self.every - now for g in self.games.values() if g.due(self.clock())]
        return max(0.5, min([IDLE, *nexts]))


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="the nightly runner's output")
    parser.add_argument("--feed", type=Path, required=True, help="where to save the plays")
    parser.add_argument("--source", choices=("espn", "nba"), default="espn")
    parser.add_argument("--transport", choices=("urllib", "urlsession"), default="urllib")
    parser.add_argument("--every", type=float, default=EVERY, help="seconds, at least 10")
    a = parser.parse_args(argv)
    if a.every < 10:
        parser.error("--every must be at least 10 seconds")
    a.feed.mkdir(parents=True, exist_ok=True)
    seen = watch.Watch(a.live, a.feed)

    def forecast() -> None:
        try:
            seen.look()
        except watch.PROBLEMS as error:
            print(f"forecast: {type(error).__name__}: {error}", file=sys.stderr, flush=True)

    c = Collector(a.live, a.feed, polite(a.transport), a.source, a.every, changed=forecast)
    told: dict[str, str] = {}
    while True:
        try:
            if not c.look():
                forecast()  # keeps the page's clock going
        except PROBLEMS as error:  # an export that is being written; the next look tries again
            print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        if c.trouble != told:
            told = dict(c.trouble)
            at = datetime.now(UTC).isoformat(timespec="seconds")
            print(json.dumps({"at": at, **c.count, "trouble": told}), flush=True)
        time.sleep(c.wait())


if __name__ == "__main__":
    main()
