"""Replay the #539 Nov 27-30 funnel and Dec 1 validation from original receipts.

Reads only: the #55 schedule/report archive, pinned Bill Mill roster objects
and local-capture movement objects. Writes one JSON summary to ``--output``,
which must be outside this repository. No outcomes are read.

    PYTHONPATH=src "$ROOT/.venv/bin/python" scripts/replay_m12_snapshot_539.py \
      --output /tmp/replay539.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from bil.data.bill_mill_roster import TEAM_IDS
from bil.data.m12_pregame_snapshot import (
    GameInputSnapshot,
    RosterInput,
    ScheduleRevision,
    build_game_snapshot,
    earliest_complete_roster_snapshot,
    summarize_coverage,
)
from bil.data.pragmatic_roster import build_snapshot_from_bill_mill, load_local_capture_movements
from bil.models.availability_170_runner import load_availability_day_games
from bil.models.availability_minutes import RosterEvent

NOV_DAYS = [date(2026, 11, 27), date(2026, 11, 28), date(2026, 11, 29), date(2026, 11, 30)]
DEC1 = date(2026, 12, 1)
REQUIRED_TEAMS = frozenset(str(team) for team in TEAM_IDS)


def bill_mill_inputs(bm_dir: Path) -> tuple[list[RosterInput], dict[str, dict[str, object]]]:
    """Wrap each pinned object by its manifest evidence: a present
    ``project_observed_at`` is a local receipt; null is publisher-proxy only."""
    manifest = json.loads((bm_dir / "manifest.json").read_text())
    inputs: list[RosterInput] = []
    info: dict[str, dict[str, object]] = {}
    for day_str, meta in sorted(manifest.items()):
        published = parsedate_to_datetime(meta["last_modified"]).astimezone(UTC)
        observed_raw = meta.get("project_observed_at")
        built = build_snapshot_from_bill_mill(
            (bm_dir / f"{day_str}.json.gz").read_bytes(),
            expected_sha256=str(meta["sha256"]),
            season_end_year=2027,
            published_at=published,
            observed_at=datetime.fromisoformat(observed_raw).astimezone(UTC)
            if observed_raw
            else published,
        )
        if observed_raw:
            wrapped = RosterInput(
                built.snapshot,
                "local_receipt",
                published_at=published,
                captured_at=built.snapshot.available_at,
            )
        else:
            wrapped = RosterInput(built.snapshot, "publisher_proxy", published_at=published)
        inputs.append(wrapped)
        info[day_str] = {
            "sha256": built.snapshot.sha256,
            "evidence_basis": wrapped.evidence_basis,
            "published_at": published.isoformat(),
            "project_observed_at": observed_raw,
            "complete_teams": len(built.snapshot.complete_teams),
            "members": len(built.snapshot.members),
            "unresolved": sorted(built.unresolved_players),
        }
    return inputs, info


def dec1_input(data_root: Path) -> tuple[RosterInput, dict[str, object]]:
    dec1_dir = data_root / "raw/bill-mill-roster-observations/development-20261201T194100Z"
    receipt = json.loads((dec1_dir / "receipt.json").read_text())
    published = parsedate_to_datetime(receipt["headers"]["Last-Modified"]).astimezone(UTC)
    captured = datetime.fromisoformat(receipt["retrieved_at"]).astimezone(UTC)
    built = build_snapshot_from_bill_mill(
        (dec1_dir / "roster.json.gz").read_bytes(),
        expected_sha256=receipt["sha256"],
        season_end_year=2027,
        published_at=published,
        observed_at=captured,
    )
    wrapped = RosterInput(
        built.snapshot, "local_receipt", published_at=published, captured_at=captured
    )
    return wrapped, {
        "sha256": built.snapshot.sha256,
        "evidence_basis": wrapped.evidence_basis,
        "published_at": published.isoformat(),
        "captured_at": captured.isoformat(),
        "complete_teams": len(built.snapshot.complete_teams),
        "unresolved": sorted(built.unresolved_players),
    }


def run_day(
    availability_root: Path,
    day: date,
    roster_inputs: Sequence[RosterInput],
    events: Sequence[RosterEvent],
    *,
    allow_publisher_proxy: bool,
) -> tuple[list[GameInputSnapshot], int]:
    games, parents = load_availability_day_games(availability_root, day, season=2026)
    snaps: list[GameInputSnapshot] = []
    for game in games:
        revision = ScheduleRevision(
            game_id=game.game_id,
            season=game.season,
            matchup=game.matchup,
            scheduled_tip=game.scheduled_tip,
            available_at=game.schedule_available_at,
            sha256=game.schedule_sha256,
            home_id=game.home_id,
            away_id=game.away_id,
            home_report_name=game.home_report_name,
            away_report_name=game.away_report_name,
        )
        snaps.append(
            build_game_snapshot(
                revisions=[revision],
                roster_inputs=list(roster_inputs),
                roster_events=list(events),
                reports=parents,
                allow_publisher_proxy_roster=allow_publisher_proxy,
            )
        )
    return snaps, len(parents)


def per_day(
    availability_root: Path,
    days: Sequence[date],
    roster_inputs: Sequence[RosterInput],
    events: Sequence[RosterEvent],
    *,
    allow_publisher_proxy: bool,
) -> tuple[dict[str, object], list[GameInputSnapshot]]:
    out: dict[str, object] = {}
    all_snaps: list[GameInputSnapshot] = []
    for day in days:
        snaps, n_parents = run_day(
            availability_root,
            day,
            roster_inputs,
            events,
            allow_publisher_proxy=allow_publisher_proxy,
        )
        all_snaps.extend(snaps)
        out[str(day)] = summarize_coverage(snaps).to_dict() | {"parents_loaded": n_parents}
    return out, all_snaps


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="JSON path outside the repo")
    parser.add_argument(
        "--availability-root",
        type=Path,
        default=Path.home()
        / "Library/Application Support/Basketball Intelligence Lab/availability-55",
    )
    parser.add_argument(
        "--data-root",
        type=Path,
        default=Path("/Volumes/Mini SSD/code/basketball-intelligence-lab/data"),
    )
    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    if output.is_relative_to(repo_root):
        parser.error("--output must be outside the repository")
    pdf_dependency = args.availability_root / "pdf-dependency"
    if pdf_dependency.is_dir():
        sys.path.insert(0, str(pdf_dependency))

    events, skipped = load_local_capture_movements(
        args.data_root / "raw/local-captures", since_date=date(2026, 10, 1)
    )
    nov_inputs, bm_info = bill_mill_inputs(
        args.data_root / "raw/bill-mill-roster-observations/alias-study-v1"
    )
    dec1_wrapped, dec1_info = dec1_input(args.data_root)

    strict_days, strict_snaps = per_day(
        args.availability_root,
        NOV_DAYS,
        nov_inputs,
        events,
        allow_publisher_proxy=False,
    )
    scenario_days, scenario_snaps = per_day(
        args.availability_root,
        NOV_DAYS,
        nov_inputs,
        events,
        allow_publisher_proxy=True,
    )
    picked = earliest_complete_roster_snapshot(
        [*nov_inputs, dec1_wrapped],
        after=datetime(2026, 12, 1, 4, 59, 59, tzinfo=UTC),
        required_teams=REQUIRED_TEAMS,
        require_local_receipt=True,
    )
    dec1_inputs = [*nov_inputs, dec1_wrapped]
    dec1_days, dec1_snaps = per_day(
        args.availability_root,
        [DEC1],
        dec1_inputs,
        events,
        allow_publisher_proxy=False,
    )
    earliest_events = sorted(events, key=lambda event: event.available_at)
    result: dict[str, object] = {
        "bill_mill": bm_info,
        "movements": {
            "events_loaded": len(events),
            "skipped": len(skipped),
            "earliest_available_at": earliest_events[0].available_at.isoformat()
            if earliest_events
            else None,
        },
        "nov27_30_strict_default": {
            "per_day": strict_days,
            "coverage": summarize_coverage(strict_snaps).to_dict(),
        },
        "nov27_30_retrospective_scenario": {
            "per_day": scenario_days,
            "coverage": summarize_coverage(scenario_snaps).to_dict(),
            "non_strict_usable_games": {
                snap.game_id: list(snap.fallback_reasons)
                for snap in scenario_snaps
                if not snap.scenario_usable
            },
        },
        "validation_capture": {
            "picked_sha256": picked.snapshot.sha256 if picked else None,
            "picked_evidence_basis": picked.evidence_basis if picked else None,
            "dec1_receipt": dec1_info,
        },
        "dec1_strict": {"per_day": dec1_days, "coverage": summarize_coverage(dec1_snaps).to_dict()},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(
        json.dumps(
            {
                "strict": result["nov27_30_strict_default"]["coverage"],
                "scenario": result["nov27_30_retrospective_scenario"]["coverage"],
                "dec1_strict": result["dec1_strict"]["coverage"],
                "validation_picked": result["validation_capture"]["picked_sha256"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
