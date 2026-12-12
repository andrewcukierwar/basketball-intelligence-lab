"""Game-level pace and Four Factors targets reconciled across boxes and play-by-play (#552).

One team-game row per side, built only from full-game box counts and full-game
accepted play-by-play possessions. Stable RAPM/model rows are never used as a
possession denominator: they are a lineup-stable subset, not a game count.

Definitions (see ``docs/research/pace-four-factors.md`` for the evidence):

* Shooting: ``eFG% = (FGM + 0.5*3PM) / FGA``.
* Free-throw rate (the fourth factor): ``FTA / FGA`` on *attempts*, box FTA.
  ``FTM / FGA`` is published separately as ``ftm_per_fga``; it is not the
  free-throw rate. Ordinary-trip FTA (box FTA minus technical/flagrant FTA)
  is published separately when play-by-play class counts are supplied.
* Turnover rate: ``TOV / possessions`` with the row's primary possession
  denominator. Headline admission requires true accepted possessions for
  the team *and* the opponent (see below); estimated denominators are
  published on quarantined rows only.
* Offensive rebound share (box): ``OREB / (OREB + opponent DREB)`` on
  credited rebounds. Team rebounds (uncredited, no player) are excluded from
  both terms; a separate including-team-rebounds share is published only
  when caller-classified team-rebound counts are supplied for both sides.
* Pace: possessions normalised to 48 minutes, ``poss * 48 / minutes`` where
  minutes is the team minutes in the box (48 regulation, 53/58/... in OT).

Possession denominators, in precedence order for the *published* columns:

1. ``true_pbp_accepted``: accepted full-game possessions from the pilot
   possession table (``status='accepted'``). Offensive rebounds continue a
   possession; a made shot, a made final free throw, a defensive rebound, a
   turnover, or a counted period-end ends it. Technical/flagrant free
   throws are dead-ball points, not possession trips.
2. ``box_est44t``: ``FGA + 0.44*FTA - OREB - team_oreb + TOV`` when the box
   carries offensive team rebounds.
3. ``box_reported_poss``: the box ``poss`` column when present.
4. ``box_est44_no_team_oreb``: ``FGA + 0.44*FTA - OREB + TOV``. This is a
   flagged approximation: on the 19-season canonical pilot cohort it runs
   +2.69 possessions per team-game against true accepted possessions (only
   59.4% within 3), because offensive team rebounds are not subtracted. The
   #303 live box schema has no ``poss`` and no ``team_oreb`` column, so its
   rows land here.

**Headline admission requires true play-by-play for both sides.** Every row
without a valid true accepted count for its own team — missing PBP, a
pilot-rejected game with no possession rows, unresolved possessions, or a
box-only/estimated fallback — is quarantined (``admitted=False``), however
plausible its estimate. The same applies symmetrically when the opponent
side has no valid true count: a team is never headline-admitted on its own
evidence while the opponent half of the game is missing. Rows are also
quarantined for a missing/unsupported box side, a zero or missing
denominator, an estimated/reported count more than the tolerance away from
the true count when both exist, or an implausible estimated both-sides
gap. Estimated/reported values remain published on quarantined rows as
separate estimates. Informational flags (``estimated_*``, ``reported_*``,
``orb_box_credited_only``, ``box_fta_includes_technical_flagrant``) document
definitions instead of blocking admission.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

VERSION = "pace-four-factors-issue-552-v1"
FT_TRIP_COEF = 0.44
REGULATION_MINUTES = 48.0
# Box minutes for regulation games can carry fractional seconds (up to
# 48.4 observed in the pinned logs); an overtime period adds a full 5.0.
OVERTIME_MIN_MINUTES = 52.5
# Absolute possession tolerance, widened to 3% of the true count for
# unusually long games. On the pooled 19-season cohort (48,608 team-games)
# the box_est44t estimator is within 3 possessions of the true accepted
# count for 98.0% of team-games and the reported box count for 98.9%, so 3
# admits the reconciled bulk and quarantines the definitional tail.
MAX_POSSESSION_DISCREPANCY = 3.0
POSSESSION_DISCREPANCY_RELATIVE = 0.03
# Estimated possessions for the two teams in one game estimate the same
# alternating sequence. True counts differ by >2 in only 0.4% of games;
# estimated counts carry extra noise, hence the wider 5-possession gate
# (99.8% of games pass on the pooled cohort).
MAX_BOTH_SIDES_EST_GAP = 5.0
SUPPORTED_PREFIXES = ("002", "004")
SEASON_TYPES = {"002": "regular", "004": "playoffs"}
INFORMATIONAL_FLAGS = frozenset(
    {
        "estimated_possessions_box44t",
        "reported_possessions_box",
        "orb_box_credited_only",
        "box_fta_includes_technical_flagrant",
    }
)


def possession_tolerance(true_possessions: float) -> float:
    """Allowed |estimate - true| in possessions for one team-game."""
    return max(MAX_POSSESSION_DISCREPANCY, POSSESSION_DISCREPANCY_RELATIVE * true_possessions)


def safe_div(numerator: float | None, denominator: float | None) -> float | None:
    """Ratio, or None when either side is missing or the denominator is zero."""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def possessions_est44(
    fga: int | None, fta: int | None, oreb: int | None, tov: int | None
) -> float | None:
    """Box estimated possessions without a team-rebound column."""
    if None in (fga, fta, oreb, tov):
        return None
    assert fga is not None and fta is not None and oreb is not None and tov is not None
    return fga + FT_TRIP_COEF * fta - oreb + tov


def possessions_est44t(
    fga: int | None,
    fta: int | None,
    oreb: int | None,
    team_oreb: int | None,
    tov: int | None,
) -> float | None:
    """Box estimated possessions subtracting credited plus team offensive rebounds."""
    base = possessions_est44(fga, fta, oreb, tov)
    if base is None or team_oreb is None:
        return None
    return base - team_oreb


def pace48(possessions: float | None, minutes: float | None) -> float | None:
    """Possessions normalised to a regulation 48-minute game."""
    if possessions is None or minutes is None or minutes <= 0:
        return None
    return possessions * REGULATION_MINUTES / minutes


@dataclass(frozen=True)
class FtTripOutcome:
    """How one free-throw trip ends a possession (normative pbpstats rules)."""

    possession_ended: bool
    end_reason: str
    continuation: bool


def classify_final_ft(
    *,
    made: bool,
    rebound: str,
    is_technical_or_flagrant: bool = False,
    period_end: bool = False,
) -> FtTripOutcome:
    """Classify the final attempt of a free-throw trip.

    ``rebound`` is ``"offensive"``, ``"defensive"`` or ``"none"`` (a team
    rebound credited to no player is ``"defensive"``/``"offensive"`` by the
    rebounding team, not ``"none"``). A made ordinary final free throw ends
    the possession. A missed final free throw ends it only at the defensive
    rebound (or at the period end when there is no live rebound); an
    offensive rebound continues the same possession. Technical and
    flagrant free throws are not possession trips: the surrounding
    possession/throw-in is unchanged.
    """
    if rebound not in ("offensive", "defensive", "none"):
        raise ValueError(f"unknown rebound outcome: {rebound!r}")
    if is_technical_or_flagrant:
        return FtTripOutcome(False, "dead_ball_technical_flagrant_ft", True)
    if made:
        if rebound != "none":
            raise ValueError("a made final free throw has no rebound")
        return FtTripOutcome(True, "final_free_throw", False)
    if rebound == "offensive":
        return FtTripOutcome(False, "offensive_continuation", True)
    if rebound == "defensive":
        return FtTripOutcome(True, "defensive_rebound", False)
    if period_end:
        return FtTripOutcome(True, "period_end", False)
    raise ValueError("missed final free throw with no rebound outside a period end")


@dataclass(frozen=True)
class SyntheticPossessionEvent:
    """One event in a synthetic full-game event stream (fixture adapter input).

    ``kind`` is one of ``made_shot``, ``missed_shot``, ``turnover``,
    ``free_throw`` (one event per attempt) or ``period_end``. For a missed
    shot or free throw, ``rebound`` encodes the following rebound relative to
    the shooting team: ``offensive``, ``defensive`` or ``none``. For a free
    throw, ``final_ft`` marks the last attempt of a trip and ``ft_class``
    is ``ordinary``, ``technical`` or ``flagrant``. ``team_id`` is the
    acting (shooting/turnover) team, which in this fixture format is the
    possession's offense team.
    """

    game_id: str
    team_id: str
    kind: str
    made: bool = False
    final_ft: bool = True
    ft_class: str = "ordinary"
    rebound: str = "none"
    period_end_counts: bool = True


def pbp_team_game_from_events(
    events: Sequence[SyntheticPossessionEvent], *, game_id: str, team_id: str
) -> PbpTeamGame:
    """Count one team's accepted possessions in a synthetic event stream.

    Applies the same normative rules as the pilot parser segmentation:
    offensive rebounds continue the possession, defensive rebounds and
    turnovers end it, made shots end it, and free-throw trips end it only
    via :func:`classify_final_ft` (so a missed final free throw rebounded
    offensively continues, one rebounded defensively ends at the rebound,
    and technical/flagrant attempts never end a trip). A ``period_end``
    event ends the in-progress possession only when ``period_end_counts``
    is set, mirroring the parser's counted/excluded period-end split.
    Technical/flagrant attempt counts for ``team_id`` are returned on the
    ``PbpTeamGame`` so integrated fixtures drive the published
    ``ftr_ordinary`` column. The real-data adapter
    (:func:`load_pbp_team_games`) counts parser possessions directly and
    does not use this synthetic counter.
    """
    accepted = 0
    fta_technical = 0
    fta_flagrant = 0
    current: str | None = None
    for index, event in enumerate(events):
        if event.game_id != game_id:
            raise ValueError(f"event game {event.game_id!r} != {game_id!r}")
        if event.kind not in ("made_shot", "missed_shot", "turnover", "free_throw", "period_end"):
            raise ValueError(f"unknown synthetic event kind: {event.kind!r}")
        if current is None and event.kind != "period_end":
            current = event.team_id
        ended = False
        if event.kind == "period_end":
            ended = event.period_end_counts and current is not None
        elif event.team_id != current:
            raise ValueError(f"{event.kind} by {event.team_id!r} inside {current!r} possession")
        elif event.kind == "made_shot":
            ended = True
        elif event.kind == "turnover":
            ended = True
        elif event.kind == "missed_shot":
            if event.rebound == "defensive":
                ended = True
            elif event.rebound != "offensive":
                raise ValueError("missed shot needs an offensive or defensive rebound")
        elif event.kind == "free_throw":
            if event.ft_class not in ("ordinary", "technical", "flagrant"):
                raise ValueError(f"unknown free-throw class: {event.ft_class!r}")
            if event.team_id == team_id:
                if event.ft_class == "technical":
                    fta_technical += 1
                elif event.ft_class == "flagrant":
                    fta_flagrant += 1
            if event.final_ft:
                next_is_period_end = (
                    index + 1 < len(events) and events[index + 1].kind == "period_end"
                )
                outcome = classify_final_ft(
                    made=event.made,
                    rebound=event.rebound,
                    is_technical_or_flagrant=event.ft_class != "ordinary",
                    period_end=next_is_period_end,
                )
                ended = outcome.possession_ended
        if ended:
            if current == team_id:
                accepted += 1
            current = None
        elif event.kind == "period_end" and current is not None:
            current = None
    return PbpTeamGame(
        game_id=game_id,
        team_id=team_id,
        accepted_possessions=accepted,
        fta_technical=fta_technical,
        fta_flagrant=fta_flagrant,
        source="synthetic_events",
    )


@dataclass(frozen=True)
class BoxTeamGame:
    """One side of one game from a team box log (historical pins or #303)."""

    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int | None = None
    season_type: str | None = None
    game_date: date | None = None
    minutes: float | None = None
    fgm: int | None = None
    fga: int | None = None
    fg3m: int | None = None
    fg3a: int | None = None
    ftm: int | None = None
    fta: int | None = None
    oreb: int | None = None
    dreb: int | None = None
    reb: int | None = None
    tov: int | None = None
    pts: int | None = None
    possession_reported: int | None = None
    team_oreb: int | None = None
    source: str = "box"


@dataclass(frozen=True)
class PbpTeamGame:
    """Full-game accepted possession count for one side, from play-by-play.

    ``accepted_possessions`` counts every possession row with
    ``status='accepted'`` in the pilot possession table. Excluded
    period-end possessions (in control at most 2 seconds with no made
    shot/free throw, per the parser's ``count_as_possession`` rule) are
    recorded separately and never counted here. Optional free-throw class
    and team-rebound counts must be caller-classified; the bundled pilot
    adapter does not invent them.
    """

    game_id: str
    team_id: str
    accepted_possessions: int
    excluded_possessions: int = 0
    unresolved_possessions: int = 0
    accepted_period_end: int = 0
    excluded_period_end: int = 0
    max_period: int | None = None
    fta_technical: int | None = None
    fta_flagrant: int | None = None
    offensive_team_rebounds: int | None = None
    defensive_team_rebounds: int | None = None
    source: str = "pilot_pbp"


@dataclass(frozen=True)
class TeamTarget:
    """One reconciled team-game target row (both fields and flags published)."""

    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int | None
    season_type: str | None
    game_date: date | None
    source: str
    minutes: float | None
    fgm: int | None
    fga: int | None
    fg3m: int | None
    fg3a: int | None
    ftm: int | None
    fta: int | None
    oreb: int | None
    opp_dreb: int | None
    tov: int | None
    efg_pct: float | None
    ft_rate: float | None
    ftm_per_fga: float | None
    ftr_ordinary: float | None
    orb_share_box: float | None
    orb_share_incl_team_rebounds: float | None
    tov_rate: float | None
    poss_true: float | None
    poss_est44t: float | None
    poss_est44: float | None
    poss_reported: float | None
    poss_primary: float | None
    poss_source: str | None
    pace48_primary: float | None
    pace48_true: float | None
    admitted: bool
    quality_flags: tuple[str, ...]


def _count_flags(box: BoxTeamGame, flags: list[str]) -> None:
    counts = {
        "fgm": box.fgm,
        "fga": box.fga,
        "fg3m": box.fg3m,
        "fg3a": box.fg3a,
        "ftm": box.ftm,
        "fta": box.fta,
        "oreb": box.oreb,
        "dreb": box.dreb,
        "tov": box.tov,
    }
    for name, value in counts.items():
        if value is None or value < 0:
            flags.append(f"missing_or_negative_count:{name}")
    pairs = (
        ("fg3m<=fgm", box.fg3m, box.fgm),
        ("fg3a<=fga", box.fg3a, box.fga),
        ("fgm<=fga", box.fgm, box.fga),
        ("ftm<=fta", box.ftm, box.fta),
    )
    for name, low, high in pairs:
        if low is not None and high is not None and low > high:
            flags.append(f"inconsistent_count:{name}")
    if None not in (box.reb, box.oreb, box.dreb) and box.reb != (box.oreb or 0) + (box.dreb or 0):
        flags.append("reb_identity_mismatch")


def build_team_target(
    box: BoxTeamGame,
    opp_box: BoxTeamGame | None,
    pbp: PbpTeamGame | None,
    opp_pbp: PbpTeamGame | None,
) -> TeamTarget:
    """Build one side's target row from its box row, the opponent box row, and PBP."""
    flags: list[str] = []
    if box.game_id[:3] not in SUPPORTED_PREFIXES:
        flags.append("unsupported_game_prefix")
    _count_flags(box, flags)
    if box.minutes is None or box.minutes <= 0:
        flags.append("missing_or_nonpositive:minutes")
    elif (
        opp_box is not None
        and opp_box.minutes is not None
        and abs(box.minutes - opp_box.minutes) > 0.01
    ):
        flags.append("minutes_mismatch_both_sides")
    if opp_box is None:
        flags.append("missing_opponent_box")
    elif opp_box.opp_team_id != box.team_id or box.opp_team_id != opp_box.team_id:
        flags.append("opponent_not_reciprocal")

    true_poss: float | None = None
    if pbp is None:
        flags.append("missing_true_pbp")
    else:
        if pbp.accepted_possessions > 0:
            true_poss = float(pbp.accepted_possessions)
        else:
            flags.append("no_accepted_pbp_possessions")
        if pbp.unresolved_possessions > 0:
            flags.append("unresolved_pbp_possessions")
    if opp_pbp is None or opp_pbp.accepted_possessions <= 0:
        flags.append("missing_opponent_true_pbp")
    elif opp_pbp.unresolved_possessions > 0:
        flags.append("opponent_unresolved_pbp_possessions")

    est44 = possessions_est44(box.fga, box.fta, box.oreb, box.tov)
    est44t = possessions_est44t(box.fga, box.fta, box.oreb, box.team_oreb, box.tov)
    reported = float(box.possession_reported) if box.possession_reported is not None else None

    poss_primary: float | None
    poss_source: str | None
    if true_poss is not None and pbp is not None and pbp.unresolved_possessions == 0:
        poss_primary, poss_source = true_poss, "true_pbp_accepted"
    elif est44t is not None:
        poss_primary, poss_source = est44t, "box_est44t"
        flags.append("estimated_possessions_box44t")
    elif reported is not None:
        poss_primary, poss_source = reported, "box_reported_poss"
        flags.append("reported_possessions_box")
    elif est44 is not None:
        poss_primary, poss_source = est44, "box_est44_no_team_oreb"
        flags.append("box_approx_no_team_oreb")
    else:
        poss_primary, poss_source = None, None
        flags.append("missing_possession_denominator")

    if true_poss is not None:
        tolerance = possession_tolerance(true_poss)
        if est44t is not None and abs(est44t - true_poss) > tolerance:
            flags.append("poss_est44t_vs_true_discrepancy_over_tolerance")
        if reported is not None and abs(reported - true_poss) > tolerance:
            flags.append("poss_reported_vs_true_discrepancy_over_tolerance")
    if poss_source == "box_est44t" and opp_box is not None:
        opp_est44t = possessions_est44t(
            opp_box.fga, opp_box.fta, opp_box.oreb, opp_box.team_oreb, opp_box.tov
        )
        if (
            opp_est44t is not None
            and est44t is not None
            and abs(est44t - opp_est44t) > MAX_BOTH_SIDES_EST_GAP
        ):
            flags.append("both_sides_est_poss_discrepancy_over_5")

    opp_dreb = opp_box.dreb if opp_box is not None else None
    orb_denominator = None if (box.oreb is None or opp_dreb is None) else box.oreb + opp_dreb
    efg = safe_div(
        None if (box.fgm is None or box.fg3m is None) else box.fgm + 0.5 * box.fg3m, box.fga
    )
    ft_rate = safe_div(box.fta, box.fga)
    ftm_per_fga = safe_div(box.ftm, box.fga)
    flags.append("orb_box_credited_only")
    flags.append("box_fta_includes_technical_flagrant")
    if box.fga == 0:
        flags.append("zero_denominator:efg_pct")
        flags.append("zero_denominator:ft_rate")
    if orb_denominator == 0:
        flags.append("zero_denominator:orb_share_box")
    if poss_primary == 0:
        flags.append("zero_denominator:tov_rate")
    if box.minutes == 0:
        flags.append("zero_denominator:pace48")

    ftr_ordinary: float | None = None
    if (
        pbp is not None
        and pbp.fta_technical is not None
        and pbp.fta_flagrant is not None
        and box.fta is not None
    ):
        ftr_ordinary = safe_div(box.fta - pbp.fta_technical - pbp.fta_flagrant, box.fga)

    orb_incl: float | None = None
    if (
        pbp is not None
        and opp_pbp is not None
        and None not in (pbp.offensive_team_rebounds, pbp.defensive_team_rebounds)
        and None not in (opp_pbp.offensive_team_rebounds, opp_pbp.defensive_team_rebounds)
        and box.oreb is not None
        and opp_dreb is not None
    ):
        assert (
            pbp.offensive_team_rebounds is not None and opp_pbp.defensive_team_rebounds is not None
        )
        numerator = box.oreb + pbp.offensive_team_rebounds
        denominator = numerator + opp_dreb + opp_pbp.defensive_team_rebounds
        orb_incl = safe_div(numerator, denominator)

    pace_primary = pace48(poss_primary, box.minutes)
    headline = (
        efg,
        ft_rate,
        safe_div(box.oreb, orb_denominator),
        safe_div(box.tov, poss_primary),
        pace_primary,
    )
    admitted = (
        poss_source == "true_pbp_accepted"
        and all(flag in INFORMATIONAL_FLAGS for flag in flags)
        and all(v is not None for v in headline)
    )
    return TeamTarget(
        game_id=box.game_id,
        team_id=box.team_id,
        opp_team_id=box.opp_team_id,
        season_start_year=box.season_start_year,
        season_type=box.season_type or SEASON_TYPES.get(box.game_id[:3]),
        game_date=box.game_date,
        source=box.source,
        minutes=box.minutes,
        fgm=box.fgm,
        fga=box.fga,
        fg3m=box.fg3m,
        fg3a=box.fg3a,
        ftm=box.ftm,
        fta=box.fta,
        oreb=box.oreb,
        opp_dreb=opp_dreb,
        tov=box.tov,
        efg_pct=efg,
        ft_rate=ft_rate,
        ftm_per_fga=ftm_per_fga,
        ftr_ordinary=ftr_ordinary,
        orb_share_box=safe_div(box.oreb, orb_denominator),
        orb_share_incl_team_rebounds=orb_incl,
        tov_rate=safe_div(box.tov, poss_primary),
        poss_true=true_poss,
        poss_est44t=est44t,
        poss_est44=est44,
        poss_reported=reported,
        poss_primary=poss_primary,
        poss_source=poss_source,
        pace48_primary=pace_primary,
        pace48_true=pace48(true_poss, box.minutes),
        admitted=admitted,
        quality_flags=tuple(flags),
    )


def build_targets(
    box_games: Iterable[BoxTeamGame], pbp_games: Iterable[PbpTeamGame] = ()
) -> list[TeamTarget]:
    """Pair both sides of every box row; emit one target per team-game, sorted."""
    boxes = {(row.game_id, row.team_id): row for row in box_games}
    pbps = {(row.game_id, row.team_id): row for row in pbp_games}
    targets = []
    for (game_id, team_id), box in sorted(boxes.items()):
        opp_box = boxes.get((game_id, box.opp_team_id))
        opp_pbp = pbps.get((game_id, box.opp_team_id))
        targets.append(build_team_target(box, opp_box, pbps.get((game_id, team_id)), opp_pbp))
    return targets


def coverage_summary(targets: Sequence[TeamTarget]) -> dict[str, Any]:
    """Counts by season, possession source, admission, and quarantine flag."""
    by_season: dict[str, Counter[str]] = {}
    flags: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    admitted = 0
    overtime = 0
    for row in targets:
        season = str(row.season_start_year) if row.season_start_year is not None else "unknown"
        bucket = by_season.setdefault(season, Counter())
        bucket["team_games"] += 1
        if row.admitted:
            admitted += 1
            bucket["admitted"] += 1
        if row.minutes is not None and row.minutes >= OVERTIME_MIN_MINUTES:
            overtime += 1
            bucket["overtime_team_games"] += 1
        if row.poss_true is not None:
            bucket["with_true_possessions"] += 1
        sources[row.poss_source or "none"] += 1
        flags.update(row.quality_flags)
    for season in by_season:
        by_season[season]["games"] = len(
            {r.game_id for r in targets if str(r.season_start_year or "unknown") == season}
        )
    return {
        "version": VERSION,
        "team_games": len(targets),
        "games": len({r.game_id for r in targets}),
        "admitted": admitted,
        "overtime_team_games": overtime,
        "by_possession_source": dict(sorted(sources.items())),
        "quality_flag_counts": dict(sorted(flags.items())),
        "by_season": {k: dict(sorted(v.items())) for k, v in sorted(by_season.items())},
    }


def _estimator_stats(differences: Sequence[float]) -> dict[str, Any]:
    """Bias/MAE/within-tolerance counts for estimate-minus-true differences."""
    if not differences:
        return {"n": 0}
    absolute = [abs(value) for value in differences]

    def within(tolerance: float) -> dict[str, Any]:
        count = sum(value <= tolerance for value in absolute)
        return {"count": count, "pct": 100.0 * count / len(absolute)}

    return {
        "n": len(differences),
        "bias": sum(differences) / len(differences),
        "mae": sum(absolute) / len(absolute),
        "within_2": within(2.0),
        "within_3": within(MAX_POSSESSION_DISCREPANCY),
        "within_4": within(4.0),
    }


def _gap_stats(gaps: Sequence[float]) -> dict[str, Any]:
    """Both-sides possession-gap summary (max minus min within a game)."""
    if not gaps:
        return {"games": 0}

    def within(tolerance: float) -> dict[str, Any]:
        count = sum(value <= tolerance for value in gaps)
        return {"count": count, "pct": 100.0 * count / len(gaps)}

    return {
        "games": len(gaps),
        "mean_gap": sum(gaps) / len(gaps),
        "within_2": within(2.0),
        "within_5": within(MAX_BOTH_SIDES_EST_GAP),
    }


def _joined_stats(rows: Sequence[TeamTarget]) -> dict[str, Any]:
    """Estimator-vs-true and both-sides-gap stats over rows with a true count."""
    result: dict[str, Any] = {
        "joined_team_games": len(rows),
        "joined_games": len({row.game_id for row in rows}),
        "mean_true_possessions": (
            sum(row.poss_true or 0.0 for row in rows) / len(rows) if rows else None
        ),
    }
    for name, attribute in (
        ("est44t", "poss_est44t"),
        ("reported", "poss_reported"),
        ("est44", "poss_est44"),
    ):
        differences = [
            float(getattr(row, attribute)) - float(row.poss_true)
            for row in rows
            if getattr(row, attribute) is not None and row.poss_true is not None
        ]
        result[name] = _estimator_stats(differences)
    by_game: dict[str, list[TeamTarget]] = {}
    for row in rows:
        by_game.setdefault(row.game_id, []).append(row)
    paired = [pair for pair in by_game.values() if len(pair) == 2]
    for name, attribute in (
        ("true", "poss_true"),
        ("est44t", "poss_est44t"),
        ("reported", "poss_reported"),
        ("est44", "poss_est44"),
    ):
        gaps = [
            abs(float(getattr(pair[0], attribute)) - float(getattr(pair[1], attribute)))
            for pair in paired
            if getattr(pair[0], attribute) is not None and getattr(pair[1], attribute) is not None
        ]
        result[f"both_sides_{name}_gap"] = _gap_stats(gaps)
    return result


def reconciliation_summary(targets: Sequence[TeamTarget]) -> dict[str, Any]:
    """Pooled and per-season estimate-vs-true evidence over true-joined rows.

    This is the aggregation behind the #552 pooled table: for every season
    and pooled, bias/MAE/within-2/3/4 for ``est44t``, reported ``poss`` and
    ``est44`` against true accepted possessions, plus both-sides gap
    distributions. ``scripts/pace_four_factors_evidence.py`` feeds it the
    canonical 19-season cohort.
    """
    joined = [row for row in targets if row.poss_true is not None]
    by_season: dict[str, Any] = {}
    for season in sorted({str(row.season_start_year or "unknown") for row in targets}):
        season_rows = [row for row in targets if str(row.season_start_year or "unknown") == season]
        season_joined = [row for row in season_rows if row.poss_true is not None]
        entry: dict[str, Any] = {
            "team_games": len(season_rows),
            "games": len({row.game_id for row in season_rows}),
            "admitted": sum(row.admitted for row in season_rows),
            "overtime_games_joined": len(
                {
                    row.game_id
                    for row in season_joined
                    if row.minutes is not None and row.minutes >= OVERTIME_MIN_MINUTES
                }
            ),
        }
        entry.update(_joined_stats(season_joined))
        by_season[season] = entry
    pooled = _joined_stats(joined)
    pooled["team_games"] = len(targets)
    pooled["games"] = len({row.game_id for row in targets})
    pooled["admitted"] = sum(row.admitted for row in targets)
    return {"version": VERSION, "pooled": pooled, "by_season": by_season}


def _season_start_year(game_id: str, season_value: Any) -> int | None:
    if len(game_id) == 10 and game_id.isdigit():
        yy = int(game_id[3:5])
        return 1900 + yy if yy >= 90 else 2000 + yy
    if isinstance(season_value, (int, float)) and int(season_value) >= 1000:
        return int(season_value) - 1  # Bill Mill/#303 logs store the ending year
    return None


def load_box_team_games(path: Path, *, source: str) -> list[BoxTeamGame]:
    """Read a ``team_game_logs.parquet`` (historical pin or #303 schema) via DuckDB."""
    import duckdb

    with duckdb.connect() as connection:
        columns = {
            str(row[0])
            for row in connection.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{path}')"
            ).fetchall()
        }

        def col(name: str, alias: str | None = None) -> str:
            expr = name if name in columns else "CAST(NULL AS INTEGER)"
            return f"{expr} AS {alias or name}"

        rows = connection.execute(
            f"""
            SELECT game_id, team_id, opp_team_id,
                   {col("season")}, game_date, min AS minutes,
                   fgm, fga, fg3m, fg3a, ftm, fta, oreb, dreb, reb, tov, pts,
                   {col("poss", "possession_reported")}, {col("team_oreb")}
            FROM read_parquet('{path}')
            """
        ).fetchall()
    result = []
    for row in rows:
        game_id = str(row[0])
        result.append(
            BoxTeamGame(
                game_id=game_id,
                team_id=str(row[1]),
                opp_team_id=str(row[2]),
                season_start_year=_season_start_year(game_id, row[3]),
                season_type=SEASON_TYPES.get(game_id[:3]),
                game_date=row[4],
                minutes=float(row[5]) if row[5] is not None else None,
                fgm=row[6],
                fga=row[7],
                fg3m=row[8],
                fg3a=row[9],
                ftm=row[10],
                fta=row[11],
                oreb=row[12],
                dreb=row[13],
                reb=row[14],
                tov=row[15],
                pts=row[16],
                possession_reported=row[17],
                team_oreb=row[18],
                source=source,
            )
        )
    return result


def load_pbp_team_games(path: Path, *, source: str = "pilot_pbp") -> list[PbpTeamGame]:
    """Aggregate full-game accepted possessions per offense team from a pilot table."""
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            f"""
            SELECT game_id, offense_team_id AS team_id,
                   count(*) FILTER (WHERE status = 'accepted') AS accepted,
                   count(*) FILTER (WHERE status = 'excluded') AS excluded,
                   count(*) FILTER (WHERE status = 'unresolved') AS unresolved,
                   count(*) FILTER (WHERE status = 'accepted' AND end_reason = 'period_end') AS acc_pe,
                   count(*) FILTER (WHERE status = 'excluded' AND end_reason = 'period_end') AS excl_pe,
                   max(period) AS max_period
            FROM read_parquet('{path}')
            GROUP BY ALL ORDER BY 1, 2
            """
        ).fetchall()
    return [
        PbpTeamGame(
            game_id=str(row[0]),
            team_id=str(row[1]),
            accepted_possessions=int(row[2]),
            excluded_possessions=int(row[3]),
            unresolved_possessions=int(row[4]),
            accepted_period_end=int(row[5]),
            excluded_period_end=int(row[6]),
            max_period=int(row[7]) if row[7] is not None else None,
            source=source,
        )
        for row in rows
    ]


def _csv_row(target: TeamTarget) -> dict[str, Any]:
    row = asdict(target)
    row["quality_flags"] = ";".join(target.quality_flags)
    if target.game_date is not None:
        row["game_date"] = target.game_date.isoformat()
    return row


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--box", type=Path, required=True, help="team_game_logs.parquet")
    parser.add_argument("--possessions", type=Path, help="pilot possession.parquet (optional)")
    parser.add_argument("--output", type=Path, required=True, help="target CSV (must not exist)")
    parser.add_argument("--summary", type=Path, help="coverage JSON (must not exist)")
    parser.add_argument("--source", default="historical_box")
    args = parser.parse_args(argv)
    if args.output.exists() or (args.summary is not None and args.summary.exists()):
        raise FileExistsError("refusing to overwrite an existing pace/Four Factors output")
    boxes = load_box_team_games(args.box.resolve(), source=args.source)
    pbps = load_pbp_team_games(args.possessions.resolve()) if args.possessions else []
    targets = build_targets(boxes, pbps)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=list(_csv_row(targets[0]).keys()) if targets else ["game_id"]
        )
        writer.writeheader()
        for target in targets:
            writer.writerow(_csv_row(target))
    summary = coverage_summary(targets)
    if args.summary is not None:
        args.summary.write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
