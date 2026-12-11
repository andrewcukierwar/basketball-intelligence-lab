"""Bronze (``historical_pbp``) tier classification for 1996-2002 seasons (#491).

Bronze is an additive classification layer over the ADR-0022 M1 rows in
``bil.data.season_quality``. It never imports-or-mutates the gold thresholds
(97% per-type coverage, 0.1% unresolved): a bronze-eligible season typically
still reads ``fails_hard_limit`` under gold, and that status is carried
through unchanged for disclosure. The per-game hard correctness checks are
not relaxed at any tier (ADR-0022, ADR-0051): bronze eligibility requires
``invariants_failed == 0`` from a ``--run-checks`` season-quality pass.

Segregation is by construction: bronze years are admitted nowhere in the
gold/silver pin lists, and this module is the only bronze gate. Consumers
that want bronze builds must call :func:`require_bronze`.

Boundary rationale (#508 review of ADR-0068): the 2002--03 season start year
is included although 2003--04 has an identical measured profile (both one
playoff game short of gold, both pass these floors easily) - the cutoff is
scope, not quality. #491 built new seasons 1996--97..2001--02 and swept the
pre-existing 2001--02/2002--03 builds into the bronze-eligible receipt;
2003--04 was simply never swept in. 2002--03 is therefore dual-regime:
bronze-eligible here (both season types) while ADR-0045 enrols it
regular-season-only as ``HISTORY_ONLY`` (never an SPM target season or
origin). Its canonical rows exist under the ADR-0045 pins
(``issue-162-rows-v1`` / ``issue-490-rows-v1``), which is why no
``2002-03/issue-491-rows-v1`` row set was built. Bronze eligibility does not
override the ADR-0045 history-only restriction: any future bronze loader
must carry it for 2002--03 unless a later ADR supersedes it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

from bil.data.season_quality import SEASON_TYPES, M1Result, season_label

TIER_BRONZE = "bronze_historical_pbp"
#: Season start years admitted to the bronze tier (1996-97 through 2002-03).
BRONZE_START_YEARS: tuple[int, ...] = tuple(range(1996, 2003))
#: Per-season-type game coverage floor (gold: 0.97 each type, ADR-0022).
BRONZE_COVERAGE_FLOOR = 0.85
#: Whole-season unresolved-possession limit (gold: 0.001).
BRONZE_UNRESOLVED_LIMIT = 0.005

BronzeStatus = Literal[
    "bronze_eligible", "bronze_ineligible", "bronze_unverified", "not_bronze_year"
]


@dataclass(frozen=True)
class BronzeResult:
    """Bronze classification of one season, with the gold verdict disclosed."""

    year: int
    season: str
    status: BronzeStatus
    coverage: tuple[dict[str, Any], ...]
    unresolved: int
    unresolved_possessions: int
    unresolved_share: float
    unresolved_limit: float
    invariants_failed: int | None
    failures: tuple[str, ...]
    warnings: tuple[str, ...]
    gold_revised_status: str

    @property
    def eligible(self) -> bool:
        return self.status == "bronze_eligible"


def classify_bronze(
    m1: M1Result,
    *,
    coverage_floor: float = BRONZE_COVERAGE_FLOOR,
    unresolved_limit: float = BRONZE_UNRESOLVED_LIMIT,
    years: tuple[int, ...] = BRONZE_START_YEARS,
) -> BronzeResult:
    """Classify one season's M1 rows under the bronze contract. Fail-closed.

    Rules, in order: non-bronze year -> ``not_bronze_year``; hard checks not
    run -> ``bronze_unverified``; hard checks failing -> ineligible; every
    season type must meet the coverage floor with a non-zero denominator
    (per-type, not pooled); whole-season unresolved share must not exceed
    the limit. M1 warnings (strata, per-type unresolved) pass through.
    """
    if not 0.0 <= coverage_floor <= 1.0 or not 0.0 <= unresolved_limit <= 1.0:
        raise ValueError("bronze coverage_floor and unresolved_limit must lie in [0, 1]")
    label = season_label(m1.year)
    coverage = tuple(
        {
            **dict(row),
            "bronze_floor": coverage_floor,
            "meets_bronze_floor": bool(row.get("expected"))
            and (row.get("coverage") or 0) >= coverage_floor,
        }
        for row in m1.coverage
    )
    season_row = next((r for r in m1.unresolved if r.get("season_type") == "season"), {})
    unresolved = int(season_row.get("unresolved") or 0)
    possessions = int(season_row.get("possessions") or 0)
    share_raw = season_row.get("unresolved_share")
    share = float(share_raw) if share_raw is not None else float("nan")

    def done(status: BronzeStatus, failures: tuple[str, ...]) -> BronzeResult:
        return BronzeResult(
            year=m1.year,
            season=label,
            status=status,
            coverage=coverage,
            unresolved=unresolved,
            unresolved_possessions=possessions,
            unresolved_share=share,
            unresolved_limit=unresolved_limit,
            invariants_failed=m1.invariants_failed,
            failures=failures,
            warnings=tuple(m1.warnings),
            gold_revised_status=m1.revised_status,
        )

    if m1.year not in years:
        return done("not_bronze_year", ())
    if m1.invariants_failed is None:
        return done(
            "bronze_unverified", (f"{label}: hard checks not run (invariants_failed unknown)",)
        )
    failures: list[str] = []
    if m1.invariants_failed != 0:
        failures.append(f"{label}: {m1.invariants_failed} hard correctness checks fail")
    by_type: dict[str, dict[str, Any]] = {}
    for r in coverage:
        if r.get("season_type") not in SEASON_TYPES:
            continue
        key = str(r["season_type"])
        # Duplicate rows (never emitted by the M1 producer) keep the worst coverage.
        if key not in by_type or (r.get("coverage") or 0) < (by_type[key].get("coverage") or 0):
            by_type[key] = r
    for season_type in SEASON_TYPES:
        row = by_type.get(season_type)
        if row is None or not row.get("expected"):
            failures.append(f"{label} {season_type}: no expected games in build")
            continue
        cov_raw = row.get("coverage")
        cov = float(cov_raw) if cov_raw is not None else float("nan")
        if math.isnan(cov) or cov < coverage_floor:
            failures.append(
                f"{label} {season_type}: game coverage {cov:.1%} below bronze floor {coverage_floor:.0%}"
            )
    if not possessions:
        failures.append(f"{label}: no canonical possessions in build")
    elif math.isnan(share) or share > unresolved_limit:
        failures.append(
            f"{label} season: unresolved possessions {share:.3%} above bronze limit {unresolved_limit:.1%}"
        )
    return done("bronze_ineligible" if failures else "bronze_eligible", tuple(failures))


def bronze_row(result: BronzeResult, *, pilot_manifest_sha256: str) -> dict[str, Any]:
    """One flat disclosure row binding the classification to an exact pilot build."""
    by_type = {str(r.get("season_type")): r for r in result.coverage}
    row: dict[str, Any] = {
        "season": result.season,
        "season_start_year": result.year,
        "tier": TIER_BRONZE,
        "bronze_status": result.status,
        "gold_revised_status": result.gold_revised_status,
        "invariants_failed": "" if result.invariants_failed is None else result.invariants_failed,
        "unresolved": result.unresolved,
        "unresolved_possessions": result.unresolved_possessions,
        "unresolved_share": result.unresolved_share,
        "bronze_unresolved_limit": result.unresolved_limit,
        "failures": " | ".join(result.failures),
        "warnings": " | ".join(result.warnings),
        "pilot_manifest_sha256": pilot_manifest_sha256,
    }
    for season_type in SEASON_TYPES:
        r = by_type.get(season_type, {})
        row[f"{season_type}_expected"] = int(r.get("expected", 0))
        row[f"{season_type}_accepted"] = int(r.get("accepted", 0))
        cov_value = r.get("coverage")
        row[f"{season_type}_coverage"] = float(cov_value) if cov_value is not None else None
        if isinstance(row[f"{season_type}_coverage"], float) and math.isnan(
            row[f"{season_type}_coverage"]
        ):
            row[f"{season_type}_coverage"] = None
        row[f"{season_type}_bronze_floor"] = float(r.get("bronze_floor", BRONZE_COVERAGE_FLOOR))
        row[f"{season_type}_meets_bronze_floor"] = bool(r.get("meets_bronze_floor", False))
    return row


def require_bronze(result: BronzeResult) -> BronzeResult:
    """Return ``result`` if bronze-eligible, else raise. Gate for bronze-only loaders."""
    if not result.eligible:
        detail = "; ".join(result.failures) or result.status
        raise ValueError(f"Season {result.season} is not bronze-eligible ({detail})")
    return result
