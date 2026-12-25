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

VERSION = "pick-protections-939-v3"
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
PROTECTED = re.compile(r"\bprotect", re.IGNORECASE)  # not "unprotected"
TOP = re.compile(r"\btop[- ](\w+)[- ]protected", re.IGNORECASE)
LOTTERY = re.compile(r"\blottery[- ]protected", re.IGNORECASE)
SPAN = re.compile(r"\b(\d{1,2})\s*[-–]\s*(\d{1,2})\b")
#: The pick of whichever of several teams, so nobody's own
POOL = re.compile(
    r"favou?rable|\b(?:better|worse|best|worst) of\b|whichever pick|whatever \w+ ha", re.I
)
SECOND = re.compile(r"(?:second|2nd)[- ]round", re.IGNORECASE)
FREE_NOW = re.compile(r"\bunprotected|\bunconditional", re.IGNORECASE)
SAME = re.compile(r"\b(?:same|roll\w*|through)\b", re.IGNORECASE)
#: Years that tell what happened or when something else may, not when this pick is owed
ASIDE = re.compile(
    r"\btrade[ds]?\b|\bconveyed\w* (?:by|in)\b|\b(?:receives?|received|conveyed) the pick by\b|\bfell\b"
    r"|\brolled over\b|\buntil at least\b|\bat least \d|\bretained\b|\bby 20\d\d",
    re.IGNORECASE,
)
WORDS = {"three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "ten": 10, "fourteen": 14}  # fmt: skip
LAST = 30
FREE = (1, LAST)
#: The picks that go to the other team in one draft, or None for a protection of unknown range
Range = tuple[int, int] | None

#: Lines without a year whose note gives the drafts, read by hand: day, giver and owner, receiver, terms.
#: Dallas owed New York a pick two years after Atlanta's (sent in 2019), and a second two years later.
BY_HAND: tuple[tuple[date, str, str, dict[int, Range]], ...] = (
    (date(2013, 1, 22), "MEM", "CLE", {2015: (6, 14), 2017: (6, 30), 2018: (6, 30)}),
    (date(2019, 1, 31), "DAL", "NYK", {2021: FREE}),
    (date(2019, 1, 31), "DAL", "NYK", dict.fromkeys((2023, 2024, 2025), (11, 30))),
)


class ProtectionError(ValueError):
    """A page that does not read as expected."""


def goes(text: str) -> Range:
    """The picks for which the pick changes hands, if the text gives them."""
    if m := SPAN.search(text):
        low, high = int(m[1]), int(m[2])
        # "will receive the pick if it is No. 1-7", against "protected 1-7"
        given = re.search(r"\breceive\b.*\bif\b", text[: m.start()], re.IGNORECASE)
        return (low, high) if low > 1 or given else (high + 1, LAST)
    if m := TOP.search(text):
        kept = int(m[1]) if m[1].isdigit() else WORDS.get(m[1].lower())
        return (kept + 1, LAST) if kept else None
    return (15, LAST) if LOTTERY.search(text) and "convey" not in text else None


def terms(draft: int, own: int | None, body: str, note: str) -> dict[int, Range]:
    """For each draft in which the pick may go: for which picks it does. ``FREE`` is without protection."""
    out: dict[int, Range] = {}
    if (span := goes(body)) is not None:
        out[draft] = span
    note = re.sub(r"\b(20\d\d)[-–](20\d\d)", r"\1 through \2", note)
    listed = re.compile(r"\b(20\d\d)(?:,? (?:or|and)|,) (?=20\d\d\b)")
    note = listed.sub(r"\1 & ", note)
    now, last = draft, out.get(draft)
    for sentence in re.split(r"(?<!\bNo)(?<!\bNos)(?<!\bL\.A)(?<!\bL)\.(?:\s|$)|;", note):
        for part in re.split(
            r",|\b(?:else|otherwise|then|or)\b|\band (?=if|become|20\d\d \()", sentence
        ):
            if SECOND.search(part):
                break  # what the other team gets instead, and all that follows
            span = goes(part)
            if span is None and ASIDE.search(part) and "will roll over" not in part:
                continue
            whose = re.search(r"((?:[A-Z][\w.]+ ?){1,3})(?:'s|')\s+(?:own )?20\d\d", part)
            if whose and (other := named(whose[1])[-1:]) and own not in (None, *other):
                break  # another team's pick instead
            years = [int(y) for y in YEAR.findall(part) if draft <= int(y) <= draft + 7]
            if m := re.search(r"\bthrough (20\d\d)", part):
                begin = years[0] if len(years) > 1 else now + 1 if now in out else now
                years = list(range(begin, int(m[1]) + 1))
            elif re.search(r"\bsame protection for three years", part):
                years = [now + 1, now + 2]
            if span is not None and not years:
                if now not in out:
                    years = [now]
                elif re.search(r"\b(?:second|third)\b", part):
                    years = [now + 1]
            for y in years:
                if span is not None:
                    out[y] = span
                elif FREE_NOW.search(part):
                    out[y] = FREE
                elif y not in out and y != draft:
                    out[y] = last if SAME.search(part) else FREE
                now = y
            last = span or last
    if draft not in out:
        out[draft] = None if PROTECTED.search(body) else FREE
    return dict(sorted(out.items()))


def named(text: str) -> list[int]:
    """The teams a text names, by code or by city."""
    found = [(m.start(), CODES[m[1]]) for m in CODE.finditer(text)]
    found += [(m.start(), drafts.TEAMS[m[1]]) for m in CITY.finditer(text)]
    found += [
        (m.start(), CODES["LA" + m[1]])
        for m in re.finditer(r"\b(?<!Los Angeles )(L|C)(?:akers|lippers)\b", text)
    ]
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
    text = drafts.plain(text)
    note = re.sub(
        r"^\{\{refn\s*(?:\|\s*(?:group|name)=[^|]*)*\|",
        "",
        " ".join(drafts.plain(n) for n in notes),
    )
    year = YEAR.search(text)
    if (
        not FIRST.search(text)
        or not year
        or re.match(r"\s*cash\b|.*rights to", text, re.IGNORECASE)
    ):
        return
    source = re.search(r"\(\s*(?:via|from)\s+(?:the )?([^)]*)\)", text, re.IGNORECASE)
    body = text[: source.start()] if source else text
    giver = (named(source[1]) if source else [])[:1] or (list(others) if len(others) == 1 else [])
    if source and not giver and source[1].strip() == "Los Angeles":
        both = [t for t in others if t in (CODES["LAL"], CODES["LAC"])]
        giver = both if len(both) == 1 else []
    own = named(body)
    pool = len(own) > 1 or (not own and bool(POOL.search(note)))
    # A pick without a team's name is taken for the giver's own
    team = None if pool else own[0] if own else giver[0] if giver else None
    first, was = int(year[1]), int(year[1])
    if m := re.search(r"\bdeferred to (20\d\d)", body):
        first = int(m[1])
    removed = bool(re.search(r"\bremoval of protection", body, re.IGNORECASE))
    swap = bool(SWAP.search(body))
    if pool or swap:
        due: dict[int, Range] = {}
    elif removed:
        due = {first: FREE}
    else:
        due = terms(first, team, re.sub(r"\bdeferred.*", "", body), note)
    yield {
        "day": day, "to_team_id": to, "from_team_id": giver[0] if giver else None,
        "own_team_id": team, "own_named": len(own) == 1, "pool": pool, "swap": swap,
        "changes_draft": was if removed or first != was else None,
        **owed(first, due), "text": body.strip(), "note": note,
    }  # fmt: skip


def owed(draft: int, due: Mapping[int, Range]) -> dict[str, Any]:
    span = due.get(draft)
    return {
        "draft": draft, "terms": json.dumps(due), "protected": bool(due) and span != FREE,
        "protected_through": span[0] - 1 if span and span[1] == LAST and span != FREE else None,
    }  # fmt: skip


def by_hand() -> Iterator[dict[str, Any]]:
    for day, own, to, due in BY_HAND:
        yield {
            "day": day, "to_team_id": CODES[to], "from_team_id": CODES[own], "own_team_id": CODES[own],
            "own_named": True, "pool": False, "swap": False, "changes_draft": None,
            **owed(min(due), due), "text": "read by hand", "note": "",
        }  # fmt: skip


def spring(rows: Sequence[Mapping[str, Any]], ledger: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:  # noqa: E501  # fmt: skip
    """For each team and draft: the last trade of its own pick before March 1, and its protection."""
    kept = {(r["draft"], r["own_team_id"]): r["holder_team_id"] == r["own_team_id"] for r in ledger}
    own: dict[int, list[tuple[Mapping[str, Any], dict[int, Range]]]] = {}
    for r in sorted(rows, key=lambda r: r["day"]):
        if r["own_team_id"] is not None and not r["swap"]:
            due = {int(y): tuple(v) if v else None for y, v in json.loads(r["terms"]).items()}
            own.setdefault(r["own_team_id"], []).append((r, due))
    out = []
    for draft in range(min(drafts.DRAFTS), LAST_DRAFT + 1):
        for team in sorted(set(drafts.TEAMS.values())):
            state: tuple[Mapping[str, Any], Range] | None = None
            for r, due in own.get(team, []):
                if r["day"] >= date(draft, 3, 1) or r["day"] < date(draft - 8, 1, 1):
                    continue
                changed = r["changes_draft"] is not None and r["changes_draft"] <= draft
                if r["draft"] > draft and not changed:
                    continue
                if r["to_team_id"] == team and not changed:
                    if state and r["draft"] >= state[0]["draft"]:
                        state = None  # it came back, and with it what it could roll over to
                    continue
                # A later year counts only if the team kept its pick in every earlier one
                owed = draft in due and all(kept.get((y, team), True) for y in due if y < draft)
                if changed:
                    state = (r, due[draft]) if owed else None
                elif owed and (r["from_team_id"] == team or state is None):
                    state = (
                        r,
                        due[draft],
                    )  # later trades between others change nothing for its own team
            r, span = state or ({}, FREE)
            out.append({
                "draft": draft, "team_id": team, "traded": state is not None,
                "protected": span != FREE, "rolled_over": bool(state) and r["draft"] < draft,
                "goes_from": span[0] if state and span else None, "goes_to": span[1] if state and span else None,
                "note": r.get("note", ""), "since": r.get("day"),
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
    rows = sorted([*rows, *by_hand()], key=lambda r: r["day"])
    states = spring(rows, pq.read_table(ledger).to_pylist())
    out.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist(rows), out / "trades.parquet")
    pq.write_table(pa.Table.from_pylist(states), out / "spring.parquet")
    old = [s for s in states if s["kept_in_the_end"] is not None]
    made = {
        "version": VERSION, "license": "CC BY-SA 4.0", "built_at": utc_now(), "revisions": revisions,
        "picks": len(rows), "swaps": sum(r["swap"] for r in rows), "protected": sum(r["protected"] for r in rows),
        "with_range": sum(r["protected"] and json.loads(r["terms"])[str(r["draft"])] is not None for r in rows),
        "of_a_pool": sum(r["pool"] for r in rows),
        "without_own_team": sum(r["own_team_id"] is None and not r["pool"] for r in rows),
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
