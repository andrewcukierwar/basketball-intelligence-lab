"""Learned direct-substitution minutes (#543, frozen M12 protocol §3).

One pure candidate arm: at the #170 origin, vacated minutes are reallocated by
direct-substitution shares learned from prior same-team stint transitions,
pooled toward role and team tendencies, instead of #170's proportional
redistribution.  The injury weights are applied exactly once (``a = b * m``),
exactly as in #170; every fallback fails closed to the unchanged proportional
allocation ``P``.  A subbed-off player is a rotation event only -- nothing here
infers injury or a DNP from a historical nonappearance.

Conventions frozen by the protocol (``docs/research/m12-minutes-protocol.md``):

- ``b`` is the #170 rolling baseline (origin roster only, rescaled to 240);
  ``m`` is the frozen status multiplier (Available/unlisted 1.00, Probable
  0.85, Questionable 0.50, Doubtful 0.25, Out 0.00), applied once.
- Direct history ``W_{x->r}`` counts fractional ``1/k`` per (leaver, entrant)
  pair over consecutive same-period stints of the same game/revision, same
  team, with ``|Out| = |In| = k >= 1``.  ``N_x`` sums over *all* receivers,
  including players outside the current receiver set.
- Shares pool direct counts with role/team priors at ``kappa = 10``:
  ``u_{x,r} = W_{x->r} + kappa * q_{x,r}``, ``s = u / sum_R u`` where ``q`` is
  the mean of the role share (historical-tier pool matching the vacated
  player's *current* tier) and the team share, each restricted to the
  receiver set ``R`` and each omitted when its denominator is 0.
- Tiers by minutes per team game: A ``>= 25``, B ``[15, 25)``, C ``(0, 15)``;
  zero minutes has no tier.  Historical tiers come from the 365-day window
  mean ``b_bar``; the current tier selecting the role pool comes from ``b_x``.
- Feasibility: hard cap 48.0 regulation minutes, budget 240.  Any thin
  history, missing receiver set, cap or budget violation emits ``P``
  unchanged with a labelled reason; cold (``b = 0``) players always stay 0.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

KAPPA = 10.0
N_MIN = 20.0
CAP = 48.0
BUDGET = 240.0
BUDGET_TOL = 1e-6
SUPPORT_TOL = 1e-9
HISTORY_DAYS = 365

LABEL_NO_VACANCY = "no_vacancy"
LABEL_THIN_HISTORY = "thin_history"
LABEL_NO_ELIGIBLE_RECEIVER = "no_eligible_receiver"
LABEL_INFEASIBLE_CAP = "infeasible_cap"
LABEL_ROLE_REDISTRIBUTION = "role_redistribution"


def tier_for_minutes(minutes: float) -> str | None:
    """Protocol tier for a minutes-per-team-game value (0 has no tier)."""
    if not math.isfinite(minutes) or minutes < 0:
        raise ValueError("minutes per team game must be finite and non-negative")
    if minutes >= 25.0:
        return "A"
    if minutes >= 15.0:
        return "B"
    if minutes > 0:
        return "C"
    return None


def snap_support(value: float) -> float:
    """Snap tiny floating roundoff in an integral support count to the integer.

    ``N_x`` is mathematically integral (each k-for-k transition contributes
    exactly 1 to its leaver), but repeated ``1/3``/``1/5`` additions and
    window removals can leave e.g. ``19.999999999999996`` for a true 20.
    Only values within ``SUPPORT_TOL`` of an integer are snapped; every
    other value is returned unchanged.  Used consistently by the candidate
    (``role_minutes``) and the dev screen (``evaluate_transition``).
    """
    nearest = round(value)
    return float(nearest) if abs(value - nearest) <= SUPPORT_TOL else value


def _checked_inputs(
    baseline: Mapping[int, float],
    multipliers: Mapping[int, float],
    roster: Sequence[int],
) -> tuple[tuple[int, ...], dict[int, float], dict[int, float]]:
    roster_tuple = tuple(roster)
    if not roster_tuple or len(set(roster_tuple)) != len(roster_tuple):
        raise ValueError("origin roster must be non-empty and duplicate-free")
    roster_set = set(roster_tuple)
    if not set(baseline) <= roster_set:
        raise ValueError("baseline players must lie on the origin roster")
    if not set(multipliers) <= roster_set:
        raise ValueError("multiplier players must lie on the origin roster")
    b: dict[int, float] = {}
    m: dict[int, float] = {}
    for player in roster_tuple:
        value = float(baseline.get(player, 0.0))
        weight = float(multipliers.get(player, 1.0))
        if not math.isfinite(value) or value < 0:
            raise ValueError("baseline minutes must be finite and non-negative")
        if not math.isfinite(weight) or not 0.0 <= weight <= 1.0:
            raise ValueError("availability multipliers must lie in [0, 1]")
        b[player] = value
        m[player] = weight
    return roster_tuple, b, m


def proportional_minutes(
    baseline: Mapping[int, float],
    multipliers: Mapping[int, float],
    roster: Sequence[int],
) -> dict[int, float]:
    """#170 proportional allocation ``P`` (identical arithmetic to `_scale`).

    ``a_i = b_i * m_i`` (weights applied once), then rescaled to 240 over
    positive ``a``; when ``sum(a) == 0`` the baseline itself is returned.
    An all-zero baseline is unavailable (not a forecast) and is rejected.
    """
    _, b, m = _checked_inputs(baseline, multipliers, roster)
    if math.fsum(b.values()) == 0:
        raise ValueError("all-zero baseline is unavailable")
    adjusted = {player: b[player] * m[player] for player in b}
    total = math.fsum(adjusted.values())
    if total == 0:
        return dict(b)
    return {
        player: (value * BUDGET / total if value > 0 else 0.0) for player, value in adjusted.items()
    }


@dataclass(frozen=True)
class DirectHistory:
    """Same-team direct-substitution history over one pinned window.

    ``weights`` is ``W`` keyed by ``(leaver, receiver)``; ``support`` is
    ``N_x`` summed over every receiver (including players now outside the
    receiver set); ``historical_tier`` comes from the window mean ``b_bar``
    in ``build_direct_history``.
    """

    weights: Mapping[tuple[int, int], float] = field(default_factory=dict)
    support: Mapping[int, float] = field(default_factory=dict)
    historical_tier: Mapping[int, str | None] = field(default_factory=dict)
    has_source: bool = True
    skipped_transitions: int = 0


def build_direct_history(
    transitions: Iterable[tuple[Sequence[int], Sequence[int]]],
    historical_bbar: Mapping[int, float],
    *,
    has_source: bool = True,
) -> DirectHistory:
    """Accumulate fractional ``1/k`` pair counts from ``(Out, In)`` transitions.

    Transitions that are not clean k-for-k changes (unequal sizes, empty, or
    duplicated/overlapping players within a side) are skipped and counted in
    ``skipped_transitions``; they never enter ``W`` or ``N``.
    """
    weights: dict[tuple[int, int], float] = defaultdict(float)
    skipped = 0
    leavers: set[int] = set()
    for out_players, in_players in transitions:
        out_set, in_set = set(out_players), set(in_players)
        clean = (
            len(out_set) == len(in_players) == len(out_players) == len(in_set)
            and len(out_set) >= 1
            and not out_set & in_set
        )
        if not clean:
            skipped += 1
            continue
        share = 1.0 / len(in_set)
        leavers.update(out_set)
        for leaving in out_set:
            for entering in in_set:
                weights[leaving, entering] += share
    raw_support: dict[int, float] = defaultdict(float)
    for (leaver, _), count in weights.items():
        raw_support[leaver] += count
    support = {player: snap_support(value) for player, value in raw_support.items()}
    tiers = {
        player: tier_for_minutes(float(historical_bbar.get(player, 0.0))) for player in leavers
    }
    return DirectHistory(
        weights=dict(weights),
        support=dict(support),
        historical_tier=tiers,
        has_source=has_source,
        skipped_transitions=skipped,
    )


@dataclass(frozen=True)
class ShareSums:
    """Receiver-keyed role/team numerators precomputed for one history."""

    team: Mapping[int, float]
    role_by_tier: Mapping[str, Mapping[int, float]]


def share_sums(history: DirectHistory) -> ShareSums:
    team: dict[int, float] = defaultdict(float)
    role: dict[str, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for (leaver, receiver), count in history.weights.items():
        team[receiver] += count
        tier = history.historical_tier.get(leaver)
        if tier is not None:
            role[tier][receiver] += count
    return ShareSums(team=dict(team), role_by_tier={t: dict(v) for t, v in role.items()})


def substitution_shares(
    vacated: int,
    *,
    baseline_minutes: float,
    receivers: Iterable[int],
    history: DirectHistory,
    sums: ShareSums | None = None,
) -> dict[int, float] | None:
    """``s_{x,.}`` over ``receivers`` for one vacated player, or ``None``.

    ``None`` means ``sum_R u_x == 0`` (or the vacated player has ``b_x == 0``
    and therefore no current tier): the share is undefined and the caller
    must fall back.  ``q`` is the mean of the role and team shares, each
    restricted to ``receivers`` and omitted when its denominator is 0.
    """
    current_tier = tier_for_minutes(baseline_minutes)
    if current_tier is None:
        return None
    receiver_tuple = tuple(dict.fromkeys(receivers))
    if sums is None:
        sums = share_sums(history)
    role_num = sums.role_by_tier.get(current_tier, {})
    role_den = math.fsum(role_num.get(r, 0.0) for r in receiver_tuple)
    team_den = math.fsum(sums.team.get(r, 0.0) for r in receiver_tuple)
    unnormalized: dict[int, float] = {}
    for receiver in receiver_tuple:
        terms: list[float] = []
        if role_den > 0:
            terms.append(role_num.get(receiver, 0.0) / role_den)
        if team_den > 0:
            terms.append(sums.team.get(receiver, 0.0) / team_den)
        prior = math.fsum(terms) / len(terms) if terms else 0.0
        unnormalized[receiver] = history.weights.get((vacated, receiver), 0.0) + KAPPA * prior
    total = math.fsum(unnormalized.values())
    if total <= 0:
        return None
    return {receiver: value / total for receiver, value in unnormalized.items()}


@dataclass(frozen=True)
class PlayerAllocation:
    """Per-player diagnostics emitted for every origin-roster player."""

    player_id: int
    baseline: float
    multiplier: float
    adjusted: float
    proportional: float
    candidate: float | None
    emitted: float
    tier: str | None
    increment: float
    support: float


@dataclass(frozen=True)
class RoleMinutes:
    """Candidate-arm result: emitted minutes plus fallback diagnostics."""

    label: str
    allocations: tuple[PlayerAllocation, ...]
    proportional: Mapping[int, float]
    candidate: Mapping[int, float] | None
    receivers: frozenset[int]
    vacancies: Mapping[int, float]
    shares: Mapping[tuple[int, int], float]
    emitted: Mapping[int, float]


def role_minutes(
    baseline: Mapping[int, float],
    multipliers: Mapping[int, float],
    roster: Sequence[int],
    history: DirectHistory,
) -> RoleMinutes:
    """Apply protocol §3 once to frozen ``b``/``m`` and pinned direct history.

    Fallback precedence: ``no_vacancy`` > ``no_eligible_receiver`` >
    ``thin_history`` > ``infeasible_cap`` > ``role_redistribution``.  Every
    fallback emits the unchanged proportional ``P``; the would-be candidate
    is retained (``candidate``/``PlayerAllocation.candidate``) only where it
    was computed.  A ``role_redistribution`` label is emitted only after the
    scorer assertions (240 budget, 48 cap, increments only on receivers,
    downgraded players exactly ``a_i``) pass.
    """
    roster_tuple, b, m = _checked_inputs(baseline, multipliers, roster)
    baseline_total = math.fsum(b.values())
    if baseline_total == 0:
        raise ValueError("all-zero baseline is unavailable")
    if abs(baseline_total - BUDGET) > BUDGET_TOL:
        raise ValueError("frozen baseline must be rescaled to 240 regulation minutes")
    adjusted = {player: b[player] * m[player] for player in roster_tuple}
    adjusted_total = math.fsum(adjusted.values())
    if adjusted_total == 0:
        proportional = dict(b)
    else:
        proportional = {
            player: (value * BUDGET / adjusted_total if value > 0 else 0.0)
            for player, value in adjusted.items()
        }
    vacancies = {
        player: b[player] - adjusted[player]
        for player in roster_tuple
        if b[player] - adjusted[player] > 0
    }
    receivers = frozenset(player for player in roster_tuple if m[player] == 1.0 and b[player] > 0)

    label: str
    candidate: dict[int, float] | None = None
    shares: dict[tuple[int, int], float] = {}
    if not vacancies:
        label = LABEL_NO_VACANCY
    elif not receivers:
        label = LABEL_NO_ELIGIBLE_RECEIVER
    elif not history.has_source or any(
        snap_support(history.support.get(player, 0.0)) < N_MIN for player in vacancies
    ):
        label = LABEL_THIN_HISTORY
    else:
        sums = share_sums(history)
        per_vacated: dict[int, dict[int, float]] = {}
        undefined = False
        for player in vacancies:
            share = substitution_shares(
                player,
                baseline_minutes=b[player],
                receivers=receivers,
                history=history,
                sums=sums,
            )
            if share is None:
                undefined = True
                break
            per_vacated[player] = share
        if undefined:
            label = LABEL_THIN_HISTORY
        else:
            would_be = dict(adjusted)
            for player, share in per_vacated.items():
                shares.update(((player, receiver), value) for receiver, value in share.items())
                for receiver, value in share.items():
                    would_be[receiver] += vacancies[player] * value
            candidate = would_be
            if (
                any(value > CAP for value in would_be.values())
                or abs(math.fsum(would_be.values()) - BUDGET) > BUDGET_TOL
            ):
                label = LABEL_INFEASIBLE_CAP
            else:
                _assert_candidate(would_be, adjusted, receivers, m)
                label = LABEL_ROLE_REDISTRIBUTION

    emitted_core = candidate if label == LABEL_ROLE_REDISTRIBUTION and candidate else proportional
    allocations = tuple(
        PlayerAllocation(
            player_id=player,
            baseline=b[player],
            multiplier=m[player],
            adjusted=adjusted[player],
            proportional=proportional[player],
            candidate=candidate[player] if candidate is not None else None,
            emitted=emitted_core[player],
            tier=tier_for_minutes(b[player]),
            increment=(
                candidate[player] - adjusted[player]
                if label == LABEL_ROLE_REDISTRIBUTION and candidate is not None
                else 0.0
            ),
            support=snap_support(history.support.get(player, 0.0)),
        )
        for player in roster_tuple
    )
    return RoleMinutes(
        label=label,
        allocations=allocations,
        proportional=dict(proportional),
        candidate=dict(candidate) if candidate is not None else None,
        receivers=receivers,
        vacancies=dict(vacancies),
        shares=dict(shares),
        emitted={row.player_id: row.emitted for row in allocations},
    )


def _assert_candidate(
    candidate: Mapping[int, float],
    adjusted: Mapping[int, float],
    receivers: frozenset[int],
    multipliers: Mapping[int, float],
) -> None:
    if abs(math.fsum(candidate.values()) - BUDGET) > BUDGET_TOL:
        raise AssertionError("candidate minutes violate the 240 budget")
    for player, value in candidate.items():
        if not 0.0 <= value <= CAP:
            raise AssertionError("candidate minutes violate the 48 cap")
        if player not in receivers and value != adjusted[player]:
            raise AssertionError("non-receivers must keep exactly a_i")
        if multipliers[player] < 1.0 and value != adjusted[player]:
            raise AssertionError("downgraded players must keep exactly a_i")


# --- Stint records, direct transitions, loader clock selection --------------------


@dataclass(frozen=True)
class StintRecord:
    """One canonical stint with both teams' player ids (ints)."""

    game_id: str
    stream_revision: int
    stint_seq: int
    period: int
    start_elapsed_ms: int
    home_players: tuple[int, ...]
    away_players: tuple[int, ...]


@dataclass(frozen=True)
class DirectTransition:
    """One team's leaving/entering sets between consecutive same-period stints."""

    game_id: str
    stream_revision: int
    period: int
    stint_seq: int
    start_elapsed_ms: int
    side: str
    out_players: tuple[int, ...]
    in_players: tuple[int, ...]
    pre_lineup: tuple[int, ...]


def direct_transitions(stints: Sequence[StintRecord]) -> tuple[DirectTransition, ...]:
    """Extract per-team Out->In changes between consecutive same-period stints.

    ``stints`` must be one game/revision; interperiod changes are excluded.
    Consecutiveness requires ``stint_seq`` to advance by exactly 1: a gap
    (or duplicate) breaks the pair so a substitution is never invented
    across missing stints.  The pinned reviewed ledgers are contiguous in
    ``stint_seq`` per game/revision (verified on 2022-23..2025-26 for this
    guard).  Unequal-size changes are still emitted (consumers count/skip
    them) so a malformed boundary cannot silently vanish from a denominator.
    """
    ordered = sorted(stints, key=lambda row: row.stint_seq)
    if len({(row.game_id, row.stream_revision) for row in ordered}) > 1:
        raise ValueError("direct transitions require one game and stream revision")
    emitted: list[DirectTransition] = []
    for previous, current in zip(ordered, ordered[1:], strict=False):
        if current.stint_seq != previous.stint_seq + 1:
            continue
        if current.period != previous.period:
            continue
        for side, before, after in (
            ("home", previous.home_players, current.home_players),
            ("away", previous.away_players, current.away_players),
        ):
            out_players = tuple(sorted(set(before) - set(after)))
            in_players = tuple(sorted(set(after) - set(before)))
            if out_players or in_players:
                emitted.append(
                    DirectTransition(
                        game_id=current.game_id,
                        stream_revision=current.stream_revision,
                        period=current.period,
                        stint_seq=current.stint_seq,
                        start_elapsed_ms=current.start_elapsed_ms,
                        side=side,
                        out_players=out_players,
                        in_players=in_players,
                        pre_lineup=tuple(before),
                    )
                )
    return tuple(emitted)


@dataclass(frozen=True)
class GameRecord:
    game_id: str
    game_date: date
    season_type: str
    home_team_id: str
    away_team_id: str
    revision: int


@dataclass(frozen=True)
class StreamRecord:
    game_id: str
    revision: int
    official_game_revision: int
    available_at: datetime | None
    observed_date: date | None
    complete: bool
    quality: str


def is_regular_game(game: GameRecord) -> bool:
    return game.season_type == "regular" and game.game_id.startswith("002")


def _clocked(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("stream availability clocks must include a timezone")
    return value


def prospective_stream(streams: Iterable[StreamRecord], origin: datetime) -> StreamRecord | None:
    """Latest complete/accepted revision with ``available_at <= origin``.

    This is the §3.1 prospective loader rule: availability is enforced here,
    so a later revision (``available_at > origin``) can never leak into an
    earlier origin's history.  Ties on the clock resolve to the higher
    revision number.
    """
    eligible: list[tuple[datetime, int, StreamRecord]] = []
    for row in streams:
        if not (row.complete and row.quality == "accepted" and row.available_at is not None):
            continue
        seen = _clocked(row.available_at)
        if seen <= origin:
            eligible.append((seen, row.revision, row))
    if not eligible:
        return None
    return max(eligible, key=lambda item: (item[0], item[1]))[2]


def proxy_stream(streams: Iterable[StreamRecord], dev_date: date) -> StreamRecord | None:
    """Latest complete/accepted revision with ``observed_date < dev_date``.

    Retrospective §5 proxy only: historical bulk captures postdate their
    games, so ``observed_date`` is a stand-in clock and never claims
    prospective as-of validity.
    """
    eligible: list[tuple[date, int, StreamRecord]] = []
    for row in streams:
        if not (row.complete and row.quality == "accepted" and row.observed_date is not None):
            continue
        if row.observed_date < dev_date:
            eligible.append((row.observed_date, row.revision, row))
    if not eligible:
        return None
    return max(eligible, key=lambda item: (item[0], item[1]))[2]


def in_history_window(game_date: date, origin_date: date) -> bool:
    """365-day retrospective window ``[origin_date - 365d, origin_date)``."""
    return origin_date.toordinal() - HISTORY_DAYS <= game_date.toordinal() < origin_date.toordinal()


EASTERN = ZoneInfo("America/New_York")


def build_prospective_history(
    games: Sequence[GameRecord],
    streams: Sequence[StreamRecord],
    stints: Sequence[StintRecord],
    *,
    team_id: str,
    origin: datetime,
    historical_bbar: Mapping[int, float],
) -> DirectHistory:
    """Join supplied #484 game/stream/stint records into §3 history at ``origin``.

    Minimal pure builder (no I/O, no collection): per game it selects, via
    ``prospective_stream``, the latest complete/accepted revision with
    ``available_at <= origin``, joins it to the game row at its official
    revision, keeps regular-season (``002``) games for ``team_id`` with
    Eastern ``game_date`` in ``[origin_date - 365d, origin_date)``, extracts
    that team's direct transitions from the selected revision's stints, and
    accumulates them with ``build_direct_history`` against the supplied
    historical ``b_bar``.  Later revisions, future/same-day games, incomplete
    or non-accepted streams, and other teams' games cannot contribute.

    Ambiguous evidence is rejected rather than resolved: duplicate game
    records, a tied latest stream revision, a selected stream whose official
    game revision was not supplied, duplicate ``stint_seq`` within the
    selected revision, or a game listing ``team_id`` as both sides.

    There is currently **no live rolling #484 ledger** for a prospective
    season (protocol §7): the historical bulk captures carry
    ``available_at`` after their historical origins, so at a historical
    origin this builder correctly joins no games (``has_source=False``) and
    the candidate falls back thin.  Prospective use awaits independently
    ready rolling ledgers (#544); nothing here collects or installs data.
    """
    origin = _clocked(origin)
    if not team_id:
        raise ValueError("prospective history requires a team")
    for value in historical_bbar.values():
        if not math.isfinite(value) or value < 0:
            raise ValueError("historical b_bar minutes must be finite and non-negative")
    origin_date = origin.astimezone(EASTERN).date()

    game_by_key: dict[tuple[str, int], GameRecord] = {}
    for game in games:
        key = (game.game_id, game.revision)
        if key in game_by_key:
            raise ValueError(f"duplicate game record for {key}")
        game_by_key[key] = game
    streams_by_game: dict[str, list[StreamRecord]] = defaultdict(list)
    for stream in streams:
        streams_by_game[stream.game_id].append(stream)
    stints_by_key: dict[tuple[str, int], list[StintRecord]] = defaultdict(list)
    for stint in stints:
        stints_by_key[stint.game_id, stint.stream_revision].append(stint)

    transitions: list[tuple[tuple[int, ...], tuple[int, ...]]] = []
    joined_games = 0
    for game_id in sorted(streams_by_game):
        rows = streams_by_game[game_id]
        selected = prospective_stream(rows, origin)
        if selected is None:
            continue
        seen_at = _clocked(selected.available_at) if selected.available_at is not None else None
        winners = {
            row
            for row in rows
            if row.complete
            and row.quality == "accepted"
            and row.available_at is not None
            and _clocked(row.available_at) == seen_at
            and row.revision == selected.revision
        }
        if len(winners) > 1:
            raise ValueError(f"ambiguous stream revision tie for {game_id} at origin")
        joined_game = game_by_key.get((game_id, selected.official_game_revision))
        if joined_game is None:
            raise ValueError(
                f"stream {game_id} revision {selected.revision} joins missing game "
                f"revision {selected.official_game_revision}"
            )
        if not is_regular_game(joined_game):
            continue
        if not in_history_window(joined_game.game_date, origin_date):
            continue
        if joined_game.home_team_id == team_id and joined_game.away_team_id == team_id:
            raise ValueError(f"game {game_id} lists team {team_id} as both sides")
        if team_id not in (joined_game.home_team_id, joined_game.away_team_id):
            continue
        side = "home" if joined_game.home_team_id == team_id else "away"
        joined_games += 1
        game_stints = tuple(stints_by_key.get((game_id, selected.revision), ()))
        if len({row.stint_seq for row in game_stints}) != len(game_stints):
            raise ValueError(f"duplicate stint_seq in selected revision of {game_id}")
        for transition in direct_transitions(game_stints):
            if transition.side == side:
                transitions.append((transition.out_players, transition.in_players))
    return build_direct_history(transitions, historical_bbar, has_source=joined_games > 0)
