"""Synthetic offline rehearsal only. No live inputs, shared storage or installation."""

from __future__ import annotations

import json
import resource
import sys
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from bil.data import availability_report, m12_pregame_snapshot
from bil.data.availability_report import PlayerStatus, Report, TeamSubmission
from bil.data.m12_pregame_snapshot import (
    GameInputSnapshot,
    RosterInput,
    ScheduleRevision,
    build_game_snapshot,
)
from bil.evaluation import m12_delivery
from bil.evaluation.m12_delivery import (
    ARMS,
    Evidence,
    Registration,
    counts,
    input_pin,
    make_bundle,
    origin,
    read_delivery,
)
from bil.evaluation.m12_witness import digest, encode, initialize, recover, submit
from bil.features import box
from bil.features.box import Appearance
from bil.models import availability_minutes as controls
from bil.models.availability_minutes import (
    EASTERN,
    BoxGameCapture,
    GameForecast,
    Member,
    Pregame,
    ReportParent,
    RosterSnapshot,
    box_at,
    forecast_minutes,
    roster_at,
)


def slate(start: datetime, size: int = 15) -> Registration:
    games = tuple(
        Pregame(
            2026,
            f"0022600{i:03d}",
            "AAA@BBB",
            start + timedelta(minutes=30),
            start - timedelta(days=1),
            digest(encode(["schedule", i, start.isoformat()])),
            str(i * 2 + 1),
            str(i * 2 + 2),
            "Home",
            "Away",
        )
        for i in range(size)
    )
    pins = [
        digest(Path(path).read_bytes())
        for path in (
            controls.__file__,
            __file__,
            m12_delivery.__file__,
            m12_pregame_snapshot.__file__,
            availability_report.__file__,
            box.__file__,
        )
    ]
    return Registration(games, {a: digest(encode([a, pins, "strict", 1])) for a in ARMS})


def controls_for(game: Pregame, *, partial: bool = False) -> tuple[GameInputSnapshot, GameForecast]:
    """Two eight-player rosters with equal roles. The first home player is out."""
    start = origin(game)
    yesterday = start.astimezone(EASTERN).date() - timedelta(days=1)
    teams = (game.home_id, game.away_id)
    members = tuple(
        Member(int(t) * 100 + i, t, f"Player{i}, Test") for t in teams for i in range(8)
    )

    def pin(tag: str) -> str:
        return digest(encode(["synthetic", game.game_id, tag]))

    census = RosterSnapshot(
        start - timedelta(days=3),
        start - timedelta(days=2),
        pin("roster"),
        frozenset(teams),
        members,
    )
    previous = "0022601" + game.game_id[-3:]
    rows = tuple(
        Appearance.from_record(
            {
                "game_id": previous,
                "team_id": m.team_id,
                "player_id": m.player_id,
                "opp_team_id": teams[int(m.team_id == teams[0])],
                "game_date": yesterday.isoformat(),
                "min": 30,
            }
        )
        for m in members
    )
    capture = BoxGameCapture(game.season, previous, start - timedelta(hours=12), pin("box"), rows)
    day = game.scheduled_tip.astimezone(EASTERN).date()
    home = TeamSubmission(
        day,
        game.matchup,
        "Home",
        "reported",
        (PlayerStatus(members[0].report_name, "out", 1, 21),),
        (),
    )
    away = TeamSubmission(day, game.matchup, "Away", "no_injuries", (), ())
    old = start - timedelta(hours=1)
    report = Report(
        pin("partial" if partial else "report"), old, old, (home,) if partial else (home, away)
    )
    parents = [ReportParent(report, game.game_id, game.schedule_sha256, pin("crosswalk"))]
    revision = ScheduleRevision(
        game.game_id,
        game.season,
        game.matchup,
        game.scheduled_tip,
        game.schedule_available_at,
        game.schedule_sha256,
        *teams,
        game.home_report_name,
        game.away_report_name,
    )
    snapshot = build_game_snapshot(
        revisions=[revision],
        roster_inputs=[
            RosterInput(census, "local_receipt", census.effective_at, census.available_at)
        ],
        roster_events=[],
        reports=parents,
    )
    forecast = forecast_minutes(
        game, roster_at(census, [], start), box_at([capture], start), parents, start
    )
    return snapshot, forecast


def candidate(forecast: GameForecast) -> dict[str, dict[int, float]]:
    """Deliberately different fixture only. Shift one minute between two available players."""
    result = {}
    for name, team in forecast.teams.items():
        row = dict(team.candidate)
        a, b = sorted(p for p, v in row.items() if v >= 1)[:2]
        row[a] -= 1
        row[b] += 1
        result[name] = row
    return result


def rehearse(root: Path) -> dict[str, Any]:
    public = initialize(root)
    start = datetime.now(UTC) + timedelta(seconds=2)
    plan = slate(start)
    denominator = submit(root, "denominator", plan.payload())
    time.sleep(max(0, (start - datetime.now(UTC)).total_seconds()))
    deliveries = {}
    evidence = {}
    payloads = {}
    for game in plan.games:
        snapshot, projection = controls_for(game)
        fixture = candidate(projection)
        projection = replace(projection, generated_at=datetime.now(UTC))
        payload = make_bundle(plan, denominator, game, snapshot, projection, fixture)
        key = game.game_id
        payloads[key] = payload
        deliveries[key] = [submit(root, key, payload)]
    elapsed = (datetime.now(UTC) - start).total_seconds()
    # Reconstruct pins outside the submission path. Actual-tip clocks are simulated.
    for game in plan.games:
        evidence[game.game_id] = Evidence(
            game, input_pin(game, *controls_for(game)), game.scheduled_tip + timedelta(minutes=7)
        )
    verified = read_delivery(public, plan, denominator, deliveries, evidence)
    first = plan.games[0]
    key = first.game_id
    before = time.monotonic()
    replay = submit(root, key, payloads[key])
    restart = time.monotonic() - before
    if recover(root, public, key) != replay:
        raise RuntimeError("caller recovery changed receipt")
    if replay != deliveries[key][0]:
        raise RuntimeError("restart changed receipt")
    try:
        submit(root, key, payloads[key] + b" ")
    except ValueError:
        if (root / key).read_bytes() != replay:
            raise RuntimeError("conflicting write changed receipt") from None
    else:
        raise RuntimeError("conflicting write succeeded")
    try:
        input_pin(first, *controls_for(first, partial=True))
    except ValueError:
        pass
    else:
        raise RuntimeError("partial input accepted")
    changed = replace(
        first,
        scheduled_tip=first.scheduled_tip + timedelta(hours=1),
        schedule_sha256=digest(b"correction"),
        schedule_available_at=start + timedelta(seconds=1),
    )
    faults = dict(deliveries)
    keys = list(faults)
    del faults[keys[1]]
    faults[keys[2]] = faults[keys[2]] * 2
    faults[keys[3]] = [faults[keys[3]][0][:-1]]
    fault_rows = read_delivery(
        public, plan, denominator, faults, {**evidence, key: replace(evidence[key], latest=changed)}
    )
    peak = sum(
        resource.getrusage(kind).ru_maxrss
        for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    mib = peak / (1024**2 if sys.platform == "darwin" else 1024)
    if counts(verified) != {"admitted": 15} or counts(fault_rows) != {
        "invalid_correction": 1,
        "missing": 1,
        "duplicate": 1,
        "unverifiable": 1,
        "admitted": 11,
    }:
        raise RuntimeError((counts(verified), counts(fault_rows)))
    return {
        "mode": "offline_fixture",
        "games": counts(verified),
        "faults": counts(fault_rows),
        "seconds_to_last_ack": elapsed,
        "minimum_slack_seconds": min(
            x.slack_seconds for x in verified.values() if x.slack_seconds is not None
        ),
        "restart_identical_seconds": restart,
        "partial_and_conflict_rejected": True,
        "parent_plus_child_peak_mib": mib,
    }


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        print(json.dumps(rehearse(Path(directory) / "witness"), indent=2))
