"""First-round picks in every trade since 2004, with their protections, from Wikipedia (#939).

    python -m bil.data.pick_protections_939 RAW DRAFTS OUT

``RAW`` holds the lists of each season's transactions (CC BY-SA 4.0), ``DRAFTS`` the ``picks.parquet`` of
``draft-picks-939-v1``. ``OUT/trades.parquet`` has one row per first-round pick in a trade and
``OUT/spring.parquet`` one per team and draft: was its own pick protected on March 1?

**Clock.** A trade has its own day. The pages are read as they are today, so a range written later
into a note cannot be told from one known on the day of the trade.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data import draft_picks_939 as drafts
from bil.data.espn_box_crosswalk import NBA_TEAM_IDS
from bil.data.pilot_sources import sha256_file, utc_now, write_json

VERSION = "pick-protections-939-v1"
LAST_DRAFT = 2027
OLD_CODES = {
    "NJN": "BKN", "SEA": "OKC", "NOH": "NOP", "NOK": "NOP", "PHO": "PHX", "GS": "GSW", "NY": "NYK",
    "SA": "SAS", "WSH": "WAS", "CHO": "CHA", "NO": "NOP", "UTH": "UTA", "BRK": "BKN",
}  # fmt: skip
CODES = {k: int(v) for k, v in NBA_TEAM_IDS.items()} | {
    old: int(NBA_TEAM_IDS[new]) for old, new in OLD_CODES.items()
}
CITY = re.compile(rf"\b({drafts.NAMES})\b")
CODE = re.compile(rf"\b({'|'.join(sorted(CODES, key=len, reverse=True))})\b")
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
DAY = re.compile(rf"\b({MONTHS})\s+(\d{{1,2}})\b")
TO = re.compile(r"To (?:the )?(?:'')?\[\[([^\]|]+)")
FIRST = re.compile(r"(?:first|1st)[- ]round", re.IGNORECASE)
YEAR = re.compile(r"\b(20[0-4]\d)\b")
SWAP = re.compile(r"\bswap", re.IGNORECASE)
PROTECTED = re.compile(r"protect", re.IGNORECASE)
#: "receives the pick if it is No. 5-30": protected through 4. "protected No. 1-4": through 4.
CONVEYS = re.compile(
    r"\bif\s+(?:it(?:'s| is)?|the pick is)?\s*(?:No\.?|Nos\.?)?\s*(\d{1,2})\s*[-–]\s*30",
    re.IGNORECASE,
)  # noqa: E501
KEPT = re.compile(
    r"(?:protected(?:\s+(?:for|if))?\s*(?:No\.?|Nos\.?|picks?)?\s*1\s*[-–]\s*(\d{1,2})|top[- ](\w+)[- ]protected)",
    re.IGNORECASE,
)  # noqa: E501
WORDS = {
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "ten": 10,
    "fourteen": 14,
}
LOTTERY = 14


class ProtectionError(ValueError):
    """A page that does not read as expected."""


def protected_through(text: str) -> int | None:
    """The last pick that the team keeps, if the text says so."""
    if m := CONVEYS.search(text):
        return int(m[1]) - 1
    if m := KEPT.search(text):
        said = m[1] or m[2].lower()
        return int(said) if said.isdigit() else WORDS.get(said)
    return LOTTERY if re.search(r"lottery[- ]protected", text, re.IGNORECASE) else None


def owed_in(draft: int, text: str) -> list[int]:
    """The drafts in which the pick may still go. Years named only for second-round picks do not count."""
    years = {draft}
    for part in re.split(r"[;.,](?!\d)|\b(?:else|otherwise)\b", text):
        if re.search(r"(?:second|2nd)[- ]round", part, re.IGNORECASE):
            break  # what the other team gets instead, and all that follows
        years |= {int(y) for y in YEAR.findall(part) if draft <= int(y) <= draft + 7}
    return sorted(years)


def named(text: str) -> list[int]:
    """The teams a text names, by code or by city."""
    found = [(m.start(), CODES[m[1]]) for m in CODE.finditer(text)]
    found += [(m.start(), drafts.TEAMS[m[1]]) for m in CITY.finditer(text)]
    return list(dict.fromkeys(team for _, team in sorted(found)))


def trades(start: int, page: str) -> Iterator[dict[str, Any]]:
    """Each first-round pick in the trades of the season that began in ``start``."""
    page = drafts.CITATION.sub("", drafts.GROUPED.sub(r"{{refn|\1|\2}}", page))
    head = re.search(r"\n(=+)\s*Trades\s*\1", page)
    if not head:
        raise ProtectionError(f"{start}: no trades")
    rest = page[head.end() :]
    if end := re.search(rf"\n={{2,{len(head[1])}}}[^=]", rest):
        rest = rest[: end.start()]
    day: date | None = None
    year = start
    for row in re.split(r"\n\|-", rest):
        blocks = list(TO.finditer(row))
        # A trade of three teams has its day in a row of its own
        if m := DAY.search(row[: blocks[0].start()] if blocks else row):
            month = datetime.strptime(m[1], "%B").month
            if day and month < day.month and year == start:
                year += 1
            day = date(year, month, int(m[2]))
        if not blocks:
            continue
        if day is None:
            raise ProtectionError(f"{start}: a trade without a day")
        sides = [named(b[1])[:1] for b in blocks]
        if not all(sides):
            raise ProtectionError(f"{start}: unknown team in {[b[1] for b in blocks]}")
        teams = [s[0] for s in sides]
        for i, block in enumerate(blocks):
            stop = blocks[i + 1].start() if i + 1 < len(blocks) else len(row)
            for line in re.findall(r"^\s*\*+(.*)$", row[block.end() : stop], re.MULTILINE):
                yield from pick(line, day, teams[i], [t for t in teams if t != teams[i]])


def pick(line: str, day: date, to: int, others: Sequence[int]) -> Iterator[dict[str, Any]]:
    text, notes = drafts.split_notes(line)
    text, note = drafts.plain(text), " ".join(drafts.plain(n) for n in notes)
    year = YEAR.search(text)
    if not FIRST.search(text) or not year or "rights to" in text.lower():
        return
    source = re.search(r"\(\s*(?:via|from)\s+(?:the )?([^)]*)\)", text)
    body = text[: source.start()] if source else text
    giver = (named(source[1]) if source else [])[:1] or (others if len(others) == 1 else [])
    own = named(body)
    said = f"{body} {note}"
    yield {
        "day": day, "draft": int(year[1]), "to_team_id": to,
        "from_team_id": giver[0] if giver else None,
        # A pick without a team's name is taken for the giver's own
        "own_team_id": own[0] if len(own) == 1 else giver[0] if giver and not own else None,
        "own_named": len(own) == 1, "swap": bool(SWAP.search(body)),
        "protected": bool(PROTECTED.search(said)) or protected_through(said) is not None,
        "protected_through": protected_through(said), "years": owed_in(int(year[1]), note),
        "text": body.strip(), "note": note,
    }  # fmt: skip


def spring(rows: Sequence[Mapping[str, Any]], ledger: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:  # noqa: E501  # fmt: skip
    """For each team and draft: the last trade of its own pick before March 1, and its protection."""
    kept = {(r["draft"], r["own_team_id"]): r["holder_team_id"] == r["own_team_id"] for r in ledger}
    out = []
    for draft in range(min(drafts.DRAFTS), LAST_DRAFT + 1):
        for team in sorted(set(drafts.TEAMS.values())):
            state: Mapping[str, Any] | None = None
            for r in sorted(rows, key=lambda r: r["day"]):
                if r["own_team_id"] != team or r["swap"] or r["day"] >= date(draft, 3, 1):
                    continue
                if r["draft"] > draft or r["day"] < date(draft - 8, 1, 1):
                    continue
                if r["to_team_id"] == team and state and r["draft"] >= state["draft"]:
                    state = None  # it came back, and with it what it could roll over to
                    continue
                rolled = r["draft"] < draft and r["protected"] and draft <= max(r["years"])
                if r["draft"] != draft and not (
                    rolled and all(kept.get((y, team), True) for y in range(r["draft"], draft))
                ):
                    continue
                if r["to_team_id"] != team and (r["from_team_id"] == team or state is None):
                    state = r  # later trades between others change nothing for its own team
            out.append({
                "draft": draft, "team_id": team, "traded": state is not None,
                "protected": bool(state and state["protected"] and not (
                    state["draft"] < draft and re.search(rf"unprotected[^.;]*\b{draft}\b", state["note"])
                )),
                "rolled_over": bool(state and state["draft"] < draft),
                # Later years often have other ranges, which are only in the note
                "protected_through": state["protected_through"] if state and state["draft"] == draft else None,
                "note": state["note"] if state else "",
                "since": state["day"] if state else None,
                "kept_in_the_end": kept.get((draft, team)),
            })  # fmt: skip
    return out


def build(raw: Path, ledger: Path, out: Path) -> dict[str, Any]:
    manifest = json.loads((raw / "manifest.json").read_text())
    if sha256_file(raw / "pages.json") != manifest["sha256"]:
        raise ProtectionError("the saved pages changed")
    rows: list[dict[str, Any]] = []
    revisions = {}
    for page in json.loads((raw / "pages.json").read_text()):
        if m := re.match(r"List of (\d{4})", page["title"]):
            revisions[m[1]] = page["revisions"][0]["revid"]
            rows += trades(int(m[1]), page["revisions"][0]["slots"]["main"]["content"])
    states = spring(rows, pq.read_table(ledger).to_pylist())
    out.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows), out / "trades.parquet")
    pq.write_table(pa.Table.from_pylist(states), out / "spring.parquet")
    old = [s for s in states if s["kept_in_the_end"] is not None]
    made = {
        "version": VERSION, "license": "CC BY-SA 4.0", "built_at": utc_now(), "revisions": revisions,
        "picks": len(rows), "protected": sum(r["protected"] for r in rows),
        "with_range": sum(r["protected_through"] is not None for r in rows),
        "without_own_team": sum(r["own_team_id"] is None for r in rows),
        "by_state": {f"{k[0]}, {k[1]}": n for k, n in Counter(
            ("protected" if s["protected"] else "traded" if s["traded"] else "own", "kept" if s["kept_in_the_end"] else "left")
            for s in old).items()},
        "outputs": {n: sha256_file(out / n) for n in ("trades.parquet", "spring.parquet")},
    }  # fmt: skip
    write_json(out / "manifest.json", made)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("raw", "drafts", "out"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    print(json.dumps(build(a.raw, a.drafts, a.out), indent=1))


if __name__ == "__main__":
    main()
