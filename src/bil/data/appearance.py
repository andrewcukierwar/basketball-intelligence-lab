"""Prospective postgame appearance ledger (#489): who played, sat, or was absent, and why.

Deterministic classification from game-day evidence bundles (box minutes, roster
membership at the pregame origin, the #55 report status/severity, and the ESPN
box inactive flag when available). No inference is drawn from missing evidence:
without roster evidence for the team-game the outcome is ``unknown``.

Precedence (first match wins, declared here and in docs/data-contracts.md):
played (positive box minutes) > unknown (no roster evidence) > not_on_roster >
inactive_injured (explicit ``out`` report status or ESPN inactive) > dnp_cd
(rostered, did not play, no injured-inactive evidence).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

STATUSES = ("played", "dnp_cd", "inactive_injured", "not_on_roster", "unknown")
CONTRACT_STATUSES = ("played", "dnp", "inactive", "unknown")


@dataclass(frozen=True)
class AppearanceEvidence:
    """Game-day evidence for one player on one team in one game."""

    game_id: str
    player_id: int
    team_id: int
    roster_known: bool  # a roster snapshot exists for this team-game
    on_roster: bool  # the player was a roster member at the pregame origin
    minutes: float | None = None  # box minutes; None when the box has no line
    report_status: str | None = None  # #55 status (available/probable/.../out)
    report_severity: str = "unknown"  # classify_injury_reason tier for the report row
    espn_inactive: bool | None = None  # ESPN box inactive flag, when available
    started: bool | None = None
    observed_date: str = ""  # ISO game date (contract `appearance` field)


def classify_appearance(evidence: AppearanceEvidence) -> str:
    """One of STATUSES, by the declared precedence (see module docstring)."""
    if evidence.minutes is not None and (
        math.isnan(evidence.minutes) or math.isinf(evidence.minutes) or evidence.minutes < 0
    ):
        raise ValueError(f"invalid box minutes for {evidence.game_id}/{evidence.player_id}")
    if evidence.minutes is not None and evidence.minutes > 0:
        return "played"
    if not evidence.roster_known:
        return "unknown"
    if not evidence.on_roster:
        return "not_on_roster"
    status = (evidence.report_status or "").strip().casefold()
    if status == "out" or evidence.espn_inactive is True:
        return "inactive_injured"
    return "dnp_cd"


def contract_status(status: str) -> str:
    """Map a ledger status onto the pre-#489 contract enum (for legacy readers)."""
    return {
        "played": "played",
        "dnp_cd": "dnp",
        "inactive_injured": "inactive",
        "not_on_roster": "unknown",
        "unknown": "unknown",
    }[status]


def build_appearances(evidence: Iterable[AppearanceEvidence]) -> list[dict[str, Any]]:
    """Ledger rows (docs/data-contracts.md `appearance` shape plus evidence fields)."""
    rows = []
    for item in evidence:
        status = classify_appearance(item)
        rows.append(
            {
                "game_id": item.game_id,
                "player_id": item.player_id,
                "team_id": item.team_id,
                "observed_date": item.observed_date,
                "status": status,
                "contract_status": contract_status(status),
                "started": item.started,
                "minutes": item.minutes,
                "report_status": item.report_status,
                "report_severity": item.report_severity,
                "espn_inactive": item.espn_inactive,
            }
        )
    return rows


def appearance_from_mappings(
    *,
    game_id: str,
    player_id: int,
    team_id: int,
    roster_player_ids: Iterable[int] | None,
    box_minutes: Mapping[int, float] | None,
    report: Mapping[int, tuple[str, str]] | None = None,
    espn_inactive: Mapping[int, bool] | None = None,
    started: Mapping[int, bool] | None = None,
    observed_date: str = "",
) -> dict[str, Any]:
    """Build one ledger row from the usual per-game evidence mappings.

    ``roster_player_ids=None`` means roster evidence is absent (outcome
    ``unknown`` unless the player has positive box minutes); an empty roster is
    known-but-empty evidence. ``report`` maps player_id -> (status, severity).
    """
    status, severity = (report or {}).get(player_id, (None, "unknown"))
    roster = set(roster_player_ids) if roster_player_ids is not None else None
    evidence = AppearanceEvidence(
        game_id=game_id,
        player_id=player_id,
        team_id=team_id,
        roster_known=roster is not None,
        on_roster=player_id in roster if roster is not None else False,
        minutes=(box_minutes or {}).get(player_id),
        report_status=status,
        report_severity=severity,
        espn_inactive=(espn_inactive or {}).get(player_id),
        started=(started or {}).get(player_id),
        observed_date=observed_date,
    )
    return build_appearances([evidence])[0]
