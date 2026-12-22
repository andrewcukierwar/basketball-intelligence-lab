"""Lineage contract for models that learn from earlier games' closing spreads (#784, ADR-0093).

The maintainer approved one source on December 22, 2026. ``APPROVED_SOURCES`` and
``REGISTERED_PURE`` hold what #785 registered in review, and callers cannot widen either. This
module imports only the standard library. The package never reads the evaluation-only odds stores,
and no other ``bil`` module may import it (``tests/test_market_aware_contract.py``).

Data flows one way: sealed Pure forecasts and finished games' lines come in, and labelled
market-informed output goes to this package's own root. Anything doubtful is rejected.
"""

from __future__ import annotations

import json
import math
import os
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path
from types import MappingProxyType
from typing import Any
from zoneinfo import ZoneInfo

VERSION = "market-aware-contract-v2"  # v2: a line must say it is a closing line
ET = ZoneInfo("America/New_York")
SYNTHETIC = "synthetic"
APPROVED_SOURCES: frozenset[str] = frozenset({"oddsapi_consensus"})
# SHA-256 of each reviewed Pure snapshot: v10, 2021-22 to 2025-26 (#785).
REGISTERED_PURE: frozenset[str] = frozenset(
    {"e74a21e5c4272853751b6391ea319668e6785db755dbfabf44138b4ea7745b8b"}
)
TIERS = ("witnessed", "retrospective")
CLOSING = "close"
PURE, MARKET = "pure", "market_informed"
MAX_ABS_SPREAD = 25.0
PURE_FIELDS = frozenset({"game_id", "game_date", "origin", "margin", "probability"})


class ContractError(ValueError):
    """An input breaks the contract."""


@dataclass(frozen=True)
class Game:
    """A scheduled game from the canonical schedule, never from an odds file."""

    game_id: str
    game_date: date
    tip_at: datetime
    final_at: datetime | None = None
    margin: float | None = None


@dataclass(frozen=True)
class Line:
    """One spread for one game. ``home_spread`` is negative for a home favourite.

    ``phase`` is the source's own label. Only ``close`` is usable, so opening, evening-before and
    T-30 quotes logged for other tests (#783) can never enter.
    """

    game_id: str
    home_spread: float
    source_id: str
    phase: str
    quoted_at: datetime | None
    received_at: datetime
    raw_sha256: str


@dataclass(frozen=True)
class EligibleLines:
    """Accepted lines by game, from ``eligible_lines`` only."""

    tier: str
    target_day: date
    refresh_at: datetime
    lines: Mapping[str, Line]
    rejected: Mapping[str, int]
    uncovered: int  # finished earlier games with no usable line

    @property
    def digest(self) -> str:
        rows = [
            [
                k,
                v.home_spread,
                v.source_id,
                v.phase,
                _iso(v.quoted_at),
                _iso(v.received_at),
                v.raw_sha256,
            ]
            for k, v in sorted(self.lines.items())
        ]
        head = [VERSION, self.tier, self.target_day.isoformat(), _iso(self.refresh_at)]
        return _digest([head, rows])


@dataclass(frozen=True)
class PureSnapshot:
    """Sealed pregame Pure forecasts, from ``load_pure`` only."""

    sha256: str
    rows: Mapping[str, Mapping[str, Any]]


def _utc(value: datetime | None) -> datetime | None:
    """The instant in UTC; None for a missing, naive or nonexistent local time.

    Python compares two times in one zone by wall clock, which misorders the repeated hour when
    clocks go back, so every comparison here uses UTC.
    """
    if value is None or value.utcoffset() is None:
        return None
    instant = value.astimezone(UTC)
    if instant.astimezone(value.tzinfo).replace(tzinfo=None, fold=0) != value.replace(
        tzinfo=None, fold=0
    ):
        return None
    return instant


def _iso(value: datetime | None) -> str | None:
    instant = _utc(value)
    return None if instant is None else instant.isoformat()


def _digest(value: Any) -> str:
    return sha256(_encode(value)).hexdigest()


def _encode(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _game_problem(game: Game | None, target_day: date, refresh_at: datetime) -> str | None:
    """Why a game is not finished, dated history at the refresh; None when it is."""
    if game is None:
        return "unknown_game"
    if game.game_date >= target_day:
        return "same_day_or_later"
    tip = _utc(game.tip_at)
    if tip is None or tip.astimezone(ET).date() != game.game_date:
        return "ambiguous_time"
    if game.final_at is None or game.margin is None or not math.isfinite(game.margin):
        return "not_completed"
    final, refresh = _utc(game.final_at), _utc(refresh_at)
    if final is None or refresh is None or final <= tip:
        return "ambiguous_time"
    return "not_completed" if final >= refresh else None


def _line_problem(
    line: Line, game: Game | None, target_day: date, refresh_at: datetime, tier: str
) -> str | None:
    """Why a line is not usable; None when it is."""
    if line.source_id != SYNTHETIC and line.source_id not in APPROVED_SOURCES:
        return "source_not_approved"
    if line.phase != CLOSING:
        return "not_a_closing_line"
    problem = _game_problem(game, target_day, refresh_at)
    if problem or game is None:
        return problem or "unknown_game"
    if game.game_id != line.game_id:
        return "unknown_game"
    if not math.isfinite(line.home_spread) or abs(line.home_spread) > MAX_ABS_SPREAD:
        return "invalid_value"
    tip, refresh = _utc(game.tip_at), _utc(refresh_at)
    quoted, received = _utc(line.quoted_at), _utc(line.received_at)
    if quoted is None:
        return "no_quote_clock"
    if tip is None or refresh is None or received is None or received < quoted:
        return "ambiguous_time"
    if quoted >= tip:
        return "quoted_after_tip"
    if tier == "witnessed" and received >= refresh:
        return "received_after_refresh"
    return None


def _check_refresh(games: Mapping[str, Game], target_day: date, refresh_at: datetime) -> None:
    refresh = _utc(refresh_at)
    if refresh is None or refresh.astimezone(ET).date() != target_day:
        raise ContractError("the refresh must be an unambiguous time on the target day")
    for game in games.values():
        tip = _utc(game.tip_at)
        if game.game_date == target_day and (tip is None or tip <= refresh):
            raise ContractError("the refresh must come before the target day's first tip")


def eligible_lines(
    lines: Iterable[Line],
    games: Mapping[str, Game],
    *,
    target_day: date,
    refresh_at: datetime,
    tier: str,
) -> EligibleLines:
    """Closing spreads usable for forecasts on ``target_day``, with counted rejections.

    The refresh runs on the target day in Eastern time, before that day's first tip. A line
    counts only when its game was played on an earlier Eastern date and was final before the
    refresh. ``witnessed`` also needs the line in hand before the refresh; a later revision is
    ignored and counted. ``retrospective`` accepts back-captured files, cannot detect a value the
    publisher corrected before capture, and earns no prospective credit. Two different values in
    hand for one game reject the game.
    """
    if tier not in TIERS:
        raise ContractError(f"unknown tier: {tier}")
    _check_refresh(games, target_day, refresh_at)
    rejected: Counter[str] = Counter()
    kept: dict[str, list[Line]] = {}
    for line in lines:
        reason = _line_problem(line, games.get(line.game_id), target_day, refresh_at, tier)
        if reason:
            rejected[reason] += 1
        else:
            kept.setdefault(line.game_id, []).append(line)
    out: dict[str, Line] = {}
    for game_id, found in sorted(kept.items()):
        if len({(x.home_spread, x.source_id) for x in found}) > 1:
            rejected["conflicting_revisions"] += len(found)
            continue
        out[game_id] = min(found, key=lambda x: (_iso(x.received_at) or "", x.raw_sha256))
        if len(found) > 1:
            rejected["duplicate"] += len(found) - 1
    finished = [k for k, g in games.items() if _game_problem(g, target_day, refresh_at) is None]
    return EligibleLines(
        tier,
        target_day,
        refresh_at,
        MappingProxyType(out),
        MappingProxyType(dict(rejected)),
        sum(k not in out for k in finished),
    )


def seal_pure(path: Path, rows: Sequence[Mapping[str, Any]], *, model: str) -> str:
    """Write Pure forecasts once, read-only, and return the SHA-256 that names them."""
    _check_pure(rows)
    body = {"lineage": PURE, "model": model, "rows": sorted(rows, key=lambda r: r["game_id"])}
    return _write_once(path, _encode(body))


def _check_pure(rows: Sequence[Mapping[str, Any]]) -> None:
    if any(set(r) != PURE_FIELDS for r in rows):
        raise ContractError("a Pure snapshot holds only its five forecast fields")
    if len({r["game_id"] for r in rows}) != len(rows):
        raise ContractError("duplicate game in Pure snapshot")


def load_pure(path: Path, digest: str) -> PureSnapshot:
    """Read a sealed Pure snapshot whose hash was registered in review.

    The registry is what stops relabelled market output: a label alone can be rewritten.
    """
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ContractError("Pure snapshot digest mismatch")
    body = json.loads(raw)
    if body.get("lineage") != PURE:
        raise ContractError("not a Pure snapshot")
    if digest not in REGISTERED_PURE and body.get("model") != SYNTHETIC:
        raise ContractError("Pure snapshot is not registered")
    _check_pure(body["rows"])
    rows = {r["game_id"]: MappingProxyType(r) for r in body["rows"]}
    return PureSnapshot(digest, MappingProxyType(rows))


def matured_rows(
    pure: PureSnapshot, eligible: EligibleLines, games: Mapping[str, Game]
) -> list[dict[str, Any]]:
    """Past games' Pure miss and Pure-minus-market gap, ready for a next-day model.

    Uses each game's own pregame Pure forecast, never a refit, and checks every line again.
    Games without a Pure forecast or an eligible line are left out rather than filled in.
    """
    _check_refresh(games, eligible.target_day, eligible.refresh_at)
    out = []
    for game_id, line in eligible.lines.items():
        game, row = games.get(game_id), pure.rows.get(game_id)
        problem = _line_problem(line, game, eligible.target_day, eligible.refresh_at, eligible.tier)
        if game is None or game.margin is None or line.game_id != game_id or problem:
            raise ContractError(f"line for {game_id} is not usable: {problem or 'wrong game'}")
        if row is None:
            continue
        origin, tip = _utc(datetime.fromisoformat(row["origin"])), _utc(game.tip_at)
        if origin is None or tip is None or origin >= tip:
            raise ContractError(f"Pure forecast for {game_id} was not made before tip")
        if row["game_id"] != game_id or row["game_date"] != game.game_date.isoformat():
            raise ContractError(f"Pure forecast for {game_id} describes another game")
        out.append(
            {
                "game_id": game_id,
                "game_date": game.game_date.isoformat(),
                "pure_error": game.margin - row["margin"],
                "market_error": game.margin + line.home_spread,
                "pure_minus_market": row["margin"] + line.home_spread,
            }
        )
    return sorted(out, key=lambda r: (r["game_date"], r["game_id"]))


def cache_key(
    eligible: EligibleLines,
    pure: PureSnapshot,
    training: Sequence[Mapping[str, Any]],
    code_sha256: str,
) -> str:
    """Changes with the cutoff, tier, lines, Pure snapshot, past results or code."""
    rows = [dict(r) for r in training]
    return _digest([VERSION, eligible.digest, pure.sha256, _digest(rows), code_sha256])


def write_output(
    root: Path,
    name: str,
    rows: Sequence[Mapping[str, Any]],
    *,
    eligible: EligibleLines,
    pure: PureSnapshot,
    games: Mapping[str, Game],
    code_sha256: str,
) -> tuple[Path, str]:
    """Write market-informed forecasts under ``root`` with their full audit trail."""
    if root.name != "market-aware":
        raise ContractError("output belongs under a market-aware root")
    path = root / name
    if path.resolve().parent != root.resolve():
        raise ContractError("output must sit directly under the market-aware root")
    training = matured_rows(pure, eligible, games)
    body = {
        "lineage": MARKET,
        "contract": VERSION,
        "tier": eligible.tier,
        "prospective_claim": False,
        "target_day": eligible.target_day.isoformat(),
        "refresh_at": _iso(eligible.refresh_at),
        "lines_sha256": eligible.digest,
        "lines_eligible": len(eligible.lines),
        "games_trained_on": len(training),
        "finished_games_without_a_line": eligible.uncovered,
        "lines_rejected": dict(sorted(eligible.rejected.items())),
        "sources": sorted({v.source_id for v in eligible.lines.values()}),
        "pure_sha256": pure.sha256,
        "training_sha256": _digest(training),
        "code_sha256": code_sha256,
        "cache_key": cache_key(eligible, pure, training, code_sha256),
        "rows": [dict(r) for r in rows],
    }
    return path, _write_once(path, _encode(body))


def _write_once(path: Path, payload: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
    with os.fdopen(handle, "wb") as out:
        out.write(payload)
        out.flush()
        os.fsync(out.fileno())
    return sha256(payload).hexdigest()
