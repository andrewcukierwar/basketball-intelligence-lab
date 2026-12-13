"""M12 possession-event channels: turnovers, free throws, rebound continuations (#555).

One regular-season (``002``) team-game row per side on the canonical
``(game_id, team_id)`` keys. Forecasts use the daily clock of the shared
M12 contract: origin is Eastern midnight on ``game_date`` and only games
with a strictly earlier ``game_date`` may enter any rate. Pinned historical
feeds carry no witnessed release clocks, so every row built here is labelled
``retrospective_date_proxy`` — a retrospective development proxy, never a
witnessed pregame forecast.

Factor definitions follow #552 (``bil.data.pace_four_factors``): turnover
rate is box TOV over true accepted possessions, the fourth factor is box
FTA/FGA (technical/flagrant attempts included), ordinary-trip FTr excludes
them, and the box offensive-rebound share is credited OREB over credited
OREB + opponent DREB. This module adds the transition channels the pilot
play-by-play actually supports, with unknowns preserved rather than filled:

* turnovers split by the opponent steal actor recorded on the event
  (``live``) versus no steal actor (``dead``); turnovers in excluded or
  unresolved possessions, and team turnovers with no player actor, are
  counted in their own buckets;
* free-throw attempts split by raw-archive class (ordinary / technical /
  flagrant / unknown). Technical and flagrant attempts are retained-
  possession dead-ball points: they never start or end a possession.
  Away-from-play foul trip classification is *unsupported* by these feeds
  (``retained_possession_foul_trips`` is always reported separately from
  the technical/flagrant dead-ball count and stays ``None`` here);
* and-one trips (made field goal then a one-attempt ordinary trip) and
  shooting-foul trips inside accepted possessions, counted as trips, not
  as extra possessions;
* reboundable misses: a missed field goal (team heaves excluded) or a
  missed final ordinary free throw in an accepted possession that is
  immediately followed, inside the same possession, by a rebound event.
  The outcome is an offensive continuation only when the offence secures
  the ball and the possession continues; a team rebound whose possession
  ends at the rebound (ball out to the defence) is a defensive outcome.
  Credited and team-only (no-player) rebounds are preserved as separate
  subcounts, misses with no following rebound stay unknown, and repeated
  offensive rebounds inside one possession are continuations of that one
  possession (bucketed 0 / 1 / 2 / 3+), never invented possessions.

Forecasts are frozen rules — no parameter is fitted or tuned on outcomes.
For each channel the candidate combines the team's strictly-earlier
offence rate with the opponent's strictly-earlier defence rate around
the strictly-earlier league rate (logit-additive for [0, 1] probability
channels, multiplicative for the unbounded per-FGA free-throw rates,
which can exceed 1 and are never scored as Bernoulli probabilities),
each shrunk toward that league rate with a fixed pseudo-count. The named
control is the
trailing team-only offence rate (same shrinkage, no defence). Modes name
exactly which components were available; with no earlier evidence the
candidate and control fall back to the frozen prior in ``CHANNELS``.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal

from bil.data.pace_four_factors import TeamTarget, classify_final_ft
from bil.evaluation.eligibility import eastern_origin

VERSION = "m12-events-issue-555-v1"
TIME_BASIS = "retrospective_date_proxy"
REGULAR_PREFIX = "002"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535

Tier = Literal["gold", "silver", "unsupported"]


def tier_for_season(season_start_year: int) -> Tier:
    """Evidence tier label for a pilot season (2025-26 is the silver pin)."""
    if season_start_year == 2025:
        return "silver"
    if 2003 <= season_start_year <= 2024:
        return "gold"
    return "unsupported"


def safe_rate(numerator: int | float | None, denominator: int | float | None) -> float | None:
    """Ratio, or ``None`` on a missing or zero denominator (never a fake zero)."""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


# --- pilot event counts -------------------------------------------------------


@dataclass
class PilotCounts:
    """Play-by-play transition counts for one team-game (``None`` = unsupported)."""

    tov_live: int | None = None
    tov_dead: int | None = None
    tov_other_status: int | None = None
    tov_team_only: int | None = None
    fta_ordinary: int | None = None
    fta_technical: int | None = None
    fta_flagrant: int | None = None
    fta_unknown_class: int | None = None
    ftm_ordinary_pilot: int | None = None
    fouls_committed: int | None = None
    fouls_drawn: int | None = None
    and_one_trips: int | None = None
    shooting_foul_trips: int | None = None
    missed_fg_unknown_outcome: int | None = None
    missed_ft_final_unknown_outcome: int | None = None
    nonfinal_missed_ft: int | None = None
    # Reboundable-miss outcomes by source, side and credit (accepted possessions).
    reb_fg_off_credited: int | None = None
    reb_fg_off_team: int | None = None
    reb_fg_def_credited: int | None = None
    reb_fg_def_team: int | None = None
    reb_ft_off_credited: int | None = None
    reb_ft_off_team: int | None = None
    reb_ft_def_credited: int | None = None
    reb_ft_def_team: int | None = None
    # All rebounds after reboundable misses, by rebounding side and credit.
    pilot_oreb_credited: int | None = None
    pilot_team_oreb: int | None = None
    pilot_dreb_credited: int | None = None
    pilot_team_dreb: int | None = None
    cont_poss_0: int | None = None
    cont_poss_1: int | None = None
    cont_poss_2: int | None = None
    cont_poss_3plus: int | None = None


@dataclass(frozen=True)
class TeamGameEventRow:
    """One regular-season team-game: #552 box target plus pilot event counts."""

    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int
    game_date: date
    tier: Tier
    admitted: bool
    possessions: float | None
    tov: int | None
    fga: int | None
    ftm: int | None
    fta: int | None
    oreb: int | None
    dreb: int | None
    team_oreb_box: int | None
    pilot: PilotCounts = field(default_factory=PilotCounts)
    quality_flags: tuple[str, ...] = ()

    @property
    def reboundable_offensive(self) -> int | None:
        parts = (
            self.pilot.reb_fg_off_credited,
            self.pilot.reb_fg_off_team,
            self.pilot.reb_ft_off_credited,
            self.pilot.reb_ft_off_team,
        )
        if any(part is None for part in parts):
            return None
        return sum(part or 0 for part in parts)

    @property
    def reboundable_known(self) -> int | None:
        parts = (
            self.pilot.reb_fg_off_credited,
            self.pilot.reb_fg_off_team,
            self.pilot.reb_fg_def_credited,
            self.pilot.reb_fg_def_team,
            self.pilot.reb_ft_off_credited,
            self.pilot.reb_ft_off_team,
            self.pilot.reb_ft_def_credited,
            self.pilot.reb_ft_def_team,
        )
        if any(part is None for part in parts):
            return None
        return sum(part or 0 for part in parts)


def _pair(numerator: int | None, denominator: int | None) -> tuple[int | None, int | None]:
    if numerator is None or denominator is None:
        return None, None
    return numerator, denominator


def _add(*values: int | None) -> int | None:
    if any(value is None for value in values):
        return None
    return sum(value or 0 for value in values)


# --- channels -----------------------------------------------------------------


@dataclass(frozen=True)
class ChannelSpec:
    """Frozen channel definition: prior, shrinkage pseudo-count and count pairing.

    ``kind="probability"`` channels are bounded rates in [0, 1] (combined on
    the logit scale, scored with binomial log loss / Brier). The rate kinds
    are count rates that can exceed 1 (a two-attempt trip adds FTA but no
    FGA; fouls drawn are counted per possession); they are combined
    multiplicatively and scored as Poisson counts, never as Bernoulli
    probabilities.
    """

    name: str
    prior: float
    pseudo_count: float
    kind: Literal["probability", "rate_per_fga", "rate"] = "probability"


CHANNELS: tuple[ChannelSpec, ...] = (
    ChannelSpec("tov_rate", 0.140, 250.0),
    ChannelSpec("tov_live_share", 0.550, 100.0),
    ChannelSpec("ft_rate", 0.260, 250.0, "rate_per_fga"),
    ChannelSpec("ftr_ordinary", 0.240, 250.0, "rate_per_fga"),
    ChannelSpec("fta_deadball_rate", 0.020, 250.0, "rate_per_fga"),
    ChannelSpec("and_one_per_fga", 0.020, 250.0, "rate_per_fga"),
    ChannelSpec("shooting_foul_trips_per_fga", 0.110, 250.0, "rate_per_fga"),
    ChannelSpec("fouls_drawn_per_possession", 0.200, 250.0, "rate"),
    ChannelSpec("ft_conversion", 0.750, 250.0),
    ChannelSpec("orb_share_box", 0.270, 250.0),
    ChannelSpec("orb_share_incl_team_pilot", 0.280, 250.0),
    ChannelSpec("orb_given_reboundable_miss", 0.300, 250.0),
)
CHANNEL_BY_NAME = {channel.name: channel for channel in CHANNELS}
PRIMARY_CHANNELS = ("tov_rate", "ft_rate", "ft_conversion", "orb_share_box")


def offense_counts(
    row: TeamGameEventRow, opp: TeamGameEventRow, channel: str
) -> tuple[int | None, int | None]:
    """(events, denominator) generated by ``row``'s offence against ``opp``."""
    pilot = row.pilot
    if channel == "tov_rate":
        return _pair(row.tov, None if row.possessions is None else int(round(row.possessions)))
    if channel == "tov_live_share":
        return _pair(pilot.tov_live, _add(pilot.tov_live, pilot.tov_dead))
    if channel == "ft_rate":
        return _pair(row.fta, row.fga)
    if channel == "ftr_ordinary":
        return _pair(pilot.fta_ordinary, row.fga)
    if channel == "fta_deadball_rate":
        return _pair(_add(pilot.fta_technical, pilot.fta_flagrant), row.fga)
    if channel == "and_one_per_fga":
        return _pair(pilot.and_one_trips, row.fga)
    if channel == "shooting_foul_trips_per_fga":
        return _pair(pilot.shooting_foul_trips, row.fga)
    if channel == "fouls_drawn_per_possession":
        return _pair(
            pilot.fouls_drawn, None if row.possessions is None else int(round(row.possessions))
        )
    if channel == "ft_conversion":
        return _pair(row.ftm, row.fta)
    if channel == "orb_share_box":
        # row.dreb already stores the opponent's DREB (build_event_rows:
        # dreb=target.opp_dreb); swapping again via opp.dreb would add own DREB.
        return _pair(row.oreb, _add(row.oreb, row.dreb))
    if channel == "orb_share_incl_team_pilot":
        numerator = _add(pilot.pilot_oreb_credited, pilot.pilot_team_oreb)
        denominator = _add(
            pilot.pilot_oreb_credited,
            pilot.pilot_team_oreb,
            opp.pilot.pilot_dreb_credited,
            opp.pilot.pilot_team_dreb,
        )
        return _pair(numerator, denominator)
    if channel == "orb_given_reboundable_miss":
        return _pair(row.reboundable_offensive, row.reboundable_known)
    raise ValueError(f"unknown channel: {channel!r}")


def defense_counts(
    row: TeamGameEventRow, opp: TeamGameEventRow, channel: str
) -> tuple[int | None, int | None]:
    """(events, denominator) ``row``'s defence allowed, i.e. ``opp``'s offence counts."""
    return offense_counts(opp, row, channel)


def channel_actual(
    row: TeamGameEventRow, opp: TeamGameEventRow, channel: str
) -> tuple[int, int] | None:
    """Actual (events, denominator) for scoring; ``None`` when unsupported/zero."""
    events, denominator = offense_counts(row, opp, channel)
    if events is None or denominator is None or denominator <= 0:
        return None
    return events, denominator


def reconstruct_rates(row: TeamGameEventRow, opp: TeamGameEventRow) -> dict[str, float | None]:
    """The three #552 factor rates plus components, rebuilt from counts."""
    rates: dict[str, float | None] = {}
    for channel in CHANNELS:
        events, denominator = offense_counts(row, opp, channel.name)
        rates[channel.name] = safe_rate(events, denominator)
    rates["tov_dead_share"] = (
        None if rates["tov_live_share"] is None else 1.0 - rates["tov_live_share"]
    )
    rates["orb_share_incl_team_box_oreb"] = safe_rate(
        _add(row.oreb, row.team_oreb_box),
        _add(row.oreb, row.team_oreb_box, row.dreb),
    )
    return rates


# --- deterministic event-stream accounting (fixtures / replay adapter) --------


@dataclass(frozen=True)
class StreamEvent:
    """One event in a synthetic full-game stream, grouped by possession.

    ``kind`` is ``made_shot``, ``missed_shot``, ``turnover``, ``free_throw``,
    ``foul`` or ``period_end``. For a missed shot or the final free throw of
    a trip, ``rebound`` is ``offensive_credited``, ``offensive_team``,
    ``defensive_credited``, ``defensive_team`` or ``none``. ``ft_class`` is
    ``ordinary``, ``technical`` or ``flagrant``; ``final_ft`` marks the last
    attempt of a trip; ``steal`` marks a turnover with an opponent steal
    actor (live ball); ``team_only`` marks a turnover with no player actor.
    """

    team_id: str
    kind: str
    made: bool = False
    final_ft: bool = True
    ft_class: str = "ordinary"
    rebound: str = "none"
    steal: bool = False
    team_only: bool = False


@dataclass
class StreamCounts:
    """Per-team accounting of one event stream; possessions are never invented."""

    possessions: int = 0
    tov_live: int = 0
    tov_dead: int = 0
    tov_team_only: int = 0
    fga: int = 0
    fgm: int = 0
    fta_ordinary: int = 0
    fta_technical: int = 0
    fta_flagrant: int = 0
    ftm_ordinary: int = 0
    fouls_committed: int = 0
    and_one_trips: int = 0
    shooting_foul_trips: int = 0
    reb_fg_off_credited: int = 0
    reb_fg_off_team: int = 0
    reb_fg_def_credited: int = 0
    reb_fg_def_team: int = 0
    reb_ft_off_credited: int = 0
    reb_ft_off_team: int = 0
    reb_ft_def_credited: int = 0
    reb_ft_def_team: int = 0
    missed_unknown_outcome: int = 0
    nonfinal_missed_ft: int = 0
    cont_poss_0: int = 0
    cont_poss_1: int = 0
    cont_poss_2: int = 0
    cont_poss_3plus: int = 0

    def retained_deadball_ft(self) -> int:
        """Technical/flagrant attempts: possession retained, no trip created."""
        return self.fta_technical + self.fta_flagrant

    def to_pilot_counts(self) -> PilotCounts:
        oreb_cr, team_oreb, dreb_cr, team_dreb = _rebound_side_split(self)
        return PilotCounts(
            tov_live=self.tov_live,
            tov_dead=self.tov_dead,
            tov_other_status=0,
            tov_team_only=self.tov_team_only,
            fta_ordinary=self.fta_ordinary,
            fta_technical=self.fta_technical,
            fta_flagrant=self.fta_flagrant,
            fta_unknown_class=0,
            ftm_ordinary_pilot=self.ftm_ordinary,
            fouls_committed=self.fouls_committed,
            fouls_drawn=None,
            and_one_trips=self.and_one_trips,
            shooting_foul_trips=self.shooting_foul_trips,
            missed_fg_unknown_outcome=self.missed_unknown_outcome,
            missed_ft_final_unknown_outcome=0,
            nonfinal_missed_ft=self.nonfinal_missed_ft,
            reb_fg_off_credited=self.reb_fg_off_credited,
            reb_fg_off_team=self.reb_fg_off_team,
            reb_fg_def_credited=self.reb_fg_def_credited,
            reb_fg_def_team=self.reb_fg_def_team,
            reb_ft_off_credited=self.reb_ft_off_credited,
            reb_ft_off_team=self.reb_ft_off_team,
            reb_ft_def_credited=self.reb_ft_def_credited,
            reb_ft_def_team=self.reb_ft_def_team,
            pilot_oreb_credited=oreb_cr,
            pilot_team_oreb=team_oreb,
            pilot_dreb_credited=dreb_cr,
            pilot_team_dreb=team_dreb,
            cont_poss_0=self.cont_poss_0,
            cont_poss_1=self.cont_poss_1,
            cont_poss_2=self.cont_poss_2,
            cont_poss_3plus=self.cont_poss_3plus,
        )


def _rebound_side_split(counts: StreamCounts) -> tuple[int, int, int, int]:
    credited_off = counts.reb_fg_off_credited + counts.reb_ft_off_credited
    team_off = counts.reb_fg_off_team + counts.reb_ft_off_team
    credited_def = counts.reb_fg_def_credited + counts.reb_ft_def_credited
    team_def = counts.reb_fg_def_team + counts.reb_ft_def_team
    return credited_off, team_off, credited_def, team_def


_REBOUND_KINDS = (
    "offensive_credited",
    "offensive_team",
    "defensive_credited",
    "defensive_team",
    "none",
)


def account_event_stream(events: Sequence[StreamEvent]) -> dict[str, StreamCounts]:
    """Count both teams' possessions and transition events in one stream.

    Applies the #552 possession rules: offensive rebounds continue the same
    possession, a made shot / defensive rebound / turnover / made final
    ordinary free throw ends it, missed final free throws are classified by
    :func:`classify_final_ft`, and technical/flagrant free throws retain the
    possession. A transition with no valid event (rebound after a made shot,
    an event by the other team mid-possession, a missed shot with no
    rebound outside a period end) raises ``ValueError`` instead of creating
    a possession, rebound or points.
    """
    counts: dict[str, StreamCounts] = defaultdict(StreamCounts)
    current: str | None = None
    pending_made_fg = False
    ft_group_open = False
    ft_group_attempts = 0
    continuations = 0

    def end_possession() -> None:
        nonlocal current, pending_made_fg, ft_group_open, ft_group_attempts, continuations
        if current is None:
            return
        bucket = counts[current]
        if continuations == 0:
            bucket.cont_poss_0 += 1
        elif continuations == 1:
            bucket.cont_poss_1 += 1
        elif continuations == 2:
            bucket.cont_poss_2 += 1
        else:
            bucket.cont_poss_3plus += 1
        bucket.possessions += 1
        current = None
        pending_made_fg = False
        ft_group_open = False
        ft_group_attempts = 0
        continuations = 0

    for index, event in enumerate(events):
        if event.kind == "foul":
            counts[event.team_id].fouls_committed += 1
            continue
        if event.kind == "period_end":
            end_possession()
            continue
        if current is None:
            current = event.team_id
            pending_made_fg = False
        if pending_made_fg and event.kind != "free_throw":
            # A made field goal closes its possession unless a free-throw trip
            # follows inside it (and-one / dead-ball technical).
            if event.team_id == current:
                raise ValueError("second field goal in one possession without a miss")
            end_possession()
            current = event.team_id
        row = counts[current]
        if event.team_id != current:
            raise ValueError(f"{event.kind} by {event.team_id!r} inside {current!r} possession")
        if event.kind in ("made_shot", "missed_shot"):
            if ft_group_open:
                raise ValueError("field goal inside an open free-throw trip")
            if event.rebound not in _REBOUND_KINDS:
                raise ValueError(f"unknown rebound outcome: {event.rebound!r}")
            row.fga += 1
            if event.kind == "made_shot":
                if event.rebound != "none":
                    raise ValueError("a made shot has no rebound")
                row.fgm += 1
                pending_made_fg = True
            else:
                if event.rebound == "none":
                    next_is_period_end = (
                        index + 1 < len(events) and events[index + 1].kind == "period_end"
                    )
                    if not next_is_period_end:
                        raise ValueError("missed shot needs a rebound outcome")
                    row.missed_unknown_outcome += 1
                    end_possession()
                elif event.rebound.startswith("offensive"):
                    _count_rebound(row, "fg", event.rebound)
                    continuations += 1
                else:
                    _count_rebound(row, "fg", event.rebound)
                    end_possession()
        elif event.kind == "turnover":
            if ft_group_open:
                raise ValueError("turnover inside an open free-throw trip")
            if event.steal:
                row.tov_live += 1
            else:
                row.tov_dead += 1
            if event.team_only:
                row.tov_team_only += 1
            end_possession()
        elif event.kind == "free_throw":
            if event.ft_class not in ("ordinary", "technical", "flagrant"):
                raise ValueError(f"unknown free-throw class: {event.ft_class!r}")
            if event.ft_class != "ordinary":
                if event.ft_class == "technical":
                    row.fta_technical += 1
                else:
                    row.fta_flagrant += 1
                if not event.final_ft:
                    raise ValueError("technical/flagrant attempts are single dead-ball trips")
                if pending_made_fg:
                    pending_made_fg = False
                    end_possession()
                continue  # retained possession: no trip, no possession change
            if not ft_group_open:
                ft_group_open = True
                ft_group_attempts = 0
            ft_group_attempts += 1
            row.fta_ordinary += 1
            if event.made:
                row.ftm_ordinary += 1
            if not event.final_ft:
                if event.rebound != "none":
                    raise ValueError("a non-final free throw has no rebound")
                if not event.made:
                    row.nonfinal_missed_ft += 1
                continue
            # Close the trip now; classify its type before any possession end.
            if pending_made_fg and ft_group_attempts == 1:
                row.and_one_trips += 1
            elif not pending_made_fg:
                row.shooting_foul_trips += 1
            pending_made_fg = False
            ft_group_open = False
            ft_group_attempts = 0
            if event.made:
                if event.rebound != "none":
                    raise ValueError("a made free throw has no rebound")
                end_possession()
            else:
                next_is_period_end = (
                    index + 1 < len(events) and events[index + 1].kind == "period_end"
                )
                outcome = classify_final_ft(
                    made=False,
                    rebound=(
                        "offensive"
                        if event.rebound.startswith("offensive")
                        else "defensive"
                        if event.rebound.startswith("defensive")
                        else "none"
                    ),
                    period_end=next_is_period_end,
                )
                if outcome.end_reason == "offensive_continuation":
                    _count_rebound(row, "ft", event.rebound)
                    continuations += 1
                elif outcome.end_reason == "period_end":
                    row.missed_unknown_outcome += 1
                    end_possession()
                else:
                    _count_rebound(row, "ft", event.rebound)
                    end_possession()
        else:
            raise ValueError(f"unknown stream event kind: {event.kind!r}")
    end_possession()
    return dict(counts)


def _count_rebound(row: StreamCounts, source: str, rebound: str) -> None:
    prefix = f"reb_{source}_"
    if rebound == "offensive_credited":
        setattr(row, prefix + "off_credited", getattr(row, prefix + "off_credited") + 1)
    elif rebound == "offensive_team":
        setattr(row, prefix + "off_team", getattr(row, prefix + "off_team") + 1)
    elif rebound == "defensive_credited":
        setattr(row, prefix + "def_credited", getattr(row, prefix + "def_credited") + 1)
    elif rebound == "defensive_team":
        setattr(row, prefix + "def_team", getattr(row, prefix + "def_team") + 1)
    else:  # pragma: no cover - guarded by callers
        raise ValueError(f"unknown rebound outcome: {rebound!r}")


def retained_possession_foul_trips(row: TeamGameEventRow) -> int | None:
    """Away-from-play/inbound-foul trips: unsupported by the pinned feeds.

    Technical/flagrant dead-ball attempts are reported as their own channel
    rates; they are not relabelled as retained-possession foul trips.
    """
    _ = row
    return None


# --- merging #552 targets with pilot counts -----------------------------------


def build_event_rows(
    targets: Sequence[TeamTarget],
    pilot_counts: Mapping[tuple[str, str], PilotCounts],
    *,
    tiers: Mapping[int, Tier] | None = None,
) -> list[TeamGameEventRow]:
    """Join reconciled targets to pilot counts; regular-season pairs only."""
    by_key = {(row.game_id, row.team_id): row for row in targets}
    rows: list[TeamGameEventRow] = []
    for target in sorted(targets, key=lambda r: (r.game_id, r.team_id)):
        if target.game_id[:3] != REGULAR_PREFIX or target.game_date is None:
            continue
        if target.season_start_year is None:
            continue
        if (target.game_id, target.opp_team_id) not in by_key:
            continue
        tier = (
            tiers.get(target.season_start_year, tier_for_season(target.season_start_year))
            if tiers
            else tier_for_season(target.season_start_year)
        )
        pilot = pilot_counts.get((target.game_id, target.team_id))
        flags = list(target.quality_flags)
        if pilot is None:
            pilot = PilotCounts()
            flags.append("pilot_event_counts_missing")
        rows.append(
            TeamGameEventRow(
                game_id=target.game_id,
                team_id=target.team_id,
                opp_team_id=target.opp_team_id,
                season_start_year=target.season_start_year,
                game_date=target.game_date,
                tier=tier,
                admitted=target.admitted,
                possessions=target.poss_true,
                tov=target.tov,
                fga=target.fga,
                ftm=target.ftm,
                fta=target.fta,
                oreb=target.oreb,
                dreb=target.opp_dreb,
                team_oreb_box=None,
                pilot=pilot,
                quality_flags=tuple(flags),
            )
        )
    return rows


def with_box_team_oreb(
    rows: Sequence[TeamGameEventRow],
    team_oreb_box: Mapping[tuple[str, str], int | None],
) -> list[TeamGameEventRow]:
    """Attach the box ``team_oreb`` column the #552 target table does not carry."""
    return [
        replace(row, team_oreb_box=team_oreb_box.get((row.game_id, row.team_id), row.team_oreb_box))
        for row in rows
    ]


# --- frozen walk-forward forecasts --------------------------------------------


@dataclass(frozen=True)
class ChannelForecast:
    channel: str
    candidate_rate: float
    control_rate: float
    candidate_mode: str
    control_mode: str
    league_rate: float
    offense_events_prior: int | None
    offense_denominator_prior: int | None
    defense_events_prior: int | None
    defense_denominator_prior: int | None


@dataclass(frozen=True)
class EventForecast:
    game_id: str
    team_id: str
    opp_team_id: str
    season_start_year: int
    game_date: date
    tier: Tier
    time_basis: str
    forecast_origin_utc: str
    channels: tuple[ChannelForecast, ...]

    def channel(self, name: str) -> ChannelForecast:
        for item in self.channels:
            if item.channel == name:
                return item
        raise KeyError(name)

    def candidate(self, name: str) -> float:
        return self.channel(name).candidate_rate

    def control(self, name: str) -> float:
        return self.channel(name).control_rate


def _logit(p: float) -> float:
    p = min(max(p, 1e-9), 1.0 - 1e-9)
    return math.log(p / (1.0 - p))


def _sigmoid(x: float) -> float:
    if x >= 0:
        return 1.0 / (1.0 + math.exp(-x))
    exp_x = math.exp(x)
    return exp_x / (1.0 + exp_x)


def _clip(p: float) -> float:
    """Clip a [0, 1] probability away from the boundary; rates stay unclipped."""
    return min(max(p, 0.001), 0.999)


def _shrunk(events: int, denominator: int, prior: float, pseudo: float) -> float:
    return (events + pseudo * prior) / (denominator + pseudo)


@dataclass
class _ChannelState:
    league_events: int = 0
    league_denominator: int = 0
    offense: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))
    defense: dict[str, list[int]] = field(default_factory=lambda: defaultdict(lambda: [0, 0]))


def _forecast_channel(
    spec: ChannelSpec,
    state: _ChannelState,
    team_id: str,
    opp_team_id: str,
) -> ChannelForecast:
    if state.league_denominator > 0:
        league = state.league_events / state.league_denominator
    else:
        league = spec.prior
    off_events, off_den = state.offense.get(team_id, [0, 0])
    def_events, def_den = state.defense.get(opp_team_id, [0, 0])
    has_offense = off_den > 0
    has_defense = def_den > 0
    off_rate = _shrunk(off_events, off_den, league, spec.pseudo_count) if has_offense else league
    def_rate = _shrunk(def_events, def_den, league, spec.pseudo_count) if has_defense else league
    if has_offense and has_defense:
        if spec.kind != "probability":
            candidate = off_rate * def_rate / league if league > 0 else off_rate
        else:
            candidate = _sigmoid(_logit(off_rate) + _logit(def_rate) - _logit(_clip(league)))
        candidate_mode = "offense_defense"
    elif has_offense:
        candidate = off_rate
        candidate_mode = "offense_only_fallback"
    elif has_defense:
        candidate = def_rate
        candidate_mode = "defense_only_fallback"
    elif state.league_denominator > 0:
        candidate = league
        candidate_mode = "league_fallback"
    else:
        candidate = spec.prior
        candidate_mode = "frozen_prior_fallback"
    if has_offense:
        control = off_rate
        control_mode = "trailing_team_only"
    elif state.league_denominator > 0:
        control = league
        control_mode = "league_fallback"
    else:
        control = spec.prior
        control_mode = "frozen_prior_fallback"
    finish = _clip if spec.kind == "probability" else (lambda p: max(p, 0.0))
    return ChannelForecast(
        channel=spec.name,
        candidate_rate=finish(candidate),
        control_rate=finish(control),
        candidate_mode=candidate_mode,
        control_mode=control_mode,
        league_rate=_clip(league) if spec.kind == "probability" else max(league, 0.0),
        offense_events_prior=off_events if has_offense else None,
        offense_denominator_prior=off_den if has_offense else None,
        defense_events_prior=def_events if has_defense else None,
        defense_denominator_prior=def_den if has_defense else None,
    )


def forecast_rows(rows: Sequence[TeamGameEventRow]) -> list[EventForecast]:
    """Walk-forward forecasts for every paired regular row, by game date.

    State for a date uses only rows with a strictly earlier ``game_date``
    (the Eastern-midnight origin), and only admitted rows update the state.
    Forecasts are emitted for admitted and quarantined targets alike, so
    candidate and control are always compared on identical keys including
    fallbacks; scoring (below) reports actual-denominator coverage.
    """
    pairs = {(row.game_id, row.team_id): row for row in rows}
    by_date: dict[date, list[TeamGameEventRow]] = defaultdict(list)
    for row in rows:
        opp = pairs.get((row.game_id, row.opp_team_id))
        if opp is not None and opp.opp_team_id == row.team_id:
            by_date[row.game_date].append(row)
    states = {spec.name: _ChannelState() for spec in CHANNELS}
    forecasts: list[EventForecast] = []
    for day in sorted(by_date):
        batch = by_date[day]
        for row in batch:
            channels = tuple(
                _forecast_channel(spec, states[spec.name], row.team_id, row.opp_team_id)
                for spec in CHANNELS
            )
            forecasts.append(
                EventForecast(
                    game_id=row.game_id,
                    team_id=row.team_id,
                    opp_team_id=row.opp_team_id,
                    season_start_year=row.season_start_year,
                    game_date=row.game_date,
                    tier=row.tier,
                    time_basis=TIME_BASIS,
                    forecast_origin_utc=eastern_origin(day).isoformat(),
                    channels=channels,
                )
            )
        # Update only after the whole date is forecast: same-day games excluded.
        for row in batch:
            if not row.admitted:
                continue
            opp = pairs[(row.game_id, row.opp_team_id)]
            for spec in CHANNELS:
                state = states[spec.name]
                off_events, off_den = offense_counts(row, opp, spec.name)
                if off_events is not None and off_den is not None and off_den > 0:
                    state.league_events += off_events
                    state.league_denominator += off_den
                    cell = state.offense[row.team_id]
                    cell[0] += off_events
                    cell[1] += off_den
                def_events, def_den = defense_counts(row, opp, spec.name)
                if def_events is not None and def_den is not None and def_den > 0:
                    cell = state.defense[row.team_id]
                    cell[0] += def_events
                    cell[1] += def_den
    forecasts.sort(key=lambda f: (f.game_date, f.game_id, f.team_id))
    return forecasts


def expected_event_counts(
    forecast: EventForecast,
    *,
    possessions: float,
    fga: float,
    reboundable_misses: float,
) -> dict[str, float]:
    """Candidate-implied expected counts for downstream (#556) reuse.

    Each channel is applied at its own denominator; offensive continuations
    stay inside the supplied possessions and misses — no possession is
    invented. ``fta_box_via_ft_rate`` and ``fta_ordinary + fta_deadball`` are
    independent component estimates and need not agree exactly.
    """
    return {
        "tov_total": possessions * forecast.candidate("tov_rate"),
        "tov_live_known": possessions
        * forecast.candidate("tov_rate")
        * forecast.candidate("tov_live_share"),
        "fta_box_via_ft_rate": fga * forecast.candidate("ft_rate"),
        "fta_ordinary": fga * forecast.candidate("ftr_ordinary"),
        "fta_deadball": fga * forecast.candidate("fta_deadball_rate"),
        "and_one_trips": fga * forecast.candidate("and_one_per_fga"),
        "shooting_foul_trips": fga * forecast.candidate("shooting_foul_trips_per_fga"),
        "fouls_drawn": possessions * forecast.candidate("fouls_drawn_per_possession"),
        "ftm_via_ordinary": fga
        * forecast.candidate("ftr_ordinary")
        * forecast.candidate("ft_conversion"),
        "offensive_continuations": reboundable_misses
        * forecast.candidate("orb_given_reboundable_miss"),
    }


# --- scoring ------------------------------------------------------------------


def _monday(day: date) -> date:
    return date.fromordinal(day.toordinal() - day.weekday())


def _logloss(events: int, denominator: int, p: float) -> float:
    p = min(max(p, 1e-6), 1.0 - 1e-6)
    return -(events * math.log(p) + (denominator - events) * math.log(1.0 - p)) / denominator


def _brier(events: int, denominator: int, p: float) -> float:
    return (events * (1.0 - p) ** 2 + (denominator - events) * p**2) / denominator


def _poisson_nll(events: int, denominator: int, rate: float) -> float:
    """Poisson negative log-likelihood per denominator trial for a rate channel.

    Used for FTA/FGA-type rates that can exceed 1: the count is modelled as
    Poisson with mean ``denominator * rate``. This is a count score, not a
    Bernoulli probability score.
    """
    mu = max(denominator * rate, 1e-9)
    return -(events * math.log(mu) - mu - math.lgamma(events + 1)) / denominator


def _bootstrap_ci(
    deltas: Sequence[float],
    clusters: Sequence[str],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> list[float] | None:
    """Percentile 95% interval for a paired mean delta under cluster resampling."""
    if not deltas or len(clusters) != len(deltas):
        return None
    import numpy as np

    grouped: dict[str, list[int]] = defaultdict(list)
    for index, cluster in enumerate(clusters):
        grouped[str(cluster)].append(index)
    keys = sorted(grouped)
    if len(keys) < 2:
        return None
    week_delta = np.array([sum(deltas[i] for i in grouped[key]) for key in keys], dtype=np.float64)
    week_n = np.array([len(grouped[key]) for key in keys], dtype=np.float64)
    rng = np.random.Generator(np.random.PCG64(seed))
    means: list[float] = []
    chunk = 1_000
    for start in range(0, draws, chunk):
        count = min(chunk, draws - start)
        picks = rng.integers(0, len(keys), size=(count, len(keys)))
        sampled_delta = week_delta[picks].sum(axis=1)
        sampled_n = week_n[picks].sum(axis=1)
        means.extend((sampled_delta / sampled_n).tolist())
    low, high = np.percentile(np.asarray(means), [2.5, 97.5]).tolist()
    return [float(low), float(high)]


def _calibration_bins(
    items: Sequence[tuple[float, int, int]],
) -> list[dict[str, Any]]:
    """Five equal-count bins by predicted rate: mean prediction vs actual rate."""
    if not items:
        return []
    ordered = sorted(items, key=lambda item: item[0])
    bins: list[dict[str, Any]] = []
    for index in range(5):
        part = ordered[index * len(ordered) // 5 : (index + 1) * len(ordered) // 5]
        if not part:
            continue
        trials = sum(den for _, _, den in part)
        events = sum(ev for _, ev, _ in part)
        bins.append(
            {
                "bin": index,
                "rows": len(part),
                "trials": trials,
                "mean_predicted": sum(p for p, _, _ in part) / len(part),
                "actual_rate": safe_rate(events, trials),
            }
        )
    return bins


def _fold_label(row: TeamGameEventRow) -> str | None:
    year = row.season_start_year
    if year == 2021:
        return "fold_2021_22"
    if year == 2022:
        return "fold_2022_23"
    if year == 2023:
        return "gold_2023_24"
    if year == 2024:
        return "gold_2024_25"
    if year == 2025:
        return "silver_2025_26"
    return None


def score_forecasts(
    rows: Sequence[TeamGameEventRow],
    forecasts: Sequence[EventForecast],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Per-fold/per-channel rate error, probability scores and paired intervals.

    Primary loss is absolute rate error per eligible team-game (candidate
    minus control). Paired 95% intervals resample complete Monday-Sunday
    Eastern weeks with replacement (``draws`` draws, seed 535 per #535),
    with whole-game resampling as sensitivity. Rows whose actual channel
    denominator is missing or zero are excluded from that channel with the
    exclusion counted — undefined scores fail closed as ``None``.
    """
    row_by_key = {(row.game_id, row.team_id): row for row in rows}
    forecast_by_key = {(f.game_id, f.team_id): f for f in forecasts}
    fold_rows: dict[str, list[TeamGameEventRow]] = defaultdict(list)
    for row in rows:
        label = _fold_label(row)
        if label is not None:
            fold_rows[label].append(row)
        if row.season_start_year in (2023, 2024):
            fold_rows["gold_pooled"].append(row)

    result: dict[str, Any] = {"version": VERSION, "folds": {}}
    for fold in sorted(fold_rows):
        members = [r for r in fold_rows[fold] if r.admitted]
        fold_out: dict[str, Any] = {
            "admitted_team_games": len(members),
            "games": len({r.game_id for r in members}),
            "weeks": len({_monday(r.game_date) for r in members}),
            "channels": {},
        }
        for spec in CHANNELS:
            scored: list[tuple[TeamGameEventRow, int, int, float, float]] = []
            modes: Counter[str] = Counter()
            control_modes: Counter[str] = Counter()
            for row in members:
                forecast = forecast_by_key.get((row.game_id, row.team_id))
                if forecast is None:
                    continue
                opp = row_by_key.get((row.game_id, row.opp_team_id))
                if opp is None:
                    continue
                actual = channel_actual(row, opp, spec.name)
                if actual is None:
                    continue
                events, denominator = actual
                scored.append(
                    (
                        row,
                        events,
                        denominator,
                        forecast.candidate(spec.name),
                        forecast.control(spec.name),
                    )
                )
                modes[forecast.channel(spec.name).candidate_mode] += 1
                control_modes[forecast.channel(spec.name).control_mode] += 1
            channel_out: dict[str, Any] = {
                "rows_scored": len(scored),
                "rows_excluded_missing_or_zero_actual": len(members) - len(scored),
                "games_scored": len({r.game_id for r, *_ in scored}),
                "actual_events": sum(ev for _, ev, _, _, _ in scored),
                "actual_denominator": sum(den for _, _, den, _, _ in scored),
                "candidate_modes": dict(sorted(modes.items())),
                "control_modes": dict(sorted(control_modes.items())),
            }
            if not scored:
                channel_out["scoring"] = "undefined_no_scored_rows"
                fold_out["channels"][spec.name] = channel_out
                continue
            mae_cand = sum(abs(ev / den - p) for _, ev, den, p, _ in scored) / len(scored)
            mae_ctrl = sum(abs(ev / den - q) for _, ev, den, _, q in scored) / len(scored)
            trials = sum(den for _, _, den, _, _ in scored)
            if spec.kind != "probability":
                ll_cand = (
                    sum(den * _poisson_nll(ev, den, p) for _, ev, den, p, _ in scored) / trials
                )
                ll_ctrl = (
                    sum(den * _poisson_nll(ev, den, q) for _, ev, den, _, q in scored) / trials
                )
                br_cand = br_ctrl = None
            else:
                ll_cand = sum(den * _logloss(ev, den, p) for _, ev, den, p, _ in scored) / trials
                ll_ctrl = sum(den * _logloss(ev, den, q) for _, ev, den, _, q in scored) / trials
                br_cand = sum(den * _brier(ev, den, p) for _, ev, den, p, _ in scored) / trials
                br_ctrl = sum(den * _brier(ev, den, q) for _, ev, den, _, q in scored) / trials
            deltas = [abs(ev / den - p) - abs(ev / den - q) for _, ev, den, p, q in scored]
            weeks = [_monday(r.game_date).isoformat() for r, *_ in scored]
            games = [r.game_id for r, *_ in scored]
            mean_pred = sum(den * p for _, _, den, p, _ in scored) / trials
            actual_rate = safe_rate(channel_out["actual_events"], trials)
            channel_out.update(
                {
                    "mae_rate_candidate": mae_cand,
                    "mae_rate_control": mae_ctrl,
                    "paired_delta_mae": mae_cand - mae_ctrl,
                    "count_score_kind": (
                        "poisson_nll_per_trial" if spec.kind != "probability" else "binomial"
                    ),
                    "logloss_per_trial_candidate": ll_cand,
                    "logloss_per_trial_control": ll_ctrl,
                    "paired_delta_logloss": ll_cand - ll_ctrl,
                    "brier_per_trial_candidate": br_cand,
                    "brier_per_trial_control": br_ctrl,
                    "mean_predicted_rate_trial_weighted": mean_pred,
                    "actual_rate_trial_weighted": actual_rate,
                    "calibration_gap_candidate_minus_actual": (
                        None if actual_rate is None else mean_pred - actual_rate
                    ),
                    "paired_week_ci95": _bootstrap_ci(deltas, weeks, draws=draws, seed=seed),
                    "paired_game_ci95_sensitivity": _bootstrap_ci(
                        deltas, games, draws=draws, seed=seed
                    ),
                    "bootstrap": {
                        "draws": draws,
                        "seed": seed,
                        "cluster": "monday_sunday_eastern_week",
                    },
                    "calibration_bins_candidate": _calibration_bins(
                        [(p, ev, den) for _, ev, den, p, _ in scored]
                    ),
                }
            )
            fold_out["channels"][spec.name] = channel_out
        result["folds"][fold] = fold_out
    return result


# --- pilot table loader (real pinned feeds) -----------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_sha256(path: Path, expected_sha256: str, *, label: str) -> None:
    """Fail closed unless ``path`` exists and matches its pinned SHA-256."""
    if not path.exists():
        raise FileNotFoundError(f"{label} not found: {path}")
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"{label} SHA-256 {actual} differs from pin {expected_sha256}: {path}")


def verify_pilot_artifacts(
    pilot_dir: Path,
    expected_manifest_sha256: str,
    *,
    filenames: Sequence[str] = (
        "game.parquet",
        "event.parquet",
        "event_actor.parquet",
        "possession.parquet",
    ),
) -> None:
    """Verify the pilot manifest pin and its listed artifact hashes before reads.

    The manifest itself must match ``expected_manifest_sha256``; each listed
    file (by default the four tables this loader reads: game, event,
    event_actor, possession) must match the SHA-256 recorded in
    ``output_artifacts``. Any mismatch raises before any table is read.
    """
    import json

    manifest_path = pilot_dir / "manifest.json"
    verify_sha256(manifest_path, expected_manifest_sha256, label="pilot manifest")
    manifest = json.loads(manifest_path.read_bytes())
    listed = {str(a["filename"]): str(a["sha256"]) for a in manifest.get("output_artifacts", [])}
    for filename in filenames:
        expected = listed.get(filename)
        if expected is None:
            raise ValueError(f"pilot manifest does not list {filename}: {manifest_path}")
        verify_sha256(pilot_dir / filename, expected, label=f"pilot artifact {filename}")


def resolve_artifact(data_root: Path, season_label: str, artifact_id: str) -> Path:
    """Find a pinned raw archive by ``name@sha256`` under ``raw/<label>/``."""
    name, _, digest = artifact_id.partition("@")
    for candidate in sorted((data_root / "raw" / season_label).glob(f"*/{name}")):
        if _sha256_file(candidate) == digest:
            return candidate
    raise FileNotFoundError(f"no archive {artifact_id!r} under raw/{season_label}")


_FT_ORDINAL_RE = re.compile(r"(\d+)\s+of\s+(\d+)")


def load_ft_evidence(
    data_root: Path, season_label: str, pilot_dir: Path
) -> dict[tuple[str, str], tuple[str, int | None, int | None]]:
    """Shot/FT class plus trip ordinal per (game, source event) from raw archives.

    Class comes from ``bil.models.lebron.luck.classify_v2/classify_v3``; the
    ordinal (``"Free Throw 2 of 2"`` in V2 descriptions, V3 ``subType`` /
    description) identifies the final attempt of a trip
    (``attempt == total``). Technical free throws carry no ordinal.
    """
    import csv
    import io
    import tarfile

    import duckdb

    from bil.models.lebron.luck import classify_v2, classify_v3

    connection = duckdb.connect()
    connection.execute("SET threads = 2")
    connection.execute("SET memory_limit = '2GB'")
    try:
        artifacts = [
            str(row[0])
            for row in connection.execute(
                "SELECT DISTINCT source_refs[1].artifact_id FROM read_parquet(?) "
                "WHERE kind IN ('shot', 'free_throw')",
                [str(pilot_dir / "event.parquet")],
            ).fetchall()
        ]
    finally:
        connection.close()
    evidence: dict[tuple[str, str], tuple[str, int | None, int | None]] = {}
    for artifact_id in artifacts:
        path = resolve_artifact(data_root, season_label, artifact_id)
        with tarfile.open(path, "r:xz") as archive:
            members = [m for m in archive if m.isfile() and m.name.endswith(".csv")]
            if len(members) != 1:
                raise ValueError(f"expected one CSV in {path.name}")
            handle = archive.extractfile(members[0])
            if handle is None:
                raise ValueError(f"unreadable CSV in {path.name}")
            reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8"))
            fields = set(reader.fieldnames or ())
            is_v2 = {"GAME_ID", "EVENTNUM", "EVENTMSGTYPE"} <= fields
            is_v3 = {"gameId", "actionNumber", "isFieldGoal", "shotValue"} <= fields
            if not (is_v2 or is_v3):
                raise ValueError(f"unrecognized play-by-play columns in {path.name}")
            for row in reader:
                if is_v2:
                    game_id = row["GAME_ID"].zfill(10)
                    event_id = row["EVENTNUM"]
                    cls = classify_v2(row)
                    text = " ".join(
                        row.get(column) or ""
                        for column in ("HOMEDESCRIPTION", "VISITORDESCRIPTION")
                    )
                else:
                    game_id = row["gameId"].zfill(10)
                    event_id = row["actionNumber"]
                    cls = classify_v3(row)
                    text = f"{row.get('subType') or ''} {row.get('description') or ''}"
                if cls is None or not game_id.startswith(REGULAR_PREFIX):
                    continue
                attempt: int | None = None
                total: int | None = None
                if cls.startswith("ft"):
                    match = _FT_ORDINAL_RE.search(text)
                    if match is not None:
                        attempt, total = int(match.group(1)), int(match.group(2))
                key = (game_id, event_id)
                value = (cls, attempt, total)
                if key in evidence and evidence[key] != value:
                    raise ValueError(f"conflicting raw FT evidence for {game_id}/{event_id}")
                evidence[key] = value
    return evidence


def load_ft_classes(
    data_root: Path, season_label: str, pilot_dir: Path
) -> dict[tuple[str, str], str]:
    """Shot/FT classes per (game, source event) from the pinned raw archives."""
    return {
        key: cls
        for key, (cls, _attempt, _total) in load_ft_evidence(
            data_root, season_label, pilot_dir
        ).items()
    }


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def load_pilot_counts(
    pilot_dir: Path,
    ft_classes: Mapping[tuple[str, str], str] | None = None,
    ft_evidence: Mapping[tuple[str, str], tuple[str, int | None, int | None]] | None = None,
) -> tuple[dict[tuple[str, str], PilotCounts], dict[str, Any]]:
    """Aggregate pilot event/possession tables into per-team-game counts.

    Counts cover regular-season (``002``) games on stream revision 1.
    Turnover splits and free-throw classes cover all events in the game;
    reboundable misses, trips and continuations cover accepted possessions
    only (their denominators are possession-defined). A missed final free
    throw is identified by trip ordinal evidence (attempt == total); the
    team rebound placeholder that follows a *non-final* miss is excluded
    from every count, denominator and continuation. Returns the counts
    plus a reconciliation diagnostic (unknowns are counted, never hidden).
    """
    import duckdb

    diagnostics: dict[str, Any] = {}
    counts: dict[tuple[str, str], PilotCounts] = {}

    def bucket(game_id: str, team_id: str) -> PilotCounts:
        return counts.setdefault((game_id, team_id), PilotCounts())

    connection = duckdb.connect()
    connection.execute("SET threads = 2")
    connection.execute("SET memory_limit = '2GB'")
    base = _quote(str(pilot_dir))
    for name in ("event", "event_actor", "possession", "game"):
        connection.execute(
            f"CREATE VIEW {name} AS SELECT * FROM read_parquet({_quote(str(pilot_dir / f'{name}.parquet'))})"
        )
    _ = base
    evidence: dict[tuple[str, str], tuple[str, int | None, int | None]] = {}
    if ft_evidence is not None:
        evidence.update(ft_evidence)
    if ft_classes is not None:
        for key, cls in ft_classes.items():
            evidence.setdefault(key, (cls, None, None))
    classes_known = ft_evidence is not None or ft_classes is not None
    connection.execute(
        "CREATE TEMP TABLE cls (game_id VARCHAR, event_id VARCHAR, cls VARCHAR,"
        " attempt_num INTEGER, total_num INTEGER)"
    )
    items = [(game, event, cls, att, tot) for (game, event), (cls, att, tot) in evidence.items()]
    for start in range(0, len(items), 50_000):
        connection.executemany(
            "INSERT INTO cls VALUES (?, ?, ?, ?, ?)", items[start : start + 50_000]
        )

    def fetch(sql: str) -> list[tuple[Any, ...]]:
        return connection.execute(sql).fetchall()

    # Seed a zeroed counts object for every team in an accepted possession.
    for game_id, team_id in fetch(
        "SELECT game_id, offense_team_id FROM possession WHERE status = 'accepted' "
        "AND substr(game_id, 1, 3) = '002' GROUP BY ALL"
    ):
        counts[(str(game_id), str(team_id))] = PilotCounts()
    _zero_seed(counts)

    # Turnovers: steal actor (opponent slot 2) splits live vs dead; a null
    # slot-1 player is a team turnover (counted, attributed by event team).
    for game_id, team_id, live, dead, other_status, team_only in fetch(
        """
        SELECT e.game_id, e.team_id,
          count(*) FILTER (WHERE p.status = 'accepted' AND a2.player_id IS NOT NULL),
          count(*) FILTER (WHERE p.status = 'accepted' AND a2.player_id IS NULL),
          count(*) FILTER (WHERE p.status IS DISTINCT FROM 'accepted'),
          count(*) FILTER (WHERE a1.player_id IS NULL)
        FROM event e
        LEFT JOIN possession p ON p.game_id = e.game_id AND p.stream_revision = e.stream_revision
          AND e.seq BETWEEN p.start_seq AND p.end_seq - 1
        LEFT JOIN event_actor a1 ON a1.game_id = e.game_id AND a1.stream_revision = e.stream_revision
          AND a1.seq = e.seq AND a1.slot = 1
        LEFT JOIN event_actor a2 ON a2.game_id = e.game_id AND a2.stream_revision = e.stream_revision
          AND a2.seq = e.seq AND a2.slot = 2
        WHERE e.kind = 'turnover' AND substr(e.game_id, 1, 3) = '002' AND e.team_id IS NOT NULL
        GROUP BY ALL
        """
    ):
        item = bucket(str(game_id), str(team_id))
        item.tov_live = int(live)
        item.tov_dead = int(dead)
        item.tov_other_status = int(other_status)
        item.tov_team_only = int(team_only)
    diagnostics["turnover_events_no_team"] = int(
        fetch(
            "SELECT count(*) FROM event WHERE kind = 'turnover' AND team_id IS NULL "
            "AND substr(game_id, 1, 3) = '002'"
        )[0][0]
    )

    # Free throws by raw class (all events; technical/flagrant are dead-ball).
    for game_id, team_id, cls, attempts, made in fetch(
        """
        SELECT e.game_id, e.team_id, coalesce(c.cls, 'unknown'), count(*),
          sum(CASE WHEN e.home_delta + e.away_delta > 0 THEN 1 ELSE 0 END)
        FROM event e
        LEFT JOIN cls c ON c.game_id = e.game_id AND c.event_id = e.source_event_id
        WHERE e.kind = 'free_throw' AND substr(e.game_id, 1, 3) = '002' AND e.team_id IS NOT NULL
        GROUP BY ALL
        """
    ):
        item = bucket(str(game_id), str(team_id))
        if cls == "ft":
            item.fta_ordinary = int(attempts)
            item.ftm_ordinary_pilot = int(made)
        elif cls == "ft_technical":
            item.fta_technical = int(attempts)
        elif cls == "ft_flagrant":
            item.fta_flagrant = int(attempts)
        else:
            item.fta_unknown_class = int(attempts)
    for item in counts.values():
        if classes_known:
            # Absence of attempts is a measured zero once classes are known.
            for name in ("fta_ordinary", "fta_technical", "fta_flagrant", "fta_unknown_class"):
                if getattr(item, name) is None:
                    setattr(item, name, 0)
            if item.ftm_ordinary_pilot is None:
                item.ftm_ordinary_pilot = 0
        elif item.fta_unknown_class is None:
            item.fta_unknown_class = 0

    # Accepted-possession event stream with within-possession neighbours.
    connection.execute(
        """
        CREATE TEMP VIEW acc AS
        SELECT e.game_id, e.seq, e.kind, e.team_id, e.home_delta + e.away_delta AS pts,
               p.offense_team_id, p.defense_team_id, p.possession_seq, p.end_reason,
               a1.player_id AS slot1_player, c.cls AS raw_cls,
               c.attempt_num, c.total_num
        FROM event e
        JOIN possession p ON p.game_id = e.game_id AND p.stream_revision = e.stream_revision
          AND e.seq BETWEEN p.start_seq AND p.end_seq - 1
        LEFT JOIN event_actor a1 ON a1.game_id = e.game_id AND a1.stream_revision = e.stream_revision
          AND a1.seq = e.seq AND a1.slot = 1
        LEFT JOIN cls c ON c.game_id = e.game_id AND c.event_id = e.source_event_id
        WHERE p.status = 'accepted' AND substr(e.game_id, 1, 3) = '002'
        """
    )
    connection.execute(
        """
        CREATE TEMP VIEW windowed AS
        SELECT *,
          lag(kind) OVER w AS prev_kind, lag(team_id) OVER w AS prev_team,
          lag(pts) OVER w AS prev_pts, lag(raw_cls) OVER w AS prev_cls,
          lag(attempt_num) OVER w AS prev_attempt, lag(total_num) OVER w AS prev_total,
          lead(kind) OVER w AS next_kind, lead(team_id) OVER w AS next_team,
          lead(seq) OVER w AS next_seq
        FROM acc
        WINDOW w AS (PARTITION BY game_id, possession_seq ORDER BY seq)
        """
    )

    # Reboundable misses: rebound immediately after a missed shot / final FT.
    # The team rebound after a non-final missed FT is a dead-ball placeholder:
    # ordinal evidence (attempt < total) excludes it from every count below.
    rebound_rows = fetch(
        """
        SELECT game_id, offense_team_id, defense_team_id, team_id AS rebound_team,
          prev_kind, prev_cls, prev_attempt, prev_total,
          slot1_player IS NULL AS team_only,
          (next_seq IS NULL) AS is_last,
          CASE WHEN team_id = offense_team_id
                AND NOT ((next_seq IS NULL) AND end_reason = 'defensive_rebound')
               THEN TRUE ELSE FALSE END AS offensive_outcome
        FROM windowed
        WHERE kind = 'rebound' AND prev_pts = 0 AND prev_kind IN ('shot', 'free_throw')
        """
    )
    diagnostics["rebound_rows_after_miss"] = len(rebound_rows)
    diagnostics["rebound_after_heave_or_deadball_ft"] = 0
    diagnostics["nonfinal_placeholder_rebounds_excluded"] = 0
    diagnostics["rebound_after_ft_unknown_or_bad_ordinal"] = 0
    for (
        game_id,
        offense,
        defense,
        rebound_team,
        prev_kind,
        prev_cls,
        prev_attempt,
        prev_total,
        team_only,
        is_last,
        offensive_outcome,
    ) in rebound_rows:
        game_id, offense, defense, rebound_team = (
            str(game_id),
            str(offense),
            str(defense),
            str(rebound_team),
        )
        _ = is_last
        source_kind: str | None = None
        if prev_kind == "shot":
            if prev_cls == "team_heave":
                diagnostics["rebound_after_heave_or_deadball_ft"] += 1
                continue
            source_kind = "fg"
        else:  # prev_kind == 'free_throw'
            if prev_cls != "ft":
                diagnostics["rebound_after_heave_or_deadball_ft"] += 1
                continue
            if prev_attempt is None or prev_total is None or prev_attempt > prev_total:
                diagnostics["rebound_after_ft_unknown_or_bad_ordinal"] += 1
                continue
            if prev_attempt < prev_total:
                diagnostics["nonfinal_placeholder_rebounds_excluded"] += 1
                continue
            source_kind = "ft"
        off_item = bucket(game_id, offense)
        if offensive_outcome:
            field_name = f"reb_{source_kind}_off_{'team' if team_only else 'credited'}"
            setattr(off_item, field_name, (getattr(off_item, field_name) or 0) + 1)
        else:
            field_name = f"reb_{source_kind}_def_{'team' if team_only else 'credited'}"
            setattr(off_item, field_name, (getattr(off_item, field_name) or 0) + 1)
        # By rebounding side (incl-team shares): offense item or defence item.
        if rebound_team == offense:
            target, credited_field, team_field = off_item, "pilot_oreb_credited", "pilot_team_oreb"
        else:
            target = bucket(game_id, defense)
            credited_field, team_field = "pilot_dreb_credited", "pilot_team_dreb"
        credited_field_name = team_field if team_only else credited_field
        setattr(target, credited_field_name, (getattr(target, credited_field_name) or 0) + 1)

    # Misses with no following rebound inside the possession stay unknown.
    # Finality is ordinal evidence (attempt == total), never the next event.
    for game_id, offense, kind, n in fetch(
        """
        SELECT game_id, offense_team_id,
          CASE WHEN kind = 'shot' THEN 'fg' ELSE 'ft_final' END AS bucket_kind,
          count(*)
        FROM windowed
        WHERE pts = 0
          AND ((kind = 'shot' AND coalesce(raw_cls, '') <> 'team_heave')
               OR (kind = 'free_throw' AND raw_cls = 'ft'
                   AND attempt_num IS NOT NULL AND attempt_num = total_num))
          AND coalesce(next_kind, '') <> 'rebound'
        GROUP BY ALL
        """
    ):
        item = bucket(str(game_id), str(offense))
        if kind == "fg":
            item.missed_fg_unknown_outcome = int(n)
        elif kind == "ft_final":
            item.missed_ft_final_unknown_outcome = int(n)
    for game_id, offense, n in fetch(
        """
        SELECT game_id, offense_team_id, count(*) FROM windowed
        WHERE kind = 'free_throw' AND raw_cls = 'ft' AND pts = 0
          AND attempt_num IS NOT NULL AND total_num IS NOT NULL AND attempt_num < total_num
        GROUP BY ALL
        """
    ):
        bucket(str(game_id), str(offense)).nonfinal_missed_ft = int(n)
    diagnostics["ordinary_ft_missed_unknown_ordinal_accepted"] = int(
        fetch(
            "SELECT count(*) FROM windowed WHERE kind = 'free_throw' AND raw_cls = 'ft' "
            "AND pts = 0 AND (attempt_num IS NULL OR total_num IS NULL)"
        )[0][0]
    )

    # Ordinary FT trips inside accepted possessions, grouped by trip ordinal:
    # attempt 1 starts a trip, later attempts continue it regardless of
    # intervening dead-ball events (substitutions, timeouts, placeholder
    # rebounds). And-one = made FG before a 1-of-1 trip; shooting-foul trip =
    # no made FG before; made-FG trips of any other shape are in neither.
    for game_id, offense, trips, and_ones, made_multi in fetch(
        """
        WITH grouped AS (
          SELECT *,
            sum(CASE WHEN kind = 'shot' AND pts > 0 THEN 1 ELSE 0 END)
              OVER (PARTITION BY game_id, possession_seq ORDER BY seq
                    ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS made_fg_before
          FROM windowed
        ), ft AS (
          SELECT *,
            sum(CASE WHEN attempt_num = 1 THEN 1 ELSE 0 END)
              OVER (PARTITION BY game_id, possession_seq, team_id ORDER BY seq
                    ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS trip_no
          FROM grouped
          WHERE kind = 'free_throw' AND raw_cls = 'ft'
            AND attempt_num IS NOT NULL AND total_num IS NOT NULL
        ), trips AS (
          SELECT game_id, offense_team_id, possession_seq, team_id, trip_no,
                 count(*) AS attempts, max(made_fg_before) AS made_before,
                 max(total_num) AS total_att
          FROM ft WHERE trip_no > 0
          GROUP BY ALL
        )
        SELECT game_id, offense_team_id, count(*),
          count(*) FILTER (WHERE coalesce(made_before, 0) = 1 AND attempts = 1 AND total_att = 1),
          count(*) FILTER (WHERE coalesce(made_before, 0) = 1
                             AND NOT (attempts = 1 AND total_att = 1))
        FROM trips GROUP BY ALL
        """
    ):
        item = bucket(str(game_id), str(offense))
        item.and_one_trips = int(and_ones)
        item.shooting_foul_trips = int(trips) - int(and_ones) - int(made_multi)
    diagnostics["ordinary_ft_attempts_orphan_or_unknown_ordinal_accepted"] = int(
        fetch(
            """
            WITH ft AS (
              SELECT game_id, possession_seq, team_id, seq, attempt_num, total_num,
                sum(CASE WHEN attempt_num = 1 THEN 1 ELSE 0 END)
                  OVER (PARTITION BY game_id, possession_seq, team_id ORDER BY seq
                        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS trip_no
              FROM windowed
              WHERE kind = 'free_throw' AND raw_cls = 'ft'
            )
            SELECT count(*) FROM ft
            WHERE attempt_num IS NULL OR total_num IS NULL OR trip_no = 0
            """
        )[0][0]
    )

    # Fouls: committed by the event team; drawn credited to the opponent.
    teams_by_game = {
        str(game_id): (str(home), str(away))
        for game_id, home, away in fetch(
            "SELECT game_id, home_team_id, away_team_id FROM game "
            "WHERE substr(game_id, 1, 3) = '002' AND home_team_id IS NOT NULL "
            "AND away_team_id IS NOT NULL"
        )
    }
    committed: Counter[tuple[str, str]] = Counter()
    for game_id, team_id, n in fetch(
        "SELECT game_id, team_id, count(*) FROM event WHERE kind = 'foul' "
        "AND substr(game_id, 1, 3) = '002' AND team_id IS NOT NULL GROUP BY ALL"
    ):
        committed[(str(game_id), str(team_id))] = int(n)
        bucket(str(game_id), str(team_id)).fouls_committed = int(n)
    for (game_id, team_id), n in committed.items():
        opponent = None
        if game_id in teams_by_game:
            home, away = teams_by_game[game_id]
            opponent = away if team_id == home else home if team_id == away else None
        if opponent is not None:
            item = bucket(game_id, opponent)
            item.fouls_drawn = (item.fouls_drawn or 0) + n
    unmapped_games = sorted({game_id for game_id, _ in counts} - set(teams_by_game))
    diagnostics["foul_games_without_team_mapping"] = unmapped_games
    for (game_id, _team_id), item in counts.items():
        if game_id in unmapped_games:
            item.fouls_drawn = None  # unknown, never a seeded zero

    # Continuation buckets per accepted possession.
    totals: Counter[tuple[str, str]] = Counter()
    for game_id, offense, n in fetch(
        "SELECT game_id, offense_team_id, count(*) FROM possession "
        "WHERE status = 'accepted' AND substr(game_id, 1, 3) = '002' GROUP BY ALL"
    ):
        totals[(str(game_id), str(offense))] = int(n)
    diagnostics["continuation_rows"] = 0
    for game_id, offense, possession_seq, n in fetch(
        """
        SELECT game_id, offense_team_id, possession_seq, count(*)
        FROM windowed
        WHERE kind = 'rebound' AND prev_pts = 0 AND prev_kind IN ('shot', 'free_throw')
          AND (prev_kind = 'shot' AND coalesce(prev_cls, '') <> 'team_heave'
               OR (prev_kind = 'free_throw' AND prev_cls = 'ft'
                   AND prev_attempt IS NOT NULL AND prev_attempt = prev_total))
          AND team_id = offense_team_id
          AND NOT ((next_seq IS NULL) AND end_reason = 'defensive_rebound')
        GROUP BY ALL
        """
    ):
        key = (str(game_id), str(offense))
        item = bucket(*key)
        bucket_index = min(int(n), 3)
        field_name = ("cont_poss_1", "cont_poss_2", "cont_poss_3plus")[bucket_index - 1]
        setattr(item, field_name, (getattr(item, field_name) or 0) + 1)
        diagnostics["continuation_rows"] += 1
    for (game_id, team_id), total in totals.items():
        item = bucket(game_id, team_id)
        accounted = (item.cont_poss_1 or 0) + (item.cont_poss_2 or 0) + (item.cont_poss_3plus or 0)
        item.cont_poss_0 = total - accounted

    # Shot diagnostics (heaves are pilot shots outside the box FGA definition).
    shot_diag: Counter[str] = Counter()
    for cls, n in fetch(
        """
        SELECT coalesce(c.cls, 'unknown'), count(*) FROM event e
        LEFT JOIN cls c ON c.game_id = e.game_id AND c.event_id = e.source_event_id
        WHERE e.kind = 'shot' AND substr(e.game_id, 1, 3) = '002' GROUP BY ALL
        """
    ):
        shot_diag[str(cls)] = int(n)
    diagnostics["shot_classes_regular"] = dict(sorted(shot_diag.items()))
    connection.close()
    return counts, diagnostics


def _zero_seed(counts: dict[tuple[str, str], PilotCounts]) -> None:
    """Replace ``None`` pilot fields with measured zeros for seeded teams.

    Only fields whose absence would otherwise look unsupported: a team with
    accepted possessions in the pilot table has measured zero counts for the
    event families below unless a later aggregate overwrites them; FT class
    fields stay ``None`` until the class query runs (unknown class is data).
    """
    for item in counts.values():
        for name in (
            "tov_live",
            "tov_dead",
            "tov_other_status",
            "tov_team_only",
            "fouls_committed",
            "fouls_drawn",
            "and_one_trips",
            "shooting_foul_trips",
            "missed_fg_unknown_outcome",
            "missed_ft_final_unknown_outcome",
            "nonfinal_missed_ft",
            "reb_fg_off_credited",
            "reb_fg_off_team",
            "reb_fg_def_credited",
            "reb_fg_def_team",
            "reb_ft_off_credited",
            "reb_ft_off_team",
            "reb_ft_def_credited",
            "reb_ft_def_team",
            "pilot_oreb_credited",
            "pilot_team_oreb",
            "pilot_dreb_credited",
            "pilot_team_dreb",
            "cont_poss_0",
            "cont_poss_1",
            "cont_poss_2",
            "cont_poss_3plus",
        ):
            if getattr(item, name) is None:
                setattr(item, name, 0)


def reconciliation_diagnostics(
    rows: Sequence[TeamGameEventRow],
    pilot_diagnostics: Mapping[str, Any],
) -> dict[str, Any]:
    """Box-vs-pilot reconciliation over merged rows (mismatches counted)."""
    out: dict[str, Any] = {"pilot_loader": dict(pilot_diagnostics)}

    def tally(name: str, values: list[int]) -> None:
        out[name] = {
            "team_games": len(values),
            "mismatched_team_games": sum(1 for v in values if v != 0),
            "sum_difference_pilot_minus_box": sum(values),
            "sum_abs_difference": sum(abs(v) for v in values),
        }

    pair = {(r.game_id, r.team_id): r for r in rows}
    tov_diffs: list[int] = []
    fta_diffs: list[int] = []
    oreb_diffs: list[int] = []
    for row in rows:
        pilot = row.pilot
        if None not in (pilot.tov_live, pilot.tov_dead, pilot.tov_other_status, row.tov):
            # Pilot turnover total covers accepted+other-status possessions;
            # rejected games (no pilot rows) appear as all-None and skip.
            assert pilot.tov_live is not None and pilot.tov_dead is not None
            assert pilot.tov_other_status is not None and row.tov is not None
            tov_diffs.append(pilot.tov_live + pilot.tov_dead + pilot.tov_other_status - row.tov)
        class_total = _add(
            pilot.fta_ordinary, pilot.fta_technical, pilot.fta_flagrant, pilot.fta_unknown_class
        )
        if class_total is not None and row.fta is not None:
            fta_diffs.append(class_total - row.fta)
        if row.oreb is not None and pilot.pilot_oreb_credited is not None:
            oreb_diffs.append(pilot.pilot_oreb_credited - row.oreb)
    tally("tov_pilot_events_minus_box", tov_diffs)
    tally("fta_classed_minus_box", fta_diffs)
    tally("oreb_credited_after_misses_minus_box", oreb_diffs)
    out["team_oreb_box_column_present_rows"] = sum(1 for r in rows if r.team_oreb_box is not None)
    out["pilot_missing_rows"] = sum(
        1 for r in rows if "pilot_event_counts_missing" in r.quality_flags
    )
    out["admitted_rows"] = sum(1 for r in rows if r.admitted)
    _ = pair
    return out


def season_coverage(rows: Sequence[TeamGameEventRow]) -> dict[str, Any]:
    """Per-season row/admission/pilot coverage for the evidence report."""
    by_season: dict[str, Any] = {}
    for row in rows:
        entry = by_season.setdefault(
            str(row.season_start_year),
            Counter(),
        )
        entry["team_games"] += 1
        entry["admitted"] += int(row.admitted)
        entry["tier_" + row.tier] += 1
        entry["pilot_present"] += int("pilot_event_counts_missing" not in row.quality_flags)
        entry["fta_unknown_class_events"] += int(row.pilot.fta_unknown_class or 0)
        entry["tov_other_status_events"] += int(row.pilot.tov_other_status or 0)
        entry["miss_unknown_outcome"] += int(
            (row.pilot.missed_fg_unknown_outcome or 0)
            + (row.pilot.missed_ft_final_unknown_outcome or 0)
        )
    games: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        games[str(row.season_start_year)].add(row.game_id)
    return {
        str(year): {**dict(counter), "games": len(games[str(year)])}
        for year, counter in sorted(by_season.items())
    }


__all__ = [
    "BOOTSTRAP_DRAWS",
    "BOOTSTRAP_SEED",
    "CHANNELS",
    "CHANNEL_BY_NAME",
    "PRIMARY_CHANNELS",
    "REGULAR_PREFIX",
    "TIME_BASIS",
    "VERSION",
    "ChannelForecast",
    "ChannelSpec",
    "EventForecast",
    "PilotCounts",
    "StreamCounts",
    "StreamEvent",
    "TeamGameEventRow",
    "account_event_stream",
    "build_event_rows",
    "channel_actual",
    "defense_counts",
    "expected_event_counts",
    "forecast_rows",
    "load_ft_classes",
    "load_ft_evidence",
    "load_pilot_counts",
    "offense_counts",
    "reconstruct_rates",
    "reconciliation_diagnostics",
    "resolve_artifact",
    "retained_possession_foul_trips",
    "safe_rate",
    "score_forecasts",
    "season_coverage",
    "tier_for_season",
    "verify_pilot_artifacts",
    "verify_sha256",
    "with_box_team_oreb",
]
