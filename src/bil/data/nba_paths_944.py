"""Which of the league's data addresses answer this machine, and how (#944).

The maintainer runs this, not agents (ADR-0051), at home and with any VPN off::

    BIL_MAINTAINER_CAPTURE=1 python -m bil.data.nba_paths_944 OUT --confirm-maintainer-run

It asks each address once over HTTP/2 and once over HTTP/1.1, at least three seconds apart, and
writes the status, protocol, times and headers to ``OUT/report.json``. Nothing is retried. Each
host's robots.txt is read first, and an address that it closes is not asked for. After two refusals
(401, 403 or 429) or two timeouts from one host over one protocol, that pair is left alone. Answers
are checked for the table they should hold and are not kept, apart from the start of an error page.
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
ENOUGH = 2  # refusals or timeouts after which a host is left alone
REFUSED = (401, 403, 429)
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


#: name -> address and the JSON key that a good answer has
ADDRESSES = {
    "control: player movement": (f"{STATS}/js/data/playermovement/NBA_Player_Movement.json", "NBA_Player_Movement"),  # noqa: E501
    "live scoreboard": (f"{LIVE}/scoreboard/todaysScoreboard_00.json", "scoreboard"),
    "live box score": (f"{LIVE}/boxscore/boxscore_{GAME}.json", "game"),
    "live play-by-play": (f"{LIVE}/playbyplay/playbyplay_{GAME}.json", "game"),
    "game log 1960-61 (#945)": (_log("1960-61", "Regular Season"), "resultSets"),
    "game log preseason 2026-27 (#938)": (_log("2026-27", "Pre Season"), "resultSets"),
    "G League game log 2016-17 (#674)": (_log("2016-17", "Regular Season", "20"), "resultSets"),
    "hustle box score (#946)": (_stats("boxscorehustlev2", GameID=GAME), "resultSets"),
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
            "curl_exit": done.returncode, "error": done.stderr.strip()[:300],
            "times": {k: said.get(k) for k in TIMES}, "bytes": said.get("size_download"),
            "headers": [h for h in headers if h and not h.lower().startswith("set-cookie")],
            "body": body.read_bytes() if body.exists() else b"",
        }  # fmt: skip


def judge(result: Result, expected: str) -> str:
    if result["status"] == 0:
        return "timeout" if result["curl_exit"] == 28 else "no connection"
    if result["status"] in REFUSED:
        return "refused"
    if result["status"] != 200:
        return "error"
    try:
        found = json.loads(result["body"])
    except ValueError:
        return "not JSON"
    return "works" if isinstance(found, dict) and found.get(expected) else "empty"


def route() -> str:
    """The network interface in use. One called ``utun`` or ``ppp`` means that a VPN is on."""
    done = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, check=False)  # noqa: E501, S603  # fmt: skip
    found = [x.split(":")[1].strip() for x in done.stdout.splitlines() if "interface:" in x]
    return found[0] if found else "unknown"


def matrix(
    asker: Callable[[str, str], Result] = ask, sleep: Callable[[float], None] = time.sleep
) -> list[Result]:
    rows: list[Result] = []
    bad: Counter[tuple[str, str]] = Counter()
    rules: dict[str, RobotFileParser] = {}

    def look(name: str, url: str, protocol: str) -> Result:
        if rows:
            sleep(SPACE)
        r = asker(url, protocol)
        rows.append({"name": name, "url": url, "asked": protocol, "at": utc_now(), **r})
        return rows[-1]

    for host in dict.fromkeys(urlsplit(u).netloc for u, _ in ADDRESSES.values()):
        r = look("robots.txt", f"https://{host}/robots.txt", "HTTP/2")
        r["verdict"] = "read" if r["status"] == 200 else "not read"
        rules[host] = RobotFileParser()
        # Without the file its rules are not known. The addresses are the ones ADR-0051 admits.
        rules[host].parse(r["body"].decode(errors="replace").splitlines() if r["status"] == 200 else [])  # noqa: E501  # fmt: skip
    for protocol in PROTOCOLS:
        for name, (url, expected) in ADDRESSES.items():
            host = urlsplit(url).netloc
            if not rules[host].can_fetch(default_headers_for(url)["User-Agent"], url):
                rows.append({"name": name, "url": url, "asked": protocol, "verdict": "closed by robots.txt"})  # noqa: E501  # fmt: skip
                continue
            if bad[host, protocol] >= ENOUGH:
                rows.append({"name": name, "url": url, "asked": protocol, "verdict": "not asked"})
                continue
            r = look(name, url, protocol)
            r["verdict"] = judge(r, expected)
            bad[host, protocol] += r["verdict"] in ("refused", "timeout", "no connection")
    for r in rows:
        body = r.pop("body", b"")
        if r["verdict"] in ("refused", "error", "not JSON", "read"):
            r["start"] = body[:1000].decode(errors="replace")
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
    a = parser.parse_args(argv)
    guard(os.environ, a.confirm_maintainer_run, what="address check")
    used = route()
    if used.startswith(("utun", "ppp", "ipsec")):
        raise SystemExit(f"A VPN is on (interface {used}). Turn it off and run this again.")
    a.out.mkdir(parents=True)
    rows = matrix()
    curl = subprocess.run(["curl", "--version"], capture_output=True, text=True, check=False).stdout
    write_json(a.out / "report.json", {"system": platform.platform(), "interface": used, "curl": curl.splitlines()[:1], "rows": rows})  # noqa: E501  # fmt: skip
    print(show(rows))


if __name__ == "__main__":
    main()
