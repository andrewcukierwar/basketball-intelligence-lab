"""Which of the league's data addresses answer this machine, and how (#944).

The maintainer runs this, not agents (ADR-0051), at home and with any VPN off::

    BIL_MAINTAINER_CAPTURE=1 python -m bil.data.nba_paths_944 OUT --confirm-maintainer-run

It asks each address once over HTTP/2 and once over HTTP/1.1, at least three seconds apart. Nothing
is retried; only ``robots.txt`` follows redirects (up to 5 hops, per RFC 9309 §2.3.1.2), while data
addresses never follow redirects. ``OUT/report.json`` gets the status, the protocol spoken, the
times and a few harmless headers. Answers, error texts and other headers are not kept, since they can
hold cookies or this machine's address.

**When it stops.** Each host's robots.txt is read first per RFC 9309: an explicit Disallow rule
is respected, while a 4xx response (401, 403, 404, 410) means no disallow rules. After one 429
(rate limit), the host is left alone. Individual 401/403 endpoint responses are recorded without
aborting the rest of the diagnostic matrix. Two timeouts end one protocol only, because the
difference between the protocols is what the check is for.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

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


#: name -> address, the part that a good answer has, and what that part holds
ADDRESSES = {
    "control: player movement": (f"{STATS}/js/data/playermovement/NBA_Player_Movement.json", "NBA_Player_Movement", "rows"),  # noqa: E501
    "live scoreboard": (f"{LIVE}/scoreboard/todaysScoreboard_00.json", "scoreboard", "gameDate"),
    "live box score": (f"{LIVE}/boxscore/boxscore_{GAME}.json", "game", "gameId"),
    "live play-by-play": (f"{LIVE}/playbyplay/playbyplay_{GAME}.json", "game", "gameId"),
    "game log 1960-61 (#945)": (_log("1960-61", "Regular Season"), "resultSets", "rowSet"),
    "game log preseason 2026-27 (#938)": (_log("2026-27", "Pre Season"), "resultSets", "rowSet"),
    "G League game log 2016-17 (#674)": (_log("2016-17", "Regular Season", "20"), "resultSets", "rowSet"),
    "hustle box score (#946)": (_stats("boxscorehustlev2", GameID=GAME), "boxScoreHustle", "gameId"),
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
        "rowSet",
    ),
}  # fmt: skip


def _final_headers(raw_lines: Sequence[str]) -> dict[str, str]:
    """Keep harmless headers from the final HTTP response block only."""
    block: list[str] = []
    for line in raw_lines:
        if line.startswith("HTTP/"):
            block = []
        else:
            block.append(line)
    return {
        name.lower(): value.strip()[:80]
        for name, mark, value in (h.partition(":") for h in block)
        if mark and name.lower() in KEPT
    }


def ask(url: str, protocol: str, *, follow_redirects: bool = False) -> Result:
    """One request with the system's curl. Its body is returned under ``body``."""
    with tempfile.TemporaryDirectory() as folder:
        head, body = Path(folder, "head"), Path(folder, "body")
        command = [
            "curl", "-q", "--silent", "--show-error", "--compressed", PROTOCOLS[protocol],
            "--max-time", str(TIMEOUT), "--dump-header", str(head), "--output", str(body),
            "--write-out", "%{json}",
        ]  # fmt: skip
        if follow_redirects:
            command += ["--location", "--max-redirs", "5", "--proto-redir", "=https,http"]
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
            "headers": _final_headers(headers),
            "body": body.read_bytes() if body.exists() else b"",
        }  # fmt: skip


def judge(result: Result, part: str, sign: str) -> str:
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
    held = found.get(part) if isinstance(found, dict) else None
    if part == "resultSets" and isinstance(held, list):
        good = any(isinstance(t, dict) and t.get(sign) for t in held)
    else:
        value = held.get(sign) if isinstance(held, dict) else None
        good = value == GAME if sign == "gameId" else bool(value)
    return "works" if good else "empty"


def _plain(text: str) -> str:
    """Letters, digits and ``-._~`` written as themselves, as RFC 9309 compares them."""

    def one(m: re.Match[str]) -> str:
        found = chr(int(m[1], 16))
        return found if re.fullmatch(r"[A-Za-z0-9._~-]", found) else m[0].upper()

    return re.sub(r"%([0-9A-Fa-f]{2})", one, text)


class Rules:
    """A robots.txt (RFC 9309), read strictly.

    The rules for every client count, and so do those for any name in this client's own.
    """

    def __init__(self, text: str, agent: str = "") -> None:
        self.groups: dict[str, list[tuple[str, bool]]] = {}
        agents: list[str] = []
        open_group = False
        for line in text.removeprefix("\ufeff").splitlines():
            name, mark, value = line.split("#")[0].partition(":")
            name, value = name.strip().lower(), value.strip()
            if not mark:
                continue
            if name == "user-agent":
                agents = [*agents, value.lower()] if open_group else [value.lower()]
                open_group = True
            elif name in ("allow", "disallow"):
                open_group = False
                for who in agents if value else ():
                    if who == "*" or (who and who.split("/")[0] in agent.lower()):
                        self.groups.setdefault(who, []).append((_plain(value), name == "allow"))

    def allow(self, url: str) -> bool:
        """In each group the longest rule that fits decides. Between equals, the one that allows."""
        at = urlsplit(url)
        path = _plain(f"{at.path}?{at.query}" if at.query else at.path)
        fits = [
            [(len(rule), good) for rule, good in g if self._fits(rule, path)]
            for g in self.groups.values()
        ]  # noqa: E501
        return all(max(group)[1] for group in fits if group)

    @staticmethod
    def _fits(rule: str, path: str) -> bool:
        body = ".*".join(re.escape(piece) for piece in rule.removesuffix("$").split("*"))
        return re.match(body + ("$" if rule.endswith("$") else ""), path) is not None


def rules(result: Result) -> tuple[Rules | None, str]:
    """The host's rules per RFC 9309, or None if unavailable (5xx / transport error)."""
    text = result["body"].decode("utf-8", errors="replace").removeprefix("\ufeff")
    if result["curl_exit"]:
        return None, "not readable"
    if result["status"] in (401, 403, 404, 410):
        return Rules(""), "no such file" if result["status"] in (404, 410) else "no rules (refused)"
    page = "html" in result["headers"].get("content-type", "").lower() or text.lstrip()[:1] in (
        "<",
        "{",
    )  # noqa: E501
    if result["status"] != 200 or page:
        return None, "not readable"
    return Rules(text, default_headers_for(STATS)["User-Agent"]), "read"


def route() -> str:
    """The network interface in use. One called ``utun`` or ``ppp`` means that a VPN is on."""
    done = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, check=False)  # noqa: E501, S603  # fmt: skip
    found = [x.split(":")[1].strip() for x in done.stdout.splitlines() if "interface:" in x]
    return found[0] if found else "unknown"


def ask_urlsession(url: str, protocol: str, *, follow_redirects: bool = False) -> Result:
    """One request with native macOS Foundation.URLSession (#944, ADR-0141)."""
    from bil.data.macos_urlsession import URLSessionError, urlsession_fetch

    try:
        resp = urlsession_fetch(
            url,
            headers=default_headers_for(url),
            timeout=float(TIMEOUT),
            follow_redirects=follow_redirects,
            max_redirs=5,
            enforce_allowlist=True,
            https_only=True,
            extra_allowed_hosts=("www.nba.com",) if follow_redirects else (),
        )
    except URLSessionError as exc:
        code = 28 if exc.error_code == -1001 else (47 if exc.error_code == 47 else 1)
        return {
            "status": 0,
            "spoke": None,
            "curl_exit": code,
            "times": {"time_total": float(TIMEOUT) if code == 28 else None},
            "bytes": 0,
            "headers": {},
            "body": b"",
        }
    return {
        "status": resp.status,
        "spoke": "URLSession",
        "curl_exit": 0,
        "times": {"time_total": resp.elapsed_seconds},
        "bytes": len(resp.body),
        "headers": {k: v[:80] for k, v in resp.headers.items() if k in KEPT},
        "body": resp.body,
    }


def matrix(
    asker: Callable[[str, str], Result] = ask,
    sleep: Callable[[float], None] = time.sleep,
    robots_asker: Callable[[str, str], Result] | None = None,
    protocols: Sequence[str] | None = None,
) -> list[Result]:
    rows: list[Result] = []
    rate_limited: set[str] = set()
    timeouts: Counter[tuple[str, str]] = Counter()
    known: dict[str, Rules | None] = {}
    fetch_robots = (
        robots_asker
        if robots_asker is not None
        else ((lambda u, p: ask(u, p, follow_redirects=True)) if asker is ask else asker)
    )
    chosen_protocols = tuple(PROTOCOLS) if protocols is None else tuple(protocols)

    def look(
        name: str,
        url: str,
        protocol: str,
        fetcher: Callable[[str, str], Result] = asker,
    ) -> Result:
        if rows:
            sleep(SPACE)
        r = fetcher(url, protocol)
        rows.append({"name": name, "url": url, "asked": protocol, "at": utc_now(), **r})
        return rows[-1]

    for host in dict.fromkeys(urlsplit(u).netloc for u, _, _ in ADDRESSES.values()):
        r = look(
            "robots.txt", f"https://{host}/robots.txt", chosen_protocols[0], fetcher=fetch_robots
        )
        known[host], r["verdict"] = rules(r)
        if r["status"] == SLOW_DOWN:
            rate_limited.add(host)
    for protocol in chosen_protocols:
        for name, (url, part, sign) in ADDRESSES.items():
            host = urlsplit(url).netloc
            allowed = known[host]
            why = None
            if host in rate_limited:
                why = "not asked: rate limited"
            elif allowed is None:
                why = "not asked: robots.txt not readable"
            elif not allowed.allow(url):
                why = "closed by robots.txt"
            elif timeouts[host, protocol] >= ENOUGH:
                why = "not asked: no answers"
            if why:
                rows.append({"name": name, "url": url, "asked": protocol, "verdict": why})
                continue
            r = look(name, url, protocol)
            r["verdict"] = judge(r, part, sign)
            if (
                r["verdict"] == "works"
                and protocol in PROTOCOLS
                and SPOKEN.get(str(r["spoke"])) != protocol
            ):
                r["verdict"] = "works, but over another protocol"
            if r["status"] == SLOW_DOWN:
                rate_limited.add(host)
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
    parser.add_argument(
        "--transport",
        choices=("curl", "urlsession"),
        default="curl",
        help="HTTP transport (curl tests HTTP/2 vs HTTP/1.1; urlsession uses macOS Foundation)",
    )
    parser.add_argument("--confirm-maintainer-run", action="store_true")
    a = parser.parse_args(argv)
    guard(os.environ, a.confirm_maintainer_run, what="address check")
    used = route()
    if used.startswith(("utun", "ppp", "ipsec")):
        raise SystemExit(f"A VPN is on (interface {used}). Turn it off and run this again.")
    if a.transport == "urlsession":
        from bil.data.macos_urlsession import ensure_helper_binary

        ensure_helper_binary()
        a.out.mkdir(parents=True)
        rows = matrix(
            asker=ask_urlsession,
            robots_asker=lambda u, p: ask_urlsession(u, p, follow_redirects=True),
            protocols=("URLSession",),
        )
        write_json(
            a.out / "report.json",
            {
                "system": platform.platform(),
                "interface": used,
                "transport": "urlsession",
                "rows": rows,
            },
        )
        print(show(rows))
        return
    curl = subprocess.run(["curl", "--version"], capture_output=True, text=True, check=False).stdout
    if "HTTP2" not in curl:
        raise SystemExit("This machine's curl does not speak HTTP/2.")
    a.out.mkdir(parents=True)
    rows = matrix()
    write_json(a.out / "report.json", {"system": platform.platform(), "interface": used, "curl": curl.splitlines()[:1], "rows": rows})  # noqa: E501  # fmt: skip
    print(show(rows))


if __name__ == "__main__":
    main()
