"""Which of the league's data addresses answer this machine, and how (#944).

The maintainer runs this, not agents (ADR-0051), at home and with any VPN off::

    BIL_MAINTAINER_CAPTURE=1 python -m bil.data.nba_paths_944 OUT --confirm-maintainer-run

It asks each address once over HTTP/2 and once over HTTP/1.1, at least three seconds apart. Nothing
is retried and no redirect is followed. ``OUT/report.json`` gets the status, the protocol spoken, the
times and a few harmless headers. Answers, error texts and other headers are not kept, since they can
hold cookies or this machine's address.

**When it stops.** Each host's robots.txt is read first, and an address that it closes is not asked
for. If the file is refused or cannot be read, the host is not asked at all, unless the maintainer
adds ``--without-robots`` (RFC 9309 reads a refused file as no rules). After one 429, or two answers of
401 or 403 over either protocol, the host is left alone. Two timeouts end one protocol only, because
the difference between the protocols is what the check is for.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit
from urllib.robotparser import RobotFileParser

from bil.data.local_capture import default_headers_for
from bil.data.maintainer_capture import guard
from bil.data.pilot_sources import utc_now, write_json

GAME = "0022500001"  # a finished game of 2025-26
LIVE, STATS = "https://cdn.nba.com/static/json/liveData", "https://stats.nba.com"
SPACE = 3.0  # seconds between requests
TIMEOUT = 20
ENOUGH = 2  # refusals by a host, or timeouts over one protocol
SLOW_DOWN = 429
REFUSED = (401, 403, SLOW_DOWN)
KEPT = ("server", "content-type", "content-encoding", "content-length", "retry-after")
SPOKEN = {"2": "HTTP/2", "1.1": "HTTP/1.1"}
PROTOCOLS = {"HTTP/2": "--http2", "HTTP/1.1": "--http1.1"}
TIMES = ("time_namelookup", "time_connect", "time_appconnect", "time_starttransfer", "time_total")
Result = dict[str, Any]


def _stats(table: str, **query: Any) -> str:
    return f"{STATS}/stats/{table}?{urlencode(query)}"


def _log(season: str, kind: str, league: str = "00") -> str:
    return _stats(
        "leaguegamelog", Counter=0, DateFrom="", DateTo="", Direction="ASC", LeagueID=league,
        PlayerOrTeam="P", Season=season, SeasonType=kind, Sorter="DATE",
    )  # fmt: skip


#: name -> address and what a good answer holds: a list of tables, or one named part
ADDRESSES = {
    "control: player movement": (f"{STATS}/js/data/playermovement/NBA_Player_Movement.json", "NBA_Player_Movement"),  # noqa: E501
    "live scoreboard": (f"{LIVE}/scoreboard/todaysScoreboard_00.json", "scoreboard"),
    "live box score": (f"{LIVE}/boxscore/boxscore_{GAME}.json", "game"),
    "live play-by-play": (f"{LIVE}/playbyplay/playbyplay_{GAME}.json", "game"),
    "game log 1960-61 (#945)": (_log("1960-61", "Regular Season"), "resultSets"),
    "game log preseason 2026-27 (#938)": (_log("2026-27", "Pre Season"), "resultSets"),
    "G League game log 2016-17 (#674)": (_log("2016-17", "Regular Season", "20"), "resultSets"),
    "hustle box score (#946)": (_stats("boxscorehustlev2", GameID=GAME), "boxScoreHustle"),
    "shot clock splits 2025-26 (#673)": (
        _stats(
            "leaguedashplayerptshot", CloseDefDistRange="", College="", Conference="", Country="",
            DateFrom="", DateTo="", Division="", DraftPick="", DraftYear="", DribbleRange="",
            GameScope="", GameSegment="", GeneralRange="Overall", Height="", LastNGames=0,
            LeagueID="00", Location="", Month=0, OpponentTeamID=0, Outcome="", PORound=0,
            PaceAdjust="N", PerMode="Totals", Period=0, PlayerExperience="", PlayerPosition="",
            PlusMinus="N", Rank="N", Season="2025-26", SeasonSegment="",
            SeasonType="Regular Season", ShotClockRange="24-22", ShotDistRange="",
            StarterBench="", TeamID=0, TouchTimeRange="", VsConference="", VsDivision="", Weight="",
        ),
        "resultSets",
    ),
}  # fmt: skip


def ask(url: str, protocol: str) -> Result:
    """One request with the system's curl. Its body is returned under ``body``."""
    with tempfile.TemporaryDirectory() as folder:
        head, body = Path(folder, "head"), Path(folder, "body")
        command = [
            "curl", "-q", "--silent", "--show-error", "--compressed", PROTOCOLS[protocol],
            "--max-time", str(TIMEOUT), "--dump-header", str(head), "--output", str(body),
            "--write-out", "%{json}",
        ]  # fmt: skip
        for name, value in default_headers_for(url).items():
            command += ["--header", f"{name}: {value}"]
        done = subprocess.run([*command, url], capture_output=True, text=True, check=False)  # noqa: S603
        try:
            said = json.loads(done.stdout)
        except ValueError:
            said = {}
        headers = head.read_text(errors="replace").splitlines() if head.exists() else []
        return {
            "status": int(said.get("http_code") or 0), "spoke": said.get("http_version"),
            "curl_exit": done.returncode,
            "times": {k: said.get(k) for k in TIMES}, "bytes": said.get("size_download"),
            "headers": {
                name.lower(): value.strip()[:80]
                for name, mark, value in (h.partition(":") for h in headers)
                if mark and name.lower() in KEPT
            },
            "body": body.read_bytes() if body.exists() else b"",
        }  # fmt: skip


def judge(result: Result, expected: str) -> str:
    """What one answer means. A cut-off answer never counts as good, whatever its status."""
    if result["status"] in REFUSED:
        return "refused"
    if result["curl_exit"]:
        return "timeout" if result["curl_exit"] == 28 else "no whole answer"
    if result["status"] != 200:
        return "error"
    try:
        found = json.loads(result["body"])
    except ValueError:
        return "not JSON"
    part = found.get(expected) if isinstance(found, dict) else None
    if expected == "resultSets":
        tables = part if isinstance(part, list) else []
        return "works" if any(isinstance(t, dict) and t.get("rowSet") for t in tables) else "empty"
    return "works" if part else "empty"


def rules(result: Result, without: bool) -> RobotFileParser | None:
    """The host's rules, or None if they cannot be known."""
    parser = RobotFileParser()
    text = result["body"].decode(errors="replace")
    if result["status"] in (404, 410) and not result["curl_exit"]:
        text = ""  # there is no such file, so there are no rules
    elif result["status"] != 200 or result["curl_exit"] or "<html" in text.lower():
        if not without or result["status"] == SLOW_DOWN:
            return None
        text = ""
    parser.parse(text.splitlines())
    return parser


def route() -> str:
    """The network interface in use. One called ``utun`` or ``ppp`` means that a VPN is on."""
    done = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, check=False)  # noqa: E501, S603  # fmt: skip
    found = [x.split(":")[1].strip() for x in done.stdout.splitlines() if "interface:" in x]
    return found[0] if found else "unknown"


def matrix(
    asker: Callable[[str, str], Result] = ask,
    sleep: Callable[[float], None] = time.sleep,
    without_robots: bool = False,
) -> list[Result]:
    rows: list[Result] = []
    refusals: Counter[str] = Counter()
    timeouts: Counter[tuple[str, str]] = Counter()
    known: dict[str, RobotFileParser | None] = {}

    def look(name: str, url: str, protocol: str) -> Result:
        if rows:
            sleep(SPACE)
        r = asker(url, protocol)
        rows.append({"name": name, "url": url, "asked": protocol, "at": utc_now(), **r})
        return rows[-1]

    for host in dict.fromkeys(urlsplit(u).netloc for u, _ in ADDRESSES.values()):
        r = look("robots.txt", f"https://{host}/robots.txt", "HTTP/2")
        known[host] = rules(r, without_robots)
        r["verdict"] = "read" if known[host] else "not readable"
        refusals[host] += r["status"] in REFUSED
    for protocol in PROTOCOLS:
        for name, (url, expected) in ADDRESSES.items():
            host = urlsplit(url).netloc
            allowed = known[host]
            why = None
            if allowed is None:
                why = "not asked: robots.txt not readable"
            elif not allowed.can_fetch(default_headers_for(url)["User-Agent"], url):
                why = "closed by robots.txt"
            elif refusals[host] >= ENOUGH:
                why = "not asked: host refuses"
            elif timeouts[host, protocol] >= ENOUGH:
                why = "not asked: timeouts"
            if why:
                rows.append({"name": name, "url": url, "asked": protocol, "verdict": why})
                continue
            r = look(name, url, protocol)
            r["verdict"] = judge(r, expected)
            if r["verdict"] == "works" and SPOKEN.get(str(r["spoke"])) != protocol:
                r["verdict"] = "works, but over another protocol"
            refusals[host] += ENOUGH if r["status"] == SLOW_DOWN else r["verdict"] == "refused"
            timeouts[host, protocol] += r["verdict"] in ("timeout", "no whole answer")
    for r in rows:
        r.pop("body", None)
    return rows


def show(rows: Sequence[Mapping[str, Any]]) -> str:
    lines = [f"{'address':38} {'asked':9} {'spoke':6} {'status':>6} {'seconds':>8}  verdict"]
    for r in rows:
        seconds = (r.get("times") or {}).get("time_total")
        lines.append(
            f"{r['name']:38} {r['asked']:9} {r.get('spoke') or '-':6} {r.get('status', '-'):>6} "
            f"{'-' if seconds is None else format(seconds, '.2f'):>8}  {r['verdict']}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("out", type=Path, help="a new folder for the report")
    parser.add_argument("--confirm-maintainer-run", action="store_true")
    parser.add_argument(
        "--without-robots", action="store_true", help="also ask a host whose robots.txt is refused"
    )  # noqa: E501
    a = parser.parse_args(argv)
    guard(os.environ, a.confirm_maintainer_run, what="address check")
    used = route()
    if used.startswith(("utun", "ppp", "ipsec")):
        raise SystemExit(f"A VPN is on (interface {used}). Turn it off and run this again.")
    curl = subprocess.run(["curl", "--version"], capture_output=True, text=True, check=False).stdout
    if "HTTP2" not in curl:
        raise SystemExit("This machine's curl does not speak HTTP/2.")
    a.out.mkdir(parents=True)
    rows = matrix(without_robots=a.without_robots)
    write_json(a.out / "report.json", {"system": platform.platform(), "interface": used, "curl": curl.splitlines()[:1], "rows": rows})  # noqa: E501  # fmt: skip
    print(show(rows))


if __name__ == "__main__":
    main()
