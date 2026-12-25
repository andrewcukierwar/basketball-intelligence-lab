"""Which first-round picks had left their own team, by draft, from Wikipedia (#939).

    python -m bil.data.draft_picks_939 fetch RAW
    python -m bil.data.draft_picks_939 build RAW OUT

``fetch`` makes one request to Wikipedia's API for the pages of the drafts from 2005 to 2026 (text
under CC BY-SA 4.0). ``build`` writes one row per pick: the team whose record set its place, the
team that held it on draft day and the date of the first trade that the page gives for it.

**Clock.** A trade's date says when the pick left. Its place says nothing before the season ends.
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data.pilot_sources import sha256_file, utc_now, write_json

VERSION = "draft-picks-939-v1"
API = "https://en.wikipedia.org/w/api.php"
AGENT = "research-script/1.0"
DRAFTS = range(2005, 2027)
FIRST_ROUND = 30
#: Team names as the pages print them, old cities included
TEAMS = {
    "Atlanta": 1610612737, "Boston": 1610612738, "Cleveland": 1610612739, "New Orleans": 1610612740,
    "Chicago": 1610612741, "Dallas": 1610612742, "Denver": 1610612743, "Golden State": 1610612744,
    "Houston": 1610612745, "L.A. Clippers": 1610612746, "LA Clippers": 1610612746,
    "Los Angeles Clippers": 1610612746, "L.A. Lakers": 1610612747, "LA Lakers": 1610612747,
    "Los Angeles Lakers": 1610612747, "Miami": 1610612748, "Milwaukee": 1610612749,
    "Minnesota": 1610612750, "New Jersey": 1610612751, "Brooklyn": 1610612751,
    "New York": 1610612752, "Orlando": 1610612753, "Indiana": 1610612754,
    "Philadelphia": 1610612755, "Phoenix": 1610612756, "Portland": 1610612757,
    "Sacramento": 1610612758, "San Antonio": 1610612759, "Seattle": 1610612760,
    "Oklahoma City": 1610612760, "Toronto": 1610612761, "Utah": 1610612762, "Memphis": 1610612763,
    "Washington": 1610612764, "Detroit": 1610612765, "Charlotte": 1610612766,
}  # fmt: skip
NAMES = "|".join(re.escape(n) for n in sorted(TEAMS, key=len, reverse=True))
#: A holder is a full name, so that no college is taken for a team
HOLDER = re.compile(
    rf"(?:^|\|\s*)(Los Angeles Lakers|Los Angeles Clippers|(?:{NAMES})(?=(?:/Oklahoma City)? [A-Z7]))"
)
NOTE = re.compile(r"\{\{\s*(refn|#tag:ref|efn|note label|ref label|cref)", re.IGNORECASE)
DATED = re.compile(r"([A-Z][a-z]+ \d{1,2}, \d{4})")


class PickError(ValueError):
    """A page that does not read as expected."""


def fetch(raw: Path) -> None:
    raw.mkdir(parents=True)
    titles = "|".join(f"{y} NBA draft" for y in DRAFTS)
    query = {
        "action": "query", "titles": titles, "prop": "revisions", "rvslots": "main",
        "rvprop": "content|ids|timestamp", "format": "json", "formatversion": "2", "maxlag": "5",
    }  # fmt: skip
    request = urllib.request.Request(f"{API}?{urllib.parse.urlencode(query)}", headers={"User-Agent": AGENT})  # noqa: E501  # fmt: skip
    with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310 - fixed https host
        body = answer.read()
    if len(json.loads(body)["query"]["pages"]) != len(DRAFTS):
        raise PickError("a page is missing")
    (raw / "drafts.json").write_bytes(body)
    write_json(raw / "manifest.json", {"url": API, "titles": titles, "fetched_at": utc_now(), "sha256": sha256_file(raw / "drafts.json"), "license": "CC BY-SA 4.0"})  # noqa: E501  # fmt: skip


def split_notes(text: str) -> tuple[str, list[str]]:
    """The text without its footnote templates, and those footnotes."""
    out, notes, at = "", [], 0
    while at < len(text):
        if not text.startswith("{{", at):
            out += text[at]
            at += 1
            continue
        depth, end = 0, at
        while end < len(text):
            pair = text[end : end + 2]
            depth += (pair == "{{") - (pair == "}}")
            end += 2 if pair in ("{{", "}}") else 1
            if depth == 0:
                break
        body = text[at:end]
        if NOTE.match(body):
            notes.append(body)
            out += " "
        elif inner := re.match(r"\{\{\s*small\s*\|(.*)\}\}$", body, re.IGNORECASE | re.DOTALL):
            more, held = split_notes(inner[1])
            out, notes = out + more, notes + held
        else:
            out += body
        at = end
    return out, notes


def plain(text: str) -> str:
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    return " ".join(re.sub(r"<[^>]+>|''+", " ", text).split())


def picks(draft: int, page: str) -> Iterator[dict[str, Any]]:
    """The first round of one draft."""
    page = re.sub(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>|<!--.*?-->", "", page, flags=re.DOTALL)
    start = re.search(r"==\s*Draft selections\s*==", page)
    end = re.search(r"\n==\s*Notable undrafted", page)
    if not start or not end:
        raise PickError(f"{draft}: no table of selections")
    for row in re.split(r"\n\|-", page[start.end() : end.start()])[1:]:
        text, notes = split_notes(row)
        cells = [c.strip() for c in re.split(r"\n[|!]|\|\|", text) if c.strip()]
        numbers = [re.sub(r"\D", "", c.rsplit("|", 1)[-1]) for c in cells[:2]]
        if len(numbers) < 2 or numbers[0] != "1":
            continue
        cell = next((c for c in map(plain, cells[2:]) if HOLDER.search(c)), None)
        if cell is None:
            raise PickError(f"{draft} pick {numbers[1]}: no team")
        holder = HOLDER.search(cell)
        source = re.search(rf"\(\s*from (?:the )?({NAMES})", cell)
        assert holder
        said = " ".join(plain(n) for n in notes)
        dates = [datetime.strptime(d, "%B %d, %Y").date() for d in DATED.findall(said)]
        yield {
            "draft": draft, "pick": int(numbers[1]), "own_team_id": TEAMS[(source or holder)[1]],
            "holder_team_id": TEAMS[holder[1]], "traded": source is not None,
            "first_trade": min(dates).isoformat() if source and dates else None,
            "notes": said if source else "",
        }  # fmt: skip


def build(raw: Path, out: Path) -> dict[str, Any]:
    manifest = json.loads((raw / "manifest.json").read_text())
    if sha256_file(raw / "drafts.json") != manifest["sha256"]:
        raise PickError("the saved pages changed")
    rows: list[dict[str, Any]] = []
    revisions = {}
    for page in json.loads((raw / "drafts.json").read_text())["query"]["pages"]:
        draft, revision = int(page["title"][:4]), page["revisions"][0]
        revisions[draft] = revision["revid"]
        rows += picks(draft, revision["slots"]["main"]["content"])
    check(rows)
    rows.sort(key=lambda r: (r["draft"], r["pick"]))
    out.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows), out / "picks.parquet")
    made = {
        "version": VERSION, "license": "CC BY-SA 4.0", "revisions": revisions, "rows": len(rows),
        "traded": sum(r["traded"] for r in rows), "sha256": sha256_file(out / "picks.parquet"),
        "traded_without_date": sum(r["traded"] and not r["first_trade"] for r in rows),
    }  # fmt: skip
    write_json(out / "manifest.json", made)
    return made


def check(rows: list[dict[str, Any]]) -> None:
    """Every draft has picks 1 to 30, and every team's record sets one of them."""
    for draft in DRAFTS:
        mine = [r for r in rows if r["draft"] == draft]
        if sorted(r["pick"] for r in mine) != list(range(1, FIRST_ROUND + 1)):
            raise PickError(f"{draft}: not picks 1 to {FIRST_ROUND}")
        teams = [r["own_team_id"] for r in mine]
        if twice := {t for t in teams if teams.count(t) > 1}:
            raise PickError(f"{draft}: two own picks for {sorted(twice)}, none for {sorted(set(TEAMS.values()) - set(teams))}")  # noqa: E501  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=("fetch", "build"))
    parser.add_argument("raw", type=Path)
    parser.add_argument("out", type=Path, nargs="?")
    a = parser.parse_args()
    if a.command == "fetch":
        fetch(a.raw)
    elif a.out is None:
        parser.error("build needs an output folder")
    else:
        print(json.dumps(build(a.raw, a.out), indent=1))


if __name__ == "__main__":
    main()
