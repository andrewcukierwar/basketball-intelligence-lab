"""Pregame shot mix, conditional conversion and reconstructed eFG% (#554).

Retrospective development replay under ``docs/research/m12-contract.md`` and
the #554 acceptance criteria. This module is new issue-specific code; it does
not modify any frozen module. It predicts, for one regular-season (``002``)
team-game, the attempt shares over rim / midrange / three / unknown and the
conditional make probabilities by zone, then reconstructs eFG% from predicted
made twos and threes. A later issue (#556) can reuse the keyed predictions and
the named controls/fallbacks produced here.

Timing contract (the part that is easy to get wrong):

* The shared key is ``(game_id, team_id)`` with a daily origin at Eastern
  midnight on ``game_date`` (``bil.evaluation.eligibility.eastern_origin``).
  A prior game contributes only when ``game_date < target game_date`` **and**
  ``observed_date < target game_date`` (strictly earlier played dates, as in
  the contract's daily rule). Same-day games never contribute to each other.
* Shot charts come from the pinned #485 features-v2.1 snapshot
  (``features-v2-1-audited``). Its ``observed_date`` in the historical pin is
  a retrospective proxy (it equals ``game_date``); every output of this
  module is therefore labelled ``retrospective_proxy_development`` and is
  never presented as witnessed pregame availability.
* #485 expected points: a shot's ``xfg``/``xpts`` in season ``S`` was fit
  only on prior canonical regular seasons with ``observed_date`` before
  ``July 1 of min(S, 2023)`` (see ``bil.features.pbp.build_season``). So a
  *prior* game's xFG is legitimately earlier-only, but it is a
  season-level model frozen before that season (and stale for 2023+ seasons,
  whose training is capped at 2023-07-01). Current-game xFG and actual shot
  location never enter the pregame path; expected points are used only as a
  separate, never-tuned arm built from strictly prior games, and the adapter
  zeroes a season's xFG sums when its manifest ``training_before`` does not
  match that rule. The arm uses prior mean ``xfg``; ``xpts`` sums are carried
  in ``ZoneCounts`` for provenance only and are not used in any rate.
* Hash limitation: verifying ``shot.parquet`` against its sibling features
  manifest proves internal consistency only (the manifest is
  self-referential for the shot file). The external anchor is the manifest's
  ``pilot_manifest_sha256`` checked against the registered
  ``season_sources()`` lineage; the CLI also records each manifest's own
  SHA-256 in the evidence JSON so a reviewer can pin them externally.
* Team heaves (``shot_class == 'team_heave'`` in the 2025-26 Silver pin) are
  not box field-goal attempts: they carry no zone/make/xFG and are counted
  separately, never in mix or conversion denominators. Every other chart
  attempt is kept, including unmapped ones in the explicit ``unknown``
  bucket, so gains cannot come from excluding unmatched attempts.

Shrinkage and blending are frozen rules (no tuning on outcomes): group mix,
conversion and three-fraction are shrunk toward the lagged league component
with fixed pseudo-attempt priors; the combined component is the equal-weight
average of the shrunk team-offense and opponent-defense components; the xFG
arm blends that conversion 50/50 with the shrunk prior mean-xFG component.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import resource
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

VERSION = "m12-shooting-issue-554-v1"
EVIDENCE_LABEL = "retrospective_proxy_development"
PROB_FLOOR = 1e-12
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535

ZONES = ("rim", "midrange", "three", "unknown")
ARM_ORDER = (
    "lagged_league",
    "lagged_team",
    "mix_only",
    "conversion_only",
    "combined",
    "combined_xfg",
    "box_only_lagged_league",
    "box_only_lagged_team",
    "box_only_combined",
    # Exploratory diagnostics added after review (da00d5f): strictly
    # prior-season box controls. The original arms above are unchanged.
    "prior_season_box_league",
    "prior_season_box_team",
)
# Chart zone -> supported category. Location-based and frozen; zone/three
# anomalies (a handful of rows) are absorbed by the empirical within-zone
# three fraction instead of being dropped or reclassified by outcome.
_CHART_ZONE_CATEGORY = {
    "Restricted Area": "rim",
    "In The Paint (Non-RA)": "midrange",
    "Mid-Range": "midrange",
    "Left Corner 3": "three",
    "Right Corner 3": "three",
    "Above the Break 3": "three",
}
# Emergency-only rates used when there is no prior history of any kind. The
# real-data CLI asserts these are never used on the pinned evaluation folds.
DEFAULT_MIX = (0.32, 0.27, 0.39, 0.02)
DEFAULT_CONV = (0.62, 0.42, 0.355, 0.35)
DEFAULT_THREE_FRAC = (0.0, 0.0, 1.0, 0.25)
# Frozen box-only league split of two-point attempts when no chart league
# exists anywhere. Flagged whenever used; unused on the pinned folds.
FALLBACK_RIM_SHARE_OF_TWOS = 0.5

EVAL_SEASONS = (2021, 2022, 2023, 2024, 2025)
SLICES: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("dev_2021_22", (2021,)),
    ("dev_2022_23", (2022,)),
    ("dev_pooled", (2021, 2022)),
    ("gold_2023_24", (2023,)),
    ("gold_2024_25", (2024,)),
    ("gold_pooled", (2023, 2024)),
    ("silver_2025_26", (2025,)),
)
# Box pins are reused, not re-declared here: ``bil.models.lebron.luck.BOX_PINS``
# maps each season start year to (snapshot, player-log SHA-256, team-log
# SHA-256). The CLI verifies the actual team-log file hash against that pin
# before loading it (fail closed); a filename alone never implies a pin.
FEATURES_DIRNAME = "features-v2-1-audited"


def eastern_cutoff(game_date: date) -> datetime:
    """Daily origin: midnight America/New_York on ``game_date``, in UTC."""
    from bil.evaluation.eligibility import eastern_origin

    return eastern_origin(game_date)


def monday_week(day: date) -> date:
    """Monday of the Eastern calendar week containing ``day``."""
    return day - timedelta(days=day.weekday())


def chart_category(zone: str | None) -> str:
    """Map a #485 chart zone string to rim/midrange/three/unknown (frozen)."""
    if zone is None:
        return "unknown"
    return _CHART_ZONE_CATEGORY.get(zone, "unknown")


@dataclass(frozen=True)
class ShootingConfig:
    """Frozen shrinkage/blending rules. None of these is tuned on outcomes."""

    mix_prior_attempts: float = 250.0
    conv_prior_attempts: float = 100.0
    three_prior_attempts: float = 100.0
    xfg_prior_attempts: float = 100.0
    offense_weight: float = 0.5
    xfg_weight: float = 0.5
    prob_floor: float = PROB_FLOOR


@dataclass(frozen=True)
class ZoneCounts:
    """Per-zone attempt/make/three/xFG counts for one team-game or group."""

    att: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    made: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    three_att: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    xfg_att: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    xfg_sum: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    xpts_sum: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)
    # Attempts whose chart outcome is unknown (unmatched #485 rows). They
    # stay in attempt/mix denominators, never in conversion denominators.
    made_unknown: tuple[float, ...] = (0.0, 0.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        for name in ("att", "made", "three_att", "xfg_att", "xfg_sum", "xpts_sum", "made_unknown"):
            values = getattr(self, name)
            if len(values) != 4 or any(v < 0 for v in values):
                raise ValueError(f"ZoneCounts.{name} must be 4 nonnegative values")
        if any(m > a + 1e-9 for m, a in zip(self.made, self.att, strict=True)):
            raise ValueError("ZoneCounts made exceeds attempts")
        if any(t > a + 1e-9 for t, a in zip(self.three_att, self.att, strict=True)):
            raise ValueError("ZoneCounts three attempts exceed attempts")
        if any(
            m + u > a + 1e-9 for m, u, a in zip(self.made, self.made_unknown, self.att, strict=True)
        ):
            raise ValueError("ZoneCounts made + made_unknown exceeds attempts")

    @property
    def total_att(self) -> float:
        return float(sum(self.att))

    @property
    def known_att(self) -> tuple[float, ...]:
        return tuple(a - u for a, u in zip(self.att, self.made_unknown, strict=True))


@dataclass
class _ZoneAcc:
    att: list[float] = field(default_factory=lambda: [0.0] * 4)
    made: list[float] = field(default_factory=lambda: [0.0] * 4)
    three_att: list[float] = field(default_factory=lambda: [0.0] * 4)
    xfg_att: list[float] = field(default_factory=lambda: [0.0] * 4)
    xfg_sum: list[float] = field(default_factory=lambda: [0.0] * 4)
    xpts_sum: list[float] = field(default_factory=lambda: [0.0] * 4)
    made_unknown: list[float] = field(default_factory=lambda: [0.0] * 4)

    def add_zone_counts(self, other: ZoneCounts) -> None:
        for target, values in (
            (self.att, other.att),
            (self.made, other.made),
            (self.three_att, other.three_att),
            (self.xfg_att, other.xfg_att),
            (self.xfg_sum, other.xfg_sum),
            (self.xpts_sum, other.xpts_sum),
            (self.made_unknown, other.made_unknown),
        ):
            for i, value in enumerate(values):
                target[i] += value

    def freeze(self) -> ZoneCounts:
        return ZoneCounts(
            att=tuple(self.att),
            made=tuple(self.made),
            three_att=tuple(self.three_att),
            xfg_att=tuple(self.xfg_att),
            xfg_sum=tuple(self.xfg_sum),
            xpts_sum=tuple(self.xpts_sum),
            made_unknown=tuple(self.made_unknown),
        )


@dataclass(frozen=True)
class ChartTeamGame:
    """Aggregated chart attempts for one side of one game (history row)."""

    game_id: str
    team_id: str
    opp_team_id: str | None
    season_start_year: int | None
    game_date: date
    observed_date: date
    counts: ZoneCounts
    team_heave_attempts: int = 0


@dataclass(frozen=True)
class BoxCounts:
    """Two/three box counts for one side or group (no chart zones)."""

    fga: int = 0
    fgm: int = 0
    fg3a: int = 0
    fg3m: int = 0

    def __post_init__(self) -> None:
        if min(self.fga, self.fgm, self.fg3a, self.fg3m) < 0:
            raise ValueError("BoxCounts must be nonnegative")
        if self.fgm > self.fga or self.fg3a > self.fga or self.fg3m > self.fgm:
            raise ValueError("BoxCounts inconsistent: makes exceed attempts")


@dataclass(frozen=True)
class BoxHistoryRow:
    """One prior box team-game (fallback history). ``observed_date`` is None
    in the historical pins (played date only); eligibility then uses the
    played date, always labelled retrospective."""

    game_id: str
    team_id: str
    opp_team_id: str | None
    season_start_year: int | None
    game_date: date
    observed_date: date | None
    counts: BoxCounts


@dataclass(frozen=True)
class TeamGameKey:
    """Shared prediction/scoring key: canonical game, team, Eastern date."""

    game_id: str
    team_id: str
    opp_team_id: str | None
    season_start_year: int | None
    game_date: date


@dataclass(frozen=True)
class Component:
    """One shrunk mix/conversion component over the four zones."""

    mix: tuple[float, ...]
    conv: tuple[float, ...]
    three_frac: tuple[float, ...]
    xfg_conv: tuple[float, ...] | None
    prior_attempts: float


@dataclass(frozen=True)
class BoxComponent:
    """Box-only two/three component, also expanded to zone tuples."""

    two_share: float
    three_share: float
    conv_two: float
    conv_three: float
    pred_efg: float
    zone_mix: tuple[float, ...]
    zone_conv: tuple[float, ...]
    zone_three_frac: tuple[float, ...]
    prior_attempts: float
    used_fallback_two_split: bool = False


@dataclass(frozen=True)
class ArmPrediction:
    name: str
    mix: tuple[float, ...]
    conv: tuple[float, ...]
    three_frac: tuple[float, ...]
    pred_efg: float
    pred_made_two_rate: float
    pred_made_three_rate: float


@dataclass(frozen=True)
class ShootingPrediction:
    """Keyed pregame prediction with named controls and fallback components."""

    game_id: str
    team_id: str
    opp_team_id: str | None
    season_start_year: int | None
    game_date: date
    cutoff_utc: datetime
    evidence_label: str
    arms: tuple[ArmPrediction, ...]
    league: Component | None
    team: Component | None
    opponent: Component | None
    combined: Component | None
    box_league: BoxComponent | None
    box_team: BoxComponent | None
    box_combined: BoxComponent | None
    prior_season_box_league: BoxComponent | None
    prior_season_box_team: BoxComponent | None
    league_chart_attempts: float
    team_chart_attempts: float
    opponent_chart_attempts: float
    team_xfg_coverage: float | None
    flags: tuple[str, ...]

    def arm(self, name: str) -> ArmPrediction:
        for item in self.arms:
            if item.name == name:
                return item
        raise KeyError(name)


def _clip01(value: float) -> float:
    return min(1.0, max(0.0, value))


def _league_component(counts: ZoneCounts) -> Component | None:
    total = counts.total_att
    if total <= 0:
        return None
    mix = tuple(a / total for a in counts.att)
    known_total = sum(counts.known_att)
    overall_conv = sum(counts.made) / known_total if known_total > 0 else 0.0
    conv = tuple(
        made / att if att > 0 else overall_conv
        for att, made in zip(counts.known_att, counts.made, strict=True)
    )
    overall_three = sum(counts.three_att) / known_total if known_total > 0 else 0.0
    three_frac = tuple(
        t / att if att > 0 else overall_three
        for att, t in zip(counts.known_att, counts.three_att, strict=True)
    )
    xfg_total_att = sum(counts.xfg_att)
    xfg_conv: tuple[float, ...] | None = None
    if xfg_total_att > 0:
        overall_xfg = sum(counts.xfg_sum) / xfg_total_att
        xfg_conv = tuple(
            s / a if a > 0 else overall_xfg
            for a, s in zip(counts.xfg_att, counts.xfg_sum, strict=True)
        )
    return Component(
        mix=mix, conv=conv, three_frac=three_frac, xfg_conv=xfg_conv, prior_attempts=total
    )


def _group_component(counts: ZoneCounts, league: Component, config: ShootingConfig) -> Component:
    total = counts.total_att
    mix_raw = [
        (a + config.mix_prior_attempts * lm) / (total + config.mix_prior_attempts)
        for a, lm in zip(counts.att, league.mix, strict=True)
    ]
    mix_sum = sum(mix_raw)
    mix = tuple(v / mix_sum for v in mix_raw) if mix_sum > 0 else league.mix
    conv = tuple(
        _clip01((m + config.conv_prior_attempts * lc) / (a + config.conv_prior_attempts))
        for a, m, lc in zip(counts.known_att, counts.made, league.conv, strict=True)
    )
    three_frac = tuple(
        _clip01((t + config.three_prior_attempts * lt) / (a + config.three_prior_attempts))
        for a, t, lt in zip(counts.known_att, counts.three_att, league.three_frac, strict=True)
    )
    xfg_conv: tuple[float, ...] | None = None
    if league.xfg_conv is not None:
        xfg_conv = tuple(
            _clip01((s + config.xfg_prior_attempts * lx) / (a + config.xfg_prior_attempts))
            for a, s, lx in zip(counts.xfg_att, counts.xfg_sum, league.xfg_conv, strict=True)
        )
    return Component(
        mix=mix, conv=conv, three_frac=three_frac, xfg_conv=xfg_conv, prior_attempts=total
    )


def _blend_components(first: Component, second: Component, offense_weight: float) -> Component:
    w = offense_weight

    def avg(a: tuple[float, ...], b: tuple[float, ...]) -> tuple[float, ...]:
        return tuple(w * x + (1.0 - w) * y for x, y in zip(a, b, strict=True))

    mix_sum = sum(avg(first.mix, second.mix))
    mix = tuple(v / mix_sum for v in avg(first.mix, second.mix)) if mix_sum > 0 else first.mix
    xfg_conv: tuple[float, ...] | None = None
    if first.xfg_conv is not None and second.xfg_conv is not None:
        xfg_conv = avg(first.xfg_conv, second.xfg_conv)
    elif first.xfg_conv is not None:
        xfg_conv = first.xfg_conv
    elif second.xfg_conv is not None:
        xfg_conv = second.xfg_conv
    return Component(
        mix=mix,
        conv=avg(first.conv, second.conv),
        three_frac=avg(first.three_frac, second.three_frac),
        xfg_conv=xfg_conv,
        prior_attempts=min(first.prior_attempts, second.prior_attempts),
    )


def _box_component(
    counts: BoxCounts,
    league_counts: BoxCounts | None,
    league_chart: Component | None,
    config: ShootingConfig,
    *,
    shrink: bool,
) -> BoxComponent | None:
    if counts.fga <= 0 and (league_counts is None or league_counts.fga <= 0):
        return None
    if shrink and league_counts is not None and league_counts.fga > 0:
        lg = league_counts
        league_two_share = (lg.fga - lg.fg3a) / lg.fga
        league_three_share = lg.fg3a / lg.fga
        league_conv_two = (
            (lg.fgm - lg.fg3m) / (lg.fga - lg.fg3a) if lg.fga > lg.fg3a else lg.fgm / lg.fga
        )
        league_conv_three = lg.fg3m / lg.fg3a if lg.fg3a > 0 else lg.fgm / lg.fga
    else:
        base = counts.fga if counts.fga > 0 else (league_counts.fga if league_counts else 0)
        if base <= 0:
            return None
        src = counts if counts.fga > 0 else (league_counts or BoxCounts())
        league_two_share = (src.fga - src.fg3a) / src.fga
        league_three_share = src.fg3a / src.fga
        league_conv_two = (
            (src.fgm - src.fg3m) / (src.fga - src.fg3a) if src.fga > src.fg3a else src.fgm / src.fga
        )
        league_conv_three = src.fg3m / src.fg3a if src.fg3a > 0 else src.fgm / src.fga
    mix_prior = config.mix_prior_attempts if shrink else 0.0
    conv_prior = config.conv_prior_attempts if shrink else 0.0
    two_att = counts.fga - counts.fg3a
    three_att = counts.fg3a
    denom = counts.fga + mix_prior
    two_share = (two_att + mix_prior * league_two_share) / denom if denom > 0 else 0.0
    three_share = (three_att + mix_prior * league_three_share) / denom if denom > 0 else 0.0
    share_sum = two_share + three_share
    if share_sum > 0:
        two_share, three_share = two_share / share_sum, three_share / share_sum
    conv_two = (
        _clip01((counts.fgm - counts.fg3m + conv_prior * league_conv_two) / (two_att + conv_prior))
        if (two_att + conv_prior) > 0
        else 0.0
    )
    conv_three = (
        _clip01((counts.fg3m + conv_prior * league_conv_three) / (three_att + conv_prior))
        if (three_att + conv_prior) > 0
        else 0.0
    )
    pred_efg = two_share * conv_two + three_share * conv_three * 1.5
    used_fallback = False
    if league_chart is not None:
        twos = league_chart.mix[0] + league_chart.mix[1]
        rim_share = league_chart.mix[0] / twos if twos > 0 else FALLBACK_RIM_SHARE_OF_TWOS
        if twos <= 0:
            used_fallback = True
    else:
        rim_share = FALLBACK_RIM_SHARE_OF_TWOS
        used_fallback = True
    overall_conv = (
        _clip01(counts.fgm / counts.fga)
        if counts.fga > 0
        else _clip01((league_conv_two * two_share + league_conv_three * three_share))
    )
    return BoxComponent(
        two_share=two_share,
        three_share=three_share,
        conv_two=conv_two,
        conv_three=conv_three,
        pred_efg=pred_efg,
        zone_mix=(two_share * rim_share, two_share * (1.0 - rim_share), three_share, 0.0),
        zone_conv=(conv_two, conv_two, conv_three, overall_conv),
        zone_three_frac=(0.0, 0.0, 1.0, 0.0),
        prior_attempts=float(counts.fga),
        used_fallback_two_split=used_fallback,
    )


def _make_arm(
    name: str,
    mix: Sequence[float],
    conv: Sequence[float],
    three_frac: Sequence[float],
) -> ArmPrediction:
    total = sum(mix)
    if total <= 0 or len(mix) != 4 or len(conv) != 4 or len(three_frac) != 4:
        raise ValueError(f"{name}: mix/conv/three_frac must be positive 4-vectors")
    norm_mix = tuple(v / total for v in mix)
    if any(v < -1e-12 or v > 1.0 + 1e-9 for v in norm_mix):
        raise ValueError(f"{name}: mix share outside [0, 1]")
    if any(not (0.0 <= v <= 1.0) for v in conv) or any(not (0.0 <= v <= 1.0) for v in three_frac):
        raise ValueError(f"{name}: conv/three_frac outside [0, 1]")
    made_two = sum(s * c * (1.0 - t) for s, c, t in zip(norm_mix, conv, three_frac, strict=True))
    made_three = sum(s * c * t for s, c, t in zip(norm_mix, conv, three_frac, strict=True))
    pred_efg = made_two + 1.5 * made_three
    if not (0.0 <= pred_efg <= 1.5) or made_two + made_three > 1.0 + 1e-9:
        raise ValueError(f"{name}: reconstructed makes violate bounds")
    return ArmPrediction(
        name=name,
        mix=norm_mix,
        conv=tuple(float(v) for v in conv),
        three_frac=tuple(float(v) for v in three_frac),
        pred_efg=float(pred_efg),
        pred_made_two_rate=float(made_two),
        pred_made_three_rate=float(made_three),
    )


def _default_arm(name: str) -> ArmPrediction:
    return _make_arm(name, DEFAULT_MIX, DEFAULT_CONV, DEFAULT_THREE_FRAC)


def _box_arm(name: str, box: BoxComponent | None) -> ArmPrediction:
    if box is None:
        return _default_arm(name)
    return _make_arm(name, box.zone_mix, box.zone_conv, box.zone_three_frac)


def predict_from_aggregates(
    key: TeamGameKey,
    *,
    league_counts: ZoneCounts,
    team_counts: ZoneCounts,
    opponent_counts: ZoneCounts,
    box_league: BoxCounts,
    box_team: BoxCounts,
    box_opponent: BoxCounts,
    prior_season_box_league: BoxCounts = BoxCounts(),
    prior_season_box_team: BoxCounts = BoxCounts(),
    config: ShootingConfig | None = None,
) -> ShootingPrediction:
    """Core predictor from already-aggregated strictly-prior counts."""
    cfg = config or ShootingConfig()
    if key.game_id[:3] != "002":
        raise ValueError(f"target must be regular season 002, got {key.game_id!r}")
    flags: list[str] = []
    league = _league_component(league_counts)
    team = _group_component(team_counts, league, cfg) if league is not None else None
    opponent = _group_component(opponent_counts, league, cfg) if league is not None else None
    combined = (
        _blend_components(team, opponent, cfg.offense_weight)
        if team is not None and opponent is not None
        else None
    )
    if team_counts.total_att <= 0:
        flags.append("team_chart_missing")
    if opponent_counts.total_att <= 0:
        flags.append("opponent_chart_missing")
    if league is None:
        flags.append("league_chart_missing_box_fallback")

    box_lg = _box_component(box_league, None, league, cfg, shrink=False)
    box_tm = _box_component(box_team, box_league, league, cfg, shrink=True)
    box_opp = _box_component(box_opponent, box_league, league, cfg, shrink=True)
    box_comb: BoxComponent | None = None
    if box_tm is not None and box_opp is not None:
        w = cfg.offense_weight
        two_share = w * box_tm.two_share + (1.0 - w) * box_opp.two_share
        three_share = w * box_tm.three_share + (1.0 - w) * box_opp.three_share
        conv_two = w * box_tm.conv_two + (1.0 - w) * box_opp.conv_two
        conv_three = w * box_tm.conv_three + (1.0 - w) * box_opp.conv_three
        # Zone expansion of the blended box component follows the team box
        # expansion's rim split (both use the same league-chart split).
        rim_share = (
            box_tm.zone_mix[0] / box_tm.two_share
            if box_tm.two_share > 0
            else FALLBACK_RIM_SHARE_OF_TWOS
        )
        overall_conv = _clip01(two_share * conv_two + three_share * conv_three)
        box_comb = BoxComponent(
            two_share=two_share,
            three_share=three_share,
            conv_two=conv_two,
            conv_three=conv_three,
            pred_efg=two_share * conv_two + three_share * conv_three * 1.5,
            zone_mix=(two_share * rim_share, two_share * (1.0 - rim_share), three_share, 0.0),
            zone_conv=(conv_two, conv_two, conv_three, overall_conv),
            zone_three_frac=(0.0, 0.0, 1.0, 0.0),
            prior_attempts=min(box_tm.prior_attempts, box_opp.prior_attempts),
            used_fallback_two_split=box_tm.used_fallback_two_split,
        )
    elif box_tm is not None:
        box_comb = box_tm
    if box_tm is not None and box_tm.used_fallback_two_split:
        flags.append("box_fallback_equal_two_split")
    if box_lg is None and box_tm is None and league is None:
        flags.append("no_prior_history_frozen_default")

    arms: list[ArmPrediction] = []
    if league is not None and team is not None and opponent is not None and combined is not None:
        arms.append(_make_arm("lagged_league", league.mix, league.conv, league.three_frac))
        arms.append(_make_arm("lagged_team", team.mix, team.conv, team.three_frac))
        arms.append(_make_arm("mix_only", combined.mix, league.conv, combined.three_frac))
        arms.append(_make_arm("conversion_only", league.mix, combined.conv, league.three_frac))
        arms.append(_make_arm("combined", combined.mix, combined.conv, combined.three_frac))
        if combined.xfg_conv is not None:
            xfg_conv = tuple(
                _clip01((1.0 - cfg.xfg_weight) * c + cfg.xfg_weight * x)
                for c, x in zip(combined.conv, combined.xfg_conv, strict=True)
            )
        else:
            xfg_conv = combined.conv
            flags.append("xfg_unavailable_combined_fallback")
        arms.append(_make_arm("combined_xfg", combined.mix, xfg_conv, combined.three_frac))
    else:
        # No league chart anywhere: every chart arm falls back to its box
        # counterpart. The fallback is issued, flagged and scored identically.
        for name, box in (
            ("lagged_league", box_lg),
            ("lagged_team", box_tm),
            ("mix_only", box_tm),
            ("conversion_only", box_tm),
            ("combined", box_comb),
            ("combined_xfg", box_comb),
        ):
            arms.append(_box_arm(name, box))
    arms.append(_box_arm("box_only_lagged_league", box_lg))
    arms.append(_box_arm("box_only_lagged_team", box_tm))
    arms.append(_box_arm("box_only_combined", box_comb))
    # Exploratory prior-season box controls (review diagnostic; original
    # arms above unchanged, no tuning). Raw rates from the strictly prior
    # season only: eFG of the control is exactly that season's league/team
    # box eFG. Zone expansion reuses the expanding league-chart rim split
    # (eFG and 3PA share are unaffected by the split). Fallback chain when
    # a prior season is absent: expanding box league/team, then the
    # flagged frozen default -- every key still receives a prediction.
    ps_league = (
        _box_component(prior_season_box_league, None, league, cfg, shrink=False)
        if prior_season_box_league.fga > 0
        else None
    )
    ps_team = (
        _box_component(prior_season_box_team, None, league, cfg, shrink=False)
        if prior_season_box_team.fga > 0
        else None
    )
    if ps_league is None:
        flags.append("prior_season_box_league_unavailable")
    if ps_team is None:
        flags.append("prior_season_box_team_unavailable")
    arms.append(_box_arm("prior_season_box_league", ps_league or box_lg))
    arms.append(_box_arm("prior_season_box_team", ps_team or ps_league or box_tm))
    if [a.name for a in arms] != list(ARM_ORDER):
        raise AssertionError("arm order invariant violated")

    xfg_cov: float | None = None
    if team_counts.total_att > 0:
        xfg_cov = sum(team_counts.xfg_att) / team_counts.total_att
    return ShootingPrediction(
        game_id=key.game_id,
        team_id=key.team_id,
        opp_team_id=key.opp_team_id,
        season_start_year=key.season_start_year,
        game_date=key.game_date,
        cutoff_utc=eastern_cutoff(key.game_date),
        evidence_label=EVIDENCE_LABEL,
        arms=tuple(arms),
        league=league,
        team=team,
        opponent=opponent,
        combined=combined,
        box_league=box_lg,
        box_team=box_tm,
        box_combined=box_comb,
        prior_season_box_league=ps_league,
        prior_season_box_team=ps_team,
        league_chart_attempts=league_counts.total_att,
        team_chart_attempts=team_counts.total_att,
        opponent_chart_attempts=opponent_counts.total_att,
        team_xfg_coverage=xfg_cov,
        flags=tuple(flags),
    )


def _eligible_chart(row: ChartTeamGame, cutoff: date) -> bool:
    return row.game_id[:3] == "002" and row.game_date < cutoff and row.observed_date < cutoff


def _eligible_box(row: BoxHistoryRow, cutoff: date) -> bool:
    observed = row.observed_date or row.game_date
    return row.game_id[:3] == "002" and row.game_date < cutoff and observed < cutoff


def predict_shooting(
    key: TeamGameKey,
    chart_history: Iterable[ChartTeamGame],
    box_history: Iterable[BoxHistoryRow] = (),
    config: ShootingConfig | None = None,
) -> ShootingPrediction:
    """Predict from explicit history rows, filtering to strictly prior games."""
    league_acc, team_acc, opp_acc = _ZoneAcc(), _ZoneAcc(), _ZoneAcc()
    for row in chart_history:
        if not _eligible_chart(row, key.game_date):
            continue
        league_acc.add_zone_counts(row.counts)
        if row.team_id == key.team_id:
            team_acc.add_zone_counts(row.counts)
        if key.opp_team_id is not None and row.opp_team_id == key.opp_team_id:
            opp_acc.add_zone_counts(row.counts)

    def _add(current: BoxCounts, extra: BoxCounts) -> BoxCounts:
        return BoxCounts(
            fga=current.fga + extra.fga,
            fgm=current.fgm + extra.fgm,
            fg3a=current.fg3a + extra.fg3a,
            fg3m=current.fg3m + extra.fg3m,
        )

    league_box = BoxCounts()
    team_box = BoxCounts()
    opp_box = BoxCounts()
    ps_league_box = BoxCounts()
    ps_team_box = BoxCounts()
    prior_season = key.season_start_year - 1 if key.season_start_year is not None else None
    for brow in box_history:
        if not _eligible_box(brow, key.game_date):
            continue
        league_box = _add(league_box, brow.counts)
        if brow.team_id == key.team_id:
            team_box = _add(team_box, brow.counts)
        if key.opp_team_id is not None and brow.opp_team_id == key.opp_team_id:
            opp_box = _add(opp_box, brow.counts)
        if prior_season is not None and brow.season_start_year == prior_season:
            ps_league_box = _add(ps_league_box, brow.counts)
            if brow.team_id == key.team_id:
                ps_team_box = _add(ps_team_box, brow.counts)
    return predict_from_aggregates(
        key,
        league_counts=league_acc.freeze(),
        team_counts=team_acc.freeze(),
        opponent_counts=opp_acc.freeze(),
        box_league=league_box,
        box_team=team_box,
        box_opponent=opp_box,
        prior_season_box_league=ps_league_box,
        prior_season_box_team=ps_team_box,
        config=config,
    )


# --- shot-row aggregation (pure; the DuckDB CLI streams rows into it) --------


@dataclass(frozen=True)
class ShotEvent:
    game_id: str
    team_id: str
    game_date: date
    observed_date: date
    zone: str | None
    shot_class: str
    made: int | None
    three: int | None
    xfg: float | None
    xpts: float | None
    stream_revision: int
    seq: int
    season_start_year: int | None = None


@dataclass
class _ShotAgg:
    counts: _ZoneAcc = field(default_factory=_ZoneAcc)
    game_date: date | None = None
    observed_date: date | None = None
    heaves: int = 0


def aggregate_shot_events(
    rows: Iterable[ShotEvent], *, use_xfg: bool = True
) -> tuple[dict[tuple[str, str], ChartTeamGame], Counter[str]]:
    """Aggregate streamed #485 shot rows to keyed team-game chart counts.

    Team heaves are counted separately and excluded from denominators.
    Chart-unmatched rows (null made/three, non-heave) stay as unknown
    attempts with unknown outcome. Duplicate (game, revision, seq) rows
    fail closed. Opponent ids are assigned from the two teams present in
    each game; a game with any other team count gets ``opp_team_id=None``.
    """
    diag: Counter[str] = Counter()
    seen: set[tuple[str, int, int]] = set()
    per_key: dict[tuple[str, str], _ShotAgg] = {}
    game_teams: dict[str, set[str]] = defaultdict(set)
    game_season: dict[str, int | None] = {}
    for row in rows:
        identity = (row.game_id, row.stream_revision, row.seq)
        if identity in seen:
            raise ValueError(f"duplicate shot row {identity}")
        seen.add(identity)
        if row.observed_date != row.game_date:
            diag["observed_date_ne_game_date"] += 1
        game_teams[row.game_id].add(row.team_id)
        game_season[row.game_id] = row.season_start_year
        agg = per_key.setdefault((row.game_id, row.team_id), _ShotAgg())
        if agg.game_date is None:
            agg.game_date, agg.observed_date = row.game_date, row.observed_date
        elif (agg.game_date, agg.observed_date) != (row.game_date, row.observed_date):
            diag["game_date_mismatch_within_team_game"] += 1
        if row.shot_class == "team_heave":
            agg.heaves += 1
            diag["team_heave_attempts"] += 1
            continue
        if row.made is None or row.three is None:
            # Chart-unmatched attempt (early #485 seasons): the shot happened,
            # its outcome/zone did not join. Keep it as an unknown attempt;
            # never count it as a miss.
            unknown_id = ZONES.index("unknown")
            agg.counts.att[unknown_id] += 1.0
            agg.counts.made_unknown[unknown_id] += 1.0
            diag["made_unknown_attempts"] += 1
            continue
        if row.made not in (0, 1) or row.three not in (0, 1):
            raise ValueError(f"shot made/three outside {{0,1}} at {identity}")
        zone_id = ZONES.index(chart_category(row.zone))
        agg.counts.att[zone_id] += 1.0
        agg.counts.made[zone_id] += float(row.made)
        agg.counts.three_att[zone_id] += float(row.three)
        if use_xfg and row.xfg is not None:
            agg.counts.xfg_att[zone_id] += 1.0
            agg.counts.xfg_sum[zone_id] += float(row.xfg)
            if row.xpts is not None:
                agg.counts.xpts_sum[zone_id] += float(row.xpts)
    result: dict[tuple[str, str], ChartTeamGame] = {}
    for (game_id, team_id), agg in per_key.items():
        teams = game_teams[game_id]
        opp = next(iter(teams - {team_id})) if len(teams) == 2 else None
        if opp is None:
            diag["games_without_exactly_two_chart_teams"] += 1
        result[(game_id, team_id)] = ChartTeamGame(
            game_id=game_id,
            team_id=team_id,
            opp_team_id=opp,
            season_start_year=game_season[game_id],
            game_date=agg.game_date or date(1970, 1, 1),
            observed_date=agg.observed_date or date(1970, 1, 1),
            counts=agg.counts.freeze(),
            team_heave_attempts=agg.heaves,
        )
    return result, diag


# --- scorer (actuals only; never part of the pregame path) --------------------


@dataclass(frozen=True)
class ActualTeamGame:
    """Scorer-side actuals for one keyed team-game."""

    key: TeamGameKey
    box: BoxCounts | None
    chart: ZoneCounts | None
    team_heave_attempts: int = 0

    @property
    def actual_efg(self) -> float | None:
        if self.box is None or self.box.fga <= 0:
            return None
        return (self.box.fgm + 0.5 * self.box.fg3m) / self.box.fga


@dataclass(frozen=True)
class ArmScore:
    name: str
    efg_abs_err: float | None
    mix_logloss: float | None
    conv_brier: float | None
    conv_logloss: float | None
    joint_logloss: float | None
    pred_efg: float = 0.0
    pred_3pa_share: float = 0.0
    # Mix log loss over supported zones only (rim/midrange/three),
    # renormalized over those zones and scored on known-outcome attempts
    # in them. The all-zone ``mix_logloss`` floors zero-probability arms
    # (box arms put zero mass on unknown) at PROB_FLOOR, which is an
    # artifact for cross-arm zone comparison; use this field for that.
    mix_logloss_supported: float | None = None
    floored_shots: int = 0


@dataclass(frozen=True)
class TeamGameScore:
    game_id: str
    team_id: str
    season_start_year: int | None
    game_date: date
    week_monday: date
    arms: tuple[ArmScore, ...]
    actual_efg: float | None
    chart_attempts: float
    box_fga: int | None
    actual_3pa_share: float | None = None
    chart_supported: bool = False

    def arm(self, name: str) -> ArmScore:
        for item in self.arms:
            if item.name == name:
                return item
        raise KeyError(name)


def score_prediction(
    pred: ShootingPrediction,
    actual: ActualTeamGame,
    *,
    prob_floor: float = PROB_FLOOR,
) -> TeamGameScore:
    """Score one prediction against scorer-only actuals on the same key."""
    key = TeamGameKey(
        pred.game_id, pred.team_id, pred.opp_team_id, pred.season_start_year, pred.game_date
    )
    if actual.key != key:
        raise ValueError(f"key mismatch: prediction {key} vs actual {actual.key}")
    chart = actual.chart
    chart_att = chart.total_att if chart is not None else 0.0
    arm_scores: list[ArmScore] = []
    for arm in pred.arms:
        efg_err = abs(arm.pred_efg - actual.actual_efg) if actual.actual_efg is not None else None
        mix_ll = conv_brier = conv_ll = joint_ll = None
        mix_ll_supported: float | None = None
        floored = 0
        if chart is not None and chart_att > 0:
            # Mix is scored on all attempts; conversion/joint on known-outcome
            # attempts only (made_unknown rows are never counted as misses).
            known_total = sum(chart.known_att)
            supported_mass = sum(arm.mix[:3])
            supported_known = sum(chart.known_att[:3])
            mix_loss = conv_brier_sum = conv_loss = joint_loss = 0.0
            mix_loss_supported = 0.0
            for z in range(4):
                att, made = chart.att[z], chart.made[z]
                known = chart.known_att[z]
                if att <= 0:
                    continue
                p_mix = max(arm.mix[z], prob_floor)
                p_conv = min(max(arm.conv[z], prob_floor), 1.0 - prob_floor)
                if (
                    arm.mix[z] < prob_floor
                    or arm.conv[z] < prob_floor
                    or arm.conv[z] > 1 - prob_floor
                ):
                    floored += int(att)
                misses = known - made
                mix_loss += att * -math.log(p_mix)
                conv_brier_sum += made * (1.0 - p_conv) ** 2 + misses * p_conv**2
                conv_loss += made * -math.log(p_conv) + misses * -math.log(1.0 - p_conv)
                p_make = max(arm.mix[z] * arm.conv[z], prob_floor)
                p_miss = max(arm.mix[z] * (1.0 - arm.conv[z]), prob_floor)
                joint_loss += made * -math.log(p_make) + misses * -math.log(p_miss)
                if z < 3 and known > 0 and supported_mass > 0:
                    p_sup = max(arm.mix[z] / supported_mass, prob_floor)
                    mix_loss_supported += known * -math.log(p_sup)
            mix_ll = mix_loss / chart_att
            if supported_mass > 0 and supported_known > 0:
                mix_ll_supported = mix_loss_supported / supported_known
            if known_total > 0:
                conv_brier = conv_brier_sum / known_total
                conv_ll = conv_loss / known_total
                joint_ll = joint_loss / known_total
        arm_scores.append(
            ArmScore(
                name=arm.name,
                efg_abs_err=efg_err,
                mix_logloss=mix_ll,
                conv_brier=conv_brier,
                conv_logloss=conv_ll,
                joint_logloss=joint_ll,
                pred_efg=arm.pred_efg,
                pred_3pa_share=predicted_three_share(arm),
                mix_logloss_supported=mix_ll_supported,
                floored_shots=floored,
            )
        )
    return TeamGameScore(
        game_id=pred.game_id,
        team_id=pred.team_id,
        season_start_year=pred.season_start_year,
        game_date=pred.game_date,
        week_monday=monday_week(pred.game_date),
        arms=tuple(arm_scores),
        actual_efg=actual.actual_efg,
        chart_attempts=chart_att,
        box_fga=actual.box.fga if actual.box is not None else None,
        actual_3pa_share=(
            actual.box.fg3a / actual.box.fga
            if actual.box is not None and actual.box.fga > 0
            else None
        ),
        chart_supported=actual.chart is not None,
    )


def cluster_bootstrap_interval(
    values: Sequence[float],
    clusters: Sequence[str],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
    block: int = 500,
) -> dict[str, Any]:
    """Mean and percentile 95% interval resampling whole clusters (#535).

    Weeks (Monday-Sunday Eastern) are the primary clusters; whole games are
    the sensitivity. Resampling is by complete cluster with replacement and
    the paired statistic is recomputed on all sampled rows.
    """
    if len(values) != len(clusters):
        raise ValueError("values/clusters length mismatch")
    if not values:
        return {"estimate": None, "ci95": None, "n": 0, "clusters": 0, "draws": draws, "seed": seed}
    index: dict[str, int] = {}
    sums: list[float] = []
    counts: list[float] = []
    for value, cluster in zip(values, clusters, strict=True):
        slot = index.get(cluster)
        if slot is None:
            index[cluster] = len(sums)
            sums.append(float(value))
            counts.append(1.0)
        else:
            sums[slot] += float(value)
            counts[slot] += 1.0
    n_clusters = len(sums)
    sums_arr = np.asarray(sums, dtype=np.float64)
    counts_arr = np.asarray(counts, dtype=np.float64)
    rng = np.random.default_rng(seed)
    probs = np.full(n_clusters, 1.0 / n_clusters)
    estimates = np.empty(draws, dtype=np.float64)
    done = 0
    while done < draws:
        take = min(block, draws - done)
        picks = rng.multinomial(n_clusters, probs, size=take)
        totals = picks @ sums_arr
        weights = picks @ counts_arr
        estimates[done : done + take] = totals / weights
        done += take
    lo, hi = np.percentile(estimates, [2.5, 97.5])
    return {
        "estimate": float(np.mean(values)),
        "ci95": [float(lo), float(hi)],
        "n": len(values),
        "clusters": n_clusters,
        "draws": draws,
        "seed": seed,
    }


def _mean_or_none(values: Sequence[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return float(np.mean(present)) if present else None


CONTROLS = ("lagged_league", "lagged_team", "prior_season_box_league")


def _contrasts_for(
    scored: list[TeamGameScore],
    control_means: dict[str, float | None],
    draws: int,
    seed: int,
    *,
    whole_game_primary: bool,
) -> dict[str, Any]:
    contrasts: dict[str, Any] = {}
    weeks = [r.week_monday.isoformat() for r in scored]
    games = [r.game_id for r in scored]
    for candidate in ARM_ORDER:
        for control in CONTROLS:
            if candidate == control:
                continue
            diffs: list[float] = []
            for r in scored:
                cand_err = r.arm(candidate).efg_abs_err
                ctrl_err = r.arm(control).efg_abs_err
                assert cand_err is not None and ctrl_err is not None
                diffs.append(cand_err - ctrl_err)
            control_mean = control_means.get(control)
            week = cluster_bootstrap_interval(diffs, weeks, draws=draws, seed=seed)
            contrast_entry: dict[str, Any] = {
                "delta_efg_mae": week["estimate"],
                "relative_delta": (
                    week["estimate"] / control_mean
                    if week["estimate"] is not None and control_mean
                    else None
                ),
                "week_ci95": week["ci95"],
                "n": week["n"],
                "weeks": week["clusters"],
            }
            if whole_game_primary and candidate == "combined" and control == "lagged_team":
                game_ci = cluster_bootstrap_interval(diffs, games, draws=draws, seed=seed)
                contrast_entry["whole_game_ci95"] = game_ci["ci95"]
                contrast_entry["whole_game_clusters"] = game_ci["clusters"]
            contrasts[f"{candidate}_minus_{control}"] = contrast_entry
    return contrasts


def _slice_summary(
    rows: list[TeamGameScore], draws: int, seed: int, *, whole_game_primary: bool
) -> dict[str, Any]:
    scored = [r for r in rows if r.actual_efg is not None]
    arms: dict[str, Any] = {}
    for name in ARM_ORDER:
        efg_errs = [r.arm(name).efg_abs_err for r in scored if r.arm(name).efg_abs_err is not None]
        efg_bias = [
            r.arm(name).pred_efg - float(r.actual_efg) for r in scored if r.actual_efg is not None
        ]
        share3_bias = [
            r.arm(name).pred_3pa_share - float(r.actual_3pa_share)
            for r in scored
            if r.actual_3pa_share is not None
        ]
        entry: dict[str, Any] = {
            "efg_mae": _mean_or_none(efg_errs),
            "n_efg": len(efg_errs),
            "efg_bias_pred_minus_actual": _mean_or_none(efg_bias),
            "pred_3pa_share_bias": _mean_or_none(share3_bias),
            "floored_shots": sum(r.arm(name).floored_shots for r in rows),
        }
        for metric in (
            "mix_logloss",
            "mix_logloss_supported",
            "conv_brier",
            "conv_logloss",
            "joint_logloss",
        ):
            vals = [getattr(r.arm(name), metric) for r in rows]
            vals = [v for v in vals if v is not None]
            entry[metric] = _mean_or_none(vals)
            entry[f"n_{metric}"] = len(vals)
        arms[name] = entry
    control_means = {name: arms[name]["efg_mae"] for name in CONTROLS}
    contrasts = _contrasts_for(
        scored, control_means, draws, seed, whole_game_primary=whole_game_primary
    )
    # Paired diagnostic on chart-supported rows only (full-schedule rows
    # above remain primary). Same week bootstrap, same contrasts.
    supported = [r for r in scored if r.chart_supported]
    supported_means: dict[str, float | None] = {}
    for name in CONTROLS:
        errs = [r.arm(name).efg_abs_err for r in supported]
        supported_means[name] = _mean_or_none(errs)
    chart_supported_only: dict[str, Any] = {
        "team_games": len(supported),
        "games": len({r.game_id for r in supported}),
        "weeks": len({r.week_monday for r in supported}),
        "contrasts_efg_mae": _contrasts_for(
            supported, supported_means, draws, seed, whole_game_primary=False
        )
        if supported
        else {},
    }
    return {
        "team_games": len(rows),
        "games": len({r.game_id for r in rows}),
        "weeks": len({r.week_monday for r in rows}),
        "efg_scored_team_games": len(scored),
        "arms": arms,
        "contrasts_efg_mae": contrasts,
        "chart_supported_only": chart_supported_only,
    }


def summarize_scores(
    scores: Sequence[TeamGameScore],
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Per-slice arm metrics and paired week-bootstrap contrasts (#535)."""
    out: dict[str, Any] = {}
    for slice_name, seasons in SLICES:
        rows = [s for s in scores if s.season_start_year in seasons]
        if rows:
            out[slice_name] = _slice_summary(rows, bootstrap_draws, seed, whole_game_primary=True)
    return out


def zone_calibration(
    pairs: Sequence[tuple[ShootingPrediction, ActualTeamGame]],
    arm_names: Sequence[str] = ("lagged_league", "lagged_team", "combined", "combined_xfg"),
) -> dict[str, Any]:
    """Known-outcome-att-weighted pred-vs-actual conversion by zone/arm."""
    result: dict[str, Any] = {}
    for name in arm_names:
        per_zone: dict[str, Any] = {}
        for z, zone in enumerate(ZONES):
            att = made = pred_sum = unknown = 0.0
            for pred, actual in pairs:
                if actual.chart is None:
                    continue
                known = actual.chart.known_att[z]
                att += known
                made += actual.chart.made[z]
                unknown += actual.chart.made_unknown[z]
                pred_sum += known * pred.arm(name).conv[z]
            per_zone[zone] = {
                "known_outcome_attempts": att,
                "made_unknown_attempts": unknown,
                "makes": made,
                "actual_rate": made / att if att > 0 else None,
                "mean_pred_rate": pred_sum / att if att > 0 else None,
                "gap_pred_minus_actual": (pred_sum - made) / att if att > 0 else None,
            }
        result[name] = per_zone
    return result


def coverage_calibration(
    pairs: Sequence[tuple[ShootingPrediction, ActualTeamGame]],
    arm_name: str = "combined",
) -> dict[str, Any]:
    """Conversion calibration conditional on prior chart/xFG coverage."""
    buckets: dict[str, list[tuple[ShootingPrediction, ActualTeamGame]]] = {
        "team_chart_0": [],
        "team_chart_1_999": [],
        "team_chart_1000_9999": [],
        "team_chart_10000_plus": [],
    }
    xfg_buckets: dict[str, list[tuple[ShootingPrediction, ActualTeamGame]]] = {
        "xfg_none_or_lt_half": [],
        "xfg_half_to_lt_95pct": [],
        "xfg_95pct_plus": [],
    }

    def summarize(group: Sequence[tuple[ShootingPrediction, ActualTeamGame]]) -> dict[str, Any]:
        att = made = pred_sum = unknown = 0.0
        for pred, actual in group:
            if actual.chart is None:
                continue
            conv = pred.arm(arm_name).conv
            for z in range(4):
                known = actual.chart.known_att[z]
                att += known
                made += actual.chart.made[z]
                unknown += actual.chart.made_unknown[z]
                pred_sum += known * conv[z]
        return {
            "team_games": len(group),
            "known_outcome_attempts": att,
            "made_unknown_attempts": unknown,
            "actual_rate": made / att if att > 0 else None,
            "mean_pred_rate": pred_sum / att if att > 0 else None,
            "gap_pred_minus_actual": (pred_sum - made) / att if att > 0 else None,
        }

    for pred, actual in pairs:
        n = pred.team_chart_attempts
        if n <= 0:
            buckets["team_chart_0"].append((pred, actual))
        elif n < 1000:
            buckets["team_chart_1_999"].append((pred, actual))
        elif n < 10000:
            buckets["team_chart_1000_9999"].append((pred, actual))
        else:
            buckets["team_chart_10000_plus"].append((pred, actual))
        cov = pred.team_xfg_coverage
        if cov is None or cov < 0.5:
            xfg_buckets["xfg_none_or_lt_half"].append((pred, actual))
        elif cov < 0.95:
            xfg_buckets["xfg_half_to_lt_95pct"].append((pred, actual))
        else:
            xfg_buckets["xfg_95pct_plus"].append((pred, actual))
    return {
        "by_team_chart_attempts": {k: summarize(v) for k, v in buckets.items()},
        "by_team_xfg_coverage": {k: summarize(v) for k, v in xfg_buckets.items()},
    }


# --- real-data CLI -------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[2:]}"


def _verify_file(path: Path, expected_sha256: str, *, what: str) -> str:
    """Fail-closed SHA-256 verification against an existing pin/manifest."""
    actual = _sha256_file(path)
    if actual != expected_sha256:
        raise ValueError(f"{what} SHA-256 {actual} differs from the pin {expected_sha256}: {path}")
    return actual


def _load_chart_seasons(
    features_dir: Path,
) -> tuple[dict[tuple[str, str], ChartTeamGame], dict[str, Any]]:
    import duckdb

    from bil.models.lebron.luck import season_sources

    # Canonical #485 lineage: each audited season's manifest must bind to the
    # registered pilot manifest for that year, and the shot file actually
    # read must hash to the manifest's own shot output digest.
    canonical = {s.year: s for s in season_sources()}
    seasons: dict[tuple[str, str], ChartTeamGame] = {}
    info: dict[str, Any] = {"seasons": {}, "gaps": []}
    labels = (
        sorted(
            p.name for p in features_dir.iterdir() if p.is_dir() and (p / "shot.parquet").is_file()
        )
        if features_dir.is_dir()
        else []
    )
    with duckdb.connect() as connection:
        connection.execute("SET threads=2")
        for label in labels:
            start_year = int(label[:4])
            season_dir = features_dir / label
            manifest_path = season_dir / "manifest.json"
            if not manifest_path.is_file():
                raise ValueError(f"{label}: features manifest missing at {manifest_path}")
            manifest_sha = _sha256_file(manifest_path)
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            training_before = manifest.get("training_before")
            source = canonical.get(start_year)
            if (
                source is None
                or manifest.get("pilot_manifest_sha256") != source.pilot_manifest_sha256
            ):
                raise ValueError(
                    f"{label}: pilot manifest lineage mismatch against season_sources()"
                )
            shot_path = season_dir / "shot.parquet"
            expected_shot_sha = manifest["outputs"]["shot"]["sha256"]
            _verify_file(shot_path, expected_shot_sha, what=f"{label} shot.parquet")
            expected_training = date(min(start_year, 2023), 7, 1).isoformat()
            use_xfg = training_before == expected_training
            if not use_xfg:
                info["gaps"].append(
                    f"{label}: xfg_training_before {training_before!r} != expected "
                    f"{expected_training}; xFG sums excluded for this season"
                )
            cursor = connection.execute(
                f"""
                SELECT game_id, team_id, game_date, observed_date, zone, shot_class,
                       made, three, xfg, xpts, stream_revision, seq
                FROM read_parquet('{shot_path}')
                WHERE season_type = 'regular' AND left(game_id, 3) = '002'
                """
            )

            def events() -> Iterable[ShotEvent]:
                while True:
                    batch = cursor.fetchmany(8192)
                    if not batch:
                        return
                    for r in batch:
                        yield ShotEvent(
                            game_id=str(r[0]),
                            team_id=str(r[1]),
                            game_date=r[2],
                            observed_date=r[3],
                            zone=r[4],
                            shot_class=str(r[5]),
                            made=r[6],
                            three=r[7],
                            xfg=r[8],
                            xpts=r[9],
                            stream_revision=int(r[10]),
                            seq=int(r[11]),
                            season_start_year=start_year,
                        )

            aggregated, diag = aggregate_shot_events(events(), use_xfg=use_xfg)
            seasons.update(aggregated)
            info["seasons"][label] = {
                "manifest_sha256": manifest_sha,
                "shot_sha256_verified": expected_shot_sha,
                "pilot_manifest_sha256_verified": source.pilot_manifest_sha256,
                "training_before": training_before,
                "expected_training_before": expected_training,
                "xfg_usable": use_xfg,
                "team_games": len(aggregated),
                "diagnostics": dict(diag),
            }
    return seasons, info


def _load_box_rows(data_root: Path) -> tuple[list[BoxHistoryRow], dict[str, Any]]:
    from bil.data.pace_four_factors import load_box_team_games
    from bil.models.lebron.luck import BOX_PINS

    rows: list[BoxHistoryRow] = []
    info: dict[str, Any] = {"pins": {}, "gaps": []}
    for start_year, (snapshot, _player_sha, team_sha) in sorted(BOX_PINS.items()):
        rel = f"raw/{_season_label(start_year)}/{snapshot}/team_game_logs.parquet"
        path = data_root / rel
        if not path.is_file():
            raise ValueError(f"{start_year}: pinned box team log missing at {rel}")
        digest = _verify_file(path, team_sha, what=f"{start_year} team_game_logs.parquet")
        loaded = load_box_team_games(path, source=f"box_pin_{start_year}")
        kept = 0
        for row in loaded:
            if row.game_id[:3] != "002" or row.game_date is None:
                continue
            if None in (row.fga, row.fgm, row.fg3a, row.fg3m):
                info["gaps"].append(f"{start_year}: box row {row.game_id} missing counts")
                continue
            assert row.fga is not None and row.fgm is not None
            assert row.fg3a is not None and row.fg3m is not None
            rows.append(
                BoxHistoryRow(
                    game_id=row.game_id,
                    team_id=row.team_id,
                    opp_team_id=row.opp_team_id,
                    season_start_year=start_year,
                    game_date=row.game_date,
                    observed_date=None,
                    counts=BoxCounts(fga=row.fga, fgm=row.fgm, fg3a=row.fg3a, fg3m=row.fg3m),
                )
            )
            kept += 1
        info["pins"][str(start_year)] = {
            "path": rel,
            "sha256": digest,
            "regular_team_games": kept,
        }
    return rows, info


def _slice_pairs(
    pairs: Sequence[tuple[ShootingPrediction, ActualTeamGame]], seasons: Sequence[int]
) -> list[tuple[ShootingPrediction, ActualTeamGame]]:
    return [(p, a) for p, a in pairs if p.season_start_year in seasons]


def run_cli(args: argparse.Namespace) -> dict[str, Any]:
    started = time.perf_counter()
    data_root: Path = args.data_root.resolve()
    features_dir = (args.features_dir or (data_root / "processed" / FEATURES_DIRNAME)).resolve()
    output: Path = args.output.resolve()
    # Precheck BOTH outputs (and their mutual collision) before loading any
    # data, so a refused run never writes a partial evidence file.
    predictions_output: Path | None = (
        args.predictions_output.resolve() if args.predictions_output is not None else None
    )
    if predictions_output is not None and predictions_output == output:
        raise FileExistsError("evidence and predictions outputs collide")
    if output.exists():
        raise FileExistsError(f"refusing to overwrite evidence output {output}")
    if predictions_output is not None and predictions_output.exists():
        raise FileExistsError(f"refusing to overwrite predictions output {predictions_output}")
    chart_by_key, chart_info = _load_chart_seasons(features_dir)
    box_rows, box_info = _load_box_rows(data_root)
    gaps: list[str] = [str(g) for g in chart_info.get("gaps", [])] + [
        str(g) for g in box_info.get("gaps", [])
    ]

    eval_set = set(args.seasons)
    targets = [r for r in box_rows if r.season_start_year in eval_set]
    targets.sort(key=lambda r: (r.game_date, r.game_id, r.team_id))
    chart_sorted = sorted(
        chart_by_key.values(),
        key=lambda r: (max(r.game_date, r.observed_date), r.game_date, r.game_id, r.team_id),
    )
    box_sorted = sorted(box_rows, key=lambda r: (r.game_date, r.game_id, r.team_id))

    league_acc = _ZoneAcc()
    team_chart_acc: dict[str, _ZoneAcc] = defaultdict(_ZoneAcc)
    opp_chart_acc: dict[str, _ZoneAcc] = defaultdict(_ZoneAcc)
    team_box_acc: dict[str, BoxCounts] = defaultdict(BoxCounts)
    opp_box_acc: dict[str, BoxCounts] = defaultdict(BoxCounts)
    league_box_acc = BoxCounts()

    def _add_box(current: BoxCounts, extra: BoxCounts) -> BoxCounts:
        return BoxCounts(
            fga=current.fga + extra.fga,
            fgm=current.fgm + extra.fgm,
            fg3a=current.fg3a + extra.fg3a,
            fg3m=current.fg3m + extra.fg3m,
        )

    # Complete prior-season box aggregates for the exploratory controls.
    # A prior season's games all precede any game of the next season, so
    # these complete-season totals are strictly prior at every target date.
    ps_league_by_season: dict[int, BoxCounts] = defaultdict(BoxCounts)
    ps_team_by_season: dict[tuple[int, str], BoxCounts] = defaultdict(BoxCounts)
    for brow in box_rows:
        if brow.season_start_year is None:
            continue
        ps_league_by_season[brow.season_start_year] = _add_box(
            ps_league_by_season[brow.season_start_year], brow.counts
        )
        ps_team_by_season[brow.season_start_year, brow.team_id] = _add_box(
            ps_team_by_season[brow.season_start_year, brow.team_id], brow.counts
        )

    chart_idx = box_idx = 0
    predictions: list[ShootingPrediction] = []
    actuals: list[ActualTeamGame] = []
    flag_counts: Counter[str] = Counter()
    recon: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    idx = 0
    while idx < len(targets):
        day = targets[idx].game_date
        while (
            chart_idx < len(chart_sorted)
            and max(chart_sorted[chart_idx].game_date, chart_sorted[chart_idx].observed_date) < day
        ):
            row = chart_sorted[chart_idx]
            chart_idx += 1
            league_acc.add_zone_counts(row.counts)
            team_chart_acc[row.team_id].add_zone_counts(row.counts)
            if row.opp_team_id is not None:
                opp_chart_acc[row.opp_team_id].add_zone_counts(row.counts)
            else:
                recon["history"]["opp_unknown_team_games"] += 1
        while box_idx < len(box_sorted) and box_sorted[box_idx].game_date < day:
            brow = box_sorted[box_idx]
            box_idx += 1
            league_box_acc = _add_box(league_box_acc, brow.counts)
            team_box_acc[brow.team_id] = _add_box(team_box_acc[brow.team_id], brow.counts)
            if brow.opp_team_id is not None:
                opp_box_acc[brow.opp_team_id] = _add_box(opp_box_acc[brow.opp_team_id], brow.counts)
        while idx < len(targets) and targets[idx].game_date == day:
            target = targets[idx]
            idx += 1
            key = TeamGameKey(
                game_id=target.game_id,
                team_id=target.team_id,
                opp_team_id=target.opp_team_id,
                season_start_year=target.season_start_year,
                game_date=target.game_date,
            )
            pred = predict_from_aggregates(
                key,
                league_counts=league_acc.freeze(),
                team_counts=team_chart_acc[target.team_id].freeze(),
                opponent_counts=(
                    opp_chart_acc[target.opp_team_id].freeze()
                    if target.opp_team_id is not None
                    else ZoneCounts()
                ),
                box_league=league_box_acc,
                box_team=team_box_acc[target.team_id],
                box_opponent=(
                    opp_box_acc[target.opp_team_id]
                    if target.opp_team_id is not None
                    else BoxCounts()
                ),
                prior_season_box_league=(
                    ps_league_by_season[target.season_start_year - 1]
                    if target.season_start_year is not None
                    else BoxCounts()
                ),
                prior_season_box_team=(
                    ps_team_by_season[target.season_start_year - 1, target.team_id]
                    if target.season_start_year is not None
                    else BoxCounts()
                ),
            )
            chart_actual_row = chart_by_key.get((target.game_id, target.team_id))
            actual = ActualTeamGame(
                key=key,
                box=target.counts,
                chart=chart_actual_row.counts if chart_actual_row is not None else None,
                team_heave_attempts=(
                    chart_actual_row.team_heave_attempts if chart_actual_row is not None else 0
                ),
            )
            predictions.append(pred)
            actuals.append(actual)
            flag_counts.update(pred.flags)
            season_key = str(target.season_start_year)
            bucket = recon[season_key]
            bucket["box_team_games"] += 1
            bucket["box_fga"] += target.counts.fga
            bucket["team_heaves_excluded"] += actual.team_heave_attempts
            if chart_actual_row is not None:
                bucket["chart_team_games"] += 1
                bucket["chart_attempts"] += int(chart_actual_row.counts.total_att)
                bucket["chart_minus_box_fga"] += int(
                    chart_actual_row.counts.total_att - target.counts.fga
                )
                bucket["unknown_attempts"] += int(chart_actual_row.counts.att[3])
                bucket["xfg_covered_attempts"] += int(sum(chart_actual_row.counts.xfg_att))
            else:
                bucket["chart_missing_team_games"] += 1

    pairs = list(zip(predictions, actuals, strict=True))
    scores = [score_prediction(p, a) for p, a in pairs]
    summary: dict[str, Any] = {
        "version": VERSION,
        "evidence_label": EVIDENCE_LABEL,
        "evidence_note": (
            "Retrospective development replay on pinned historical artifacts; "
            "observed_date is a retrospective proxy, outcomes were previously "
            "inspected, and no prospective claim is made."
        ),
        "config": asdict(ShootingConfig()),
        "bootstrap": {
            "draws": args.bootstrap_draws,
            "seed": BOOTSTRAP_SEED,
            "primary_cluster": "monday_sunday_eastern_week",
        },
        "eval_seasons": sorted(eval_set),
        "gaps": gaps,
        "chart_input": chart_info,
        "box_input": box_info,
        "flag_counts": dict(sorted(flag_counts.items())),
        "reconciliation_by_season": {k: dict(sorted(v.items())) for k, v in sorted(recon.items())},
        "slices": summarize_scores(
            scores, bootstrap_draws=args.bootstrap_draws, seed=BOOTSTRAP_SEED
        ),
        "zone_calibration_by_slice": {
            name: zone_calibration(_slice_pairs(pairs, seasons))
            for name, seasons in SLICES
            if _slice_pairs(pairs, seasons)
        },
        "coverage_calibration_by_slice": {
            name: coverage_calibration(_slice_pairs(pairs, seasons))
            for name, seasons in SLICES
            if _slice_pairs(pairs, seasons)
        },
        "runtime_seconds": time.perf_counter() - started,
    }
    try:
        # ru_maxrss is bytes on macOS and KiB on Linux.
        summary["peak_memory_bytes"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (
            1 if sys_platform_is_darwin() else 1024
        )
    except (ValueError, OSError):
        summary["peak_memory_bytes"] = None

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.predictions_output is not None:
        _write_predictions_csv(args.predictions_output.resolve(), predictions)
    return summary


def sys_platform_is_darwin() -> bool:
    import sys

    return sys.platform == "darwin"


def predicted_three_share(arm: ArmPrediction) -> float:
    """Pregame predicted fraction of attempts that are threes, per arm."""
    return float(sum(s * t for s, t in zip(arm.mix, arm.three_frac, strict=True)))


def _write_predictions_csv(path: Path, predictions: Sequence[ShootingPrediction]) -> None:
    """Write the pure-pregame predictions file for downstream consumers (#556).

    Grading fields (actual eFG, actual attempts, heaves) are deliberately
    absent: actuals live only in the scorer. Per arm the file carries the
    reconstructed eFG%, predicted made-two and made-three rates per attempt
    and the predicted 3PA share, so expected counts can be rebuilt as
    ``attempts * rate`` without any grading input.
    """
    import csv

    if path.exists():
        raise FileExistsError(f"refusing to overwrite predictions {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = (
        [
            "game_id",
            "team_id",
            "opp_team_id",
            "season_start_year",
            "game_date",
            "cutoff_utc",
            "evidence_label",
            "flags",
            "league_chart_attempts",
            "team_chart_attempts",
            "opponent_chart_attempts",
            "team_xfg_coverage",
        ]
        + [f"pred_efg_{name}" for name in ARM_ORDER]
        + [f"made_two_rate_{name}" for name in ARM_ORDER]
        + [f"made_three_rate_{name}" for name in ARM_ORDER]
        + [f"pred_3pa_share_{name}" for name in ARM_ORDER]
        + [f"combined_mix_{z}" for z in ZONES]
        + [f"combined_conv_{z}" for z in ZONES]
    )
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for pred in predictions:
            combined = pred.arm("combined")
            row: dict[str, Any] = {
                "game_id": pred.game_id,
                "team_id": pred.team_id,
                "opp_team_id": pred.opp_team_id or "",
                "season_start_year": pred.season_start_year or "",
                "game_date": pred.game_date.isoformat(),
                "cutoff_utc": pred.cutoff_utc.isoformat(),
                "evidence_label": pred.evidence_label,
                "flags": ";".join(pred.flags),
                "league_chart_attempts": pred.league_chart_attempts,
                "team_chart_attempts": pred.team_chart_attempts,
                "opponent_chart_attempts": pred.opponent_chart_attempts,
                "team_xfg_coverage": (
                    "" if pred.team_xfg_coverage is None else pred.team_xfg_coverage
                ),
            }
            for name in ARM_ORDER:
                arm = pred.arm(name)
                row[f"pred_efg_{name}"] = arm.pred_efg
                row[f"made_two_rate_{name}"] = arm.pred_made_two_rate
                row[f"made_three_rate_{name}"] = arm.pred_made_three_rate
                row[f"pred_3pa_share_{name}"] = predicted_three_share(arm)
            for z, zone in enumerate(ZONES):
                row[f"combined_mix_{zone}"] = combined.mix[z]
                row[f"combined_conv_{zone}"] = combined.conv[z]
            writer.writerow(row)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--features-dir", type=Path, default=None)
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="evidence JSON (must not exist; keep outside the repo)",
    )
    parser.add_argument(
        "--predictions-output",
        type=Path,
        default=None,
        help="optional keyed predictions CSV (must not exist)",
    )
    parser.add_argument("--seasons", type=int, nargs="+", default=list(EVAL_SEASONS))
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    args = parser.parse_args(argv)
    summary = run_cli(args)
    print(
        json.dumps(
            {
                "version": summary["version"],
                "evidence_label": summary["evidence_label"],
                "slices": sorted(summary["slices"]),
                "flag_counts": summary["flag_counts"],
                "gaps": summary["gaps"],
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
