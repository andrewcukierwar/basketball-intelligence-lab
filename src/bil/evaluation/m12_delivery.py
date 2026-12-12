"""Offline simultaneous minutes issuance and independent admission reader (#540)."""

from __future__ import annotations

import json
import math
import re
import warnings
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from bil.data.m12_pregame_snapshot import GameInputSnapshot
from bil.evaluation.m12_witness import digest, encode, open_receipt
from bil.models.availability_minutes import GameForecast, Pregame

ARMS = ("rolling", "proportional", "fixture")
VERSION = "m12-offline-delivery-v1"


def _stamp(t: datetime) -> str:
    if t.utcoffset() is None:
        raise ValueError("naive clock")
    return t.astimezone(UTC).isoformat()


def _pin(s: str | None) -> str:
    if s is None or not re.fullmatch("[0-9a-f]{64}", s):
        raise ValueError("invalid digest")
    return s


def origin(game: Pregame) -> datetime:
    _stamp(game.scheduled_tip)
    return game.scheduled_tip.astimezone(UTC) - timedelta(minutes=30)


def _schedule(game: Pregame) -> dict[str, Any]:
    if (
        not re.fullmatch("002[0-9]{7}", game.game_id)
        or not game.home_id
        or not game.away_id
        or game.home_id == game.away_id
    ):
        raise ValueError("invalid scheduled game")
    _pin(game.schedule_sha256)
    return {
        **asdict(game),
        "scheduled_tip": _stamp(game.scheduled_tip),
        "schedule_available_at": _stamp(game.schedule_available_at),
    }


@dataclass(frozen=True)
class Registration:
    games: tuple[Pregame, ...]
    # Digest of each arm's implementation AND configuration.
    models: Mapping[str, str]

    def payload(self) -> bytes:
        if (
            not self.games
            or len({g.game_id for g in self.games}) != len(self.games)
            or set(self.models) != set(ARMS)
        ):
            raise ValueError("invalid enrollment")
        return encode(
            {
                "version": VERSION,
                "models": {a: _pin(self.models[a]) for a in ARMS},
                "games": [_schedule(g) for g in sorted(self.games, key=lambda g: g.game_id)],
            }
        )


def input_pin(game: Pregame, snapshot: GameInputSnapshot, forecast: GameForecast) -> str:
    """Require strictly witnessed inputs and matching parents in the #170 control path."""
    if (
        not snapshot.strict_usable
        or snapshot.evidence_tier != "strict"
        or not forecast.box_sha256
        or not forecast.roster_sha256
        or not game.game_id == forecast.game_id == snapshot.game_id
        or not origin(game) == forecast.origin == snapshot.origin
        or game.scheduled_tip != snapshot.scheduled_tip
        or game.schedule_available_at != snapshot.schedule_available_at
        or not game.schedule_sha256 == forecast.schedule_sha256 == snapshot.schedule_sha256
        or set(forecast.roster_sha256) != set(snapshot.roster_sha256s)
        or not set(forecast.teams)
        == {t.team_id for t in snapshot.teams}
        == {game.home_id, game.away_id}
        or len(snapshot.teams) != 2
        or any(
            not t.strict_usable
            or t.report_pdf_sha256 != forecast.pdf_sha256
            or t.report_crosswalk_sha256 != forecast.crosswalk_sha256
            or forecast.teams[t.team_id].coverage != "availability"
            for t in snapshot.teams
        )
    ):
        raise ValueError("partial or inconsistent parents")
    for pin in (
        *forecast.box_sha256,
        *forecast.roster_sha256,
        forecast.pdf_sha256,
        forecast.crosswalk_sha256,
    ):
        _pin(pin)
    return digest(
        encode(
            {
                "snapshot": json.loads(json.dumps(asdict(snapshot), default=_stamp)),
                "box": forecast.box_sha256,
            }
        )
    )


def _context(game: Pregame, denominator: bytes, inputs: str, generated: datetime) -> dict[str, Any]:
    return {
        "version": VERSION,
        "denominator": digest(denominator),
        "schedule": _schedule(game),
        "origin": _stamp(origin(game)),
        "generated": _stamp(generated),
        "inputs": _pin(inputs),
    }


def _identifier(context: dict[str, Any], arm: str, model: str, minutes: object) -> str:
    return digest(encode([context, arm, _pin(model), minutes]))


def make_bundle(
    registration: Registration,
    denominator: bytes,
    game: Pregame,
    snapshot: GameInputSnapshot,
    forecast: GameForecast,
    fixture: Mapping[str, Mapping[int, float]],
) -> bytes:
    """A single receipt commits to every arm and its ID, with one common completion time."""
    context = _context(
        game, denominator, input_pin(game, snapshot, forecast), forecast.generated_at
    )
    predictions = {
        "rolling": {k: t.baseline for k, t in forecast.teams.items()},
        "proportional": {k: t.candidate for k, t in forecast.teams.items()},
        "fixture": fixture,
    }
    arms = {}
    for arm, rows in predictions.items():
        model = registration.models[arm]
        minutes = {team: {str(p): v for p, v in row.items()} for team, row in rows.items()}
        arms[arm] = {
            "id": _identifier(context, arm, model, minutes),
            "model": model,
            "minutes": minutes,
        }
    return encode({"context": context, "arms": arms})


@dataclass(frozen=True)
class Evidence:
    """From the grading side. Never infer these values from the submitted receipt."""

    latest: Pregame
    inputs: str
    actual_tip: datetime | None


@dataclass(frozen=True)
class Disposition:
    reason: str
    slack_seconds: float | None = None


def _verify_arms(
    body: dict[str, Any], game: Pregame, registration: Registration, context: dict[str, Any]
) -> bool:
    arms = body["arms"]
    if (
        set(body) != {"context", "arms"}
        or encode(body["context"]) != encode(context)
        or not isinstance(arms, dict)
        or set(arms) != set(ARMS)
    ):
        return False
    for arm in ARMS:
        row = arms[arm]
        minutes = row["minutes"]
        model = registration.models[arm]
        if (
            set(row) != {"id", "model", "minutes"}
            or row["model"] != model
            or row["id"] != _identifier(context, arm, model, minutes)
            or not isinstance(minutes, dict)
            or set(minutes) != {game.home_id, game.away_id}
        ):
            return False
        seen: set[str] = set()
        for team in minutes.values():
            if (
                not isinstance(team, dict)
                or seen.intersection(team)
                or any(
                    not re.fullmatch("[1-9][0-9]*", p)
                    or type(v) not in (int, float)
                    or not 0 <= v <= 48
                    for p, v in team.items()
                )
                or abs(math.fsum(team.values()) - 240) > 1e-6
            ):
                return False
            seen.update(team)
    return True


def _read_one(
    public: bytes,
    registration: Registration,
    denominator: bytes,
    original: Pregame,
    evidence: Evidence,
    raw: bytes,
    registered_at: datetime,
) -> Disposition:
    game = evidence.latest
    start = origin(game)
    if game != original and (
        game.game_id != original.game_id
        or (game.home_id, game.away_id) != (original.home_id, original.away_id)
        or game.schedule_sha256 == original.schedule_sha256
        or not original.schedule_available_at
        < game.schedule_available_at
        <= min(start, origin(original))
        or registered_at >= start
    ):
        return Disposition("invalid_correction")
    frozen, body = open_receipt(public, original.game_id, raw)
    generated = datetime.fromisoformat(body["context"]["generated"])
    context = _context(game, denominator, evidence.inputs, generated)
    if not _verify_arms(body, game, registration, context):
        return Disposition("invalid_bundle")
    slack = (start + timedelta(minutes=5) - frozen).total_seconds()
    if not start <= generated <= frozen:
        return Disposition("clock_order", slack)
    if slack < 0:
        return Disposition("late", slack)
    if evidence.actual_tip is None or evidence.actual_tip.utcoffset() is None:
        return Disposition("unknown_tip", slack)
    if frozen >= evidence.actual_tip:
        return Disposition("not_before_tip", slack)
    return Disposition("admitted", slack)


def read_delivery(
    public: bytes,
    registration: Registration,
    denominator: bytes | None,
    deliveries: Mapping[str, Sequence[bytes]],
    evidence: Mapping[str, Evidence],
) -> dict[str, Disposition]:
    """Always count the trusted expected schedule, including invalid or absent seals."""
    expected = registration.payload()
    extras = set(deliveries) - {g.game_id for g in registration.games}
    if extras:
        warnings.warn(f"{len(extras)} unexpected delivery keys outside registration", stacklevel=2)
    try:
        if denominator is None:
            raise ValueError("absent")
        seen, payload = open_receipt(public, "denominator", denominator)
        if encode(payload) != expected or not all(
            g.schedule_available_at <= seen < origin(g) for g in registration.games
        ):
            raise ValueError("incorrect registration")
    except ValueError:
        return {g.game_id: Disposition("invalid_denominator") for g in registration.games}
    result = {}
    for game in registration.games:
        key = game.game_id
        rows = deliveries.get(key, ())
        if len(rows) != 1:
            result[key] = Disposition("duplicate" if rows else "missing")
        elif key not in evidence:
            result[key] = Disposition("missing_evidence")
        else:
            try:
                result[key] = _read_one(
                    public, registration, denominator, game, evidence[key], rows[0], seen
                )
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                result[key] = Disposition("unverifiable")
    return result


def counts(rows: Mapping[str, Disposition]) -> dict[str, int]:
    return dict(Counter(r.reason for r in rows.values()))
