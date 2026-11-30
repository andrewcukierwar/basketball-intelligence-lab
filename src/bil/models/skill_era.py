"""Cutoff-safe league opportunity summaries for the age and era feature panel."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

from bil.features.box import FEATURES, MS_PER_36, Appearance, SeasonType
from bil.features.skill_history import target_of


@dataclass(frozen=True)
class OpportunitySummary:
    feature_code: str
    unit: Literal["fraction", "per_36_minutes"]
    numerator: int
    denominator: int
    observed: int
    missing: int
    zero_exposure: int
    cutoff: date
    latest_observed_date: date | None
    fallback: Literal["no_prior_observations", "missing_components", "zero_exposure"] | None

    @property
    def exposure(self) -> float:
        """Attempts for fractions and 36-minute units for rate counts."""
        scale = 1 if self.unit == "fraction" else MS_PER_36
        return self.denominator / scale

    @property
    def rate(self) -> float | None:
        return self.numerator / self.exposure if self.denominator else None


@dataclass
class _Totals:
    numerator: int = 0
    denominator: int = 0
    observed: int = 0
    missing: int = 0
    zero_exposure: int = 0
    latest: date | None = None

    def record(self, numerator: int, denominator: int, played: date) -> None:
        self.numerator += numerator
        self.denominator += denominator
        self.observed += 1
        if self.latest is None or played > self.latest:
            self.latest = played


def league_opportunity_summary(
    rows: Iterable[Appearance],
    cutoff: date,
    *,
    since: date | None = None,
    season_type: SeasonType | None = None,
) -> dict[str, OpportunitySummary]:
    """Aggregate available opportunities on Eastern dates in the window `[since, cutoff)`."""
    if since is not None and since > cutoff:
        raise ValueError("the league reference starts after its cutoff")
    totals = {feature.code: _Totals() for feature in FEATURES}
    for row in rows:
        if (
            row.game_date >= cutoff
            or (since is not None and row.game_date < since)
            or (season_type is not None and row.season_type != season_type)
        ):
            continue
        for feature in FEATURES:
            total = totals[feature.code]
            numerator, denominator, status = target_of(feature, row)
            if status == "missing_component":
                total.missing += 1
            elif status == "zero_exposure":
                total.zero_exposure += 1
            else:
                assert numerator is not None and denominator is not None
                total.record(numerator, denominator, row.game_date)

    result = {}
    for feature in FEATURES:
        total = totals[feature.code]
        fallback: Literal["no_prior_observations", "missing_components", "zero_exposure"] | None
        if total.observed:
            fallback = None
        elif total.zero_exposure:
            fallback = "zero_exposure"
        elif total.missing:
            fallback = "missing_components"
        else:
            fallback = "no_prior_observations"
        result[feature.code] = OpportunitySummary(
            feature.code,
            "fraction" if feature.scale == 1 else "per_36_minutes",
            total.numerator,
            total.denominator,
            total.observed,
            total.missing,
            total.zero_exposure,
            cutoff,
            total.latest,
            fallback,
        )
    return result
