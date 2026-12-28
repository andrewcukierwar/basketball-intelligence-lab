"""What was known about a team's players at a given moment (#1002).

Every source is turned into ``Bulletin`` records: one team, one game, one kind of news. A bulletin
is the source's whole statement, so a later one replaces the earlier one completely. A player who
is no longer on it has been taken off.

``known`` answers what could be used at a cutoff. It keeps five answers apart that are easily
mixed up: ``missing`` (nobody said anything), ``pending`` (the team had not reported yet),
``empty`` (the source said there is nobody), ``withdrawn`` and ``listed``. Only ``empty`` may be read
as nobody being out.

**Clock.** By default a bulletin counts only if this project had saved it before the cutoff. A
published time alone proves nothing about when it could be had. It is allowed by ``proof="published"``
for studies of old seasons, and the answer then says so.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

Kind = Literal["status", "fives", "inactive", "minutes"]
State = Literal["listed", "empty", "pending", "withdrawn"]
Proof = Literal["captured", "published"]

# The lower number wins. A lower-ranked source is still shown when it says something else.
RANK = {"official": 0, "team": 1, "reporter": 2, "inferred": 3}
STATUSES = frozenset({"out", "doubtful", "questionable", "probable", "available"})


@dataclass(frozen=True, order=True)
class Entry:
    """One player on a bulletin. ``player_id`` is None if the printed name fits nobody or several."""

    name: str
    player_id: int | None = None
    value: str = ""
    reason: str = ""
    cap: float | None = None  # minutes, only if the source states the number


@dataclass(frozen=True)
class Bulletin:
    game_id: str
    team_id: int
    kind: Kind
    state: State
    source: str
    rank: str
    published_at: datetime | None
    captured_at: datetime | None
    entries: tuple[Entry, ...] = ()
    sha256: str = ""

    def __post_init__(self) -> None:
        for at in (self.published_at, self.captured_at):
            if at is not None and at.utcoffset() is None:
                raise ValueError("a clock has no time zone")
        if self.published_at is None and self.captured_at is None:
            raise ValueError("a bulletin without any clock cannot be used")
        if self.published_at and self.captured_at and self.captured_at < self.published_at:
            raise ValueError("captured before it was published")
        if self.rank not in RANK:
            raise ValueError(f"unknown rank {self.rank!r}")
        if (self.state == "listed") != bool(self.entries):
            raise ValueError(f"{self.state} with {len(self.entries)} players")
        ids = [e.player_id for e in self.entries if e.player_id is not None]
        if len(ids) != len(set(ids)):
            raise ValueError("a player is listed twice")
        if (
            self.kind == "fives"
            and self.entries
            and not (len(self.entries) == len({e.name for e in self.entries}) == 5)
        ):
            raise ValueError("a five must name five players")
        for e in self.entries:
            if self.kind == "status" and e.value not in STATUSES:
                raise ValueError(f"unknown status {e.value!r}")
            if e.cap is not None and (
                self.kind != "minutes" or self.rank == "inferred" or not 0 <= e.cap <= 48
            ):
                raise ValueError("a minutes cap must be a number that the source states")


@dataclass(frozen=True)
class Known:
    """The answer at a cutoff. ``state`` may also be ``missing`` or ``conflict``."""

    state: str
    bulletin: Bulletin | None = None
    proof: Proof = "captured"
    others: tuple[Bulletin, ...] = ()  # the newest word of each other source, if it differs

    @property
    def entries(self) -> tuple[Entry, ...]:
        return self.bulletin.entries if self.bulletin else ()

    @property
    def unresolved(self) -> tuple[str, ...]:
        return tuple(e.name for e in self.entries if e.player_id is None)


def _clock(b: Bulletin, proof: Proof) -> datetime | None:
    return b.captured_at if proof == "captured" else b.published_at


def known(
    news: Iterable[Bulletin],
    game_id: str,
    team_id: int,
    kind: Kind,
    cutoff: datetime,
    proof: Proof = "captured",
) -> Known:
    """The best word before ``cutoff``.

    First each source is reduced to its newest bulletin. A source that took its word back then drops
    out, unless nobody else speaks. Of the others the highest rank wins, then the latest publication.
    A bulletin without a published time is ordered by the time it was saved.
    Different bulletins of equal rank and publication time are a ``conflict`` and name nobody.
    """
    if cutoff.utcoffset() is None:
        raise ValueError("the cutoff has no time zone")
    by_source: dict[tuple[str, str], list[Bulletin]] = {}
    for b in news:
        at = _clock(b, proof)
        if (b.game_id, b.team_id, b.kind) == (game_id, team_id, kind) and at and at < cutoff:
            by_source.setdefault((b.source, b.rank), []).append(b)
    if not by_source:
        return Known("missing", proof=proof)

    def said_at(b: Bulletin) -> datetime:
        at = b.published_at or _clock(b, proof)
        assert at is not None
        return at

    latest: list[Bulletin] = []
    for source in sorted(by_source):
        held = by_source[source]
        last = max((said_at(b), _clock(b, proof) or said_at(b)) for b in held)
        latest += [b for b in held if (said_at(b), _clock(b, proof) or said_at(b)) == last]
    standing = [b for b in latest if b.state != "withdrawn"] or latest
    best = min(RANK[b.rank] for b in standing)
    top = [b for b in standing if RANK[b.rank] == best]
    newest = max(said_at(b) for b in top)
    top = sorted((b for b in top if said_at(b) == newest), key=lambda b: (b.source, b.sha256))
    if len({_content(b) for b in top}) > 1:
        return Known("conflict", proof=proof, others=tuple(top))
    others = tuple(b for b in latest if _content(b) != _content(top[0]))
    return Known(top[0].state, top[0], proof, others)


def _content(b: Bulletin) -> tuple[str, tuple[tuple[str, str, float], ...]]:
    """What a bulletin says, whatever its source, wording and order."""
    who = (
        (str(e.player_id or e.name), e.value, -1.0 if e.cap is None else e.cap) for e in b.entries
    )
    return b.state, tuple(sorted(who))


def changes(before: Known, after: Known) -> dict[str, tuple[str, str]]:
    """Players whose word changed between two cutoffs. ``-`` means not on the list.

    Both answers must be lists. A missing or pending one does not say that anybody was taken off.
    """
    for answer in (before, after):
        if answer.state not in ("listed", "empty"):
            raise ValueError(f"no list to compare: {answer.state}")
    was, now = (
        {str(e.player_id or e.name): e.value or "listed" for e in k.entries}
        for k in (before, after)
    )
    return {
        p: (was.get(p, "-"), now.get(p, "-"))
        for p in sorted(was.keys() | now.keys())
        if was.get(p, "-") != now.get(p, "-")
    }


def withdraw(b: Bulletin, published_at: datetime | None, captured_at: datetime | None) -> Bulletin:
    """The same source takes a bulletin back."""
    return replace(
        b, state="withdrawn", entries=(), published_at=published_at, captured_at=captured_at
    )
