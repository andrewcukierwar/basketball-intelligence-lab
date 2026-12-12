"""Prospective qualification of the ten-arm M11 reference for M12 game forecasts (#541).

Historical reproducibility (#536, ``m12_reference``) does not establish that the frozen
methods can produce point-in-time predictions from the modern feed within budget. This
module inventories every frozen arm, probes the archived exports read-only, rehearses a
small date-subsetted slice of prior game-days (checked snapshots, projected minutes
recomputed deterministically from a shared box index, frozen calibration heads and
ensemble weights), and publishes a comparator manifest with an explicit per-arm
readiness decision. ``ei_daily`` is at best ``conditionally_ready``: its 2026 refresh
carries its own manifest-derived config identity, and equivalence of that refresh
config to the frozen M11 pin is unconfirmed, which gates the decision (see
``refresh_config_equivalence_unconfirmed``).

Classification rule (recorded, not silently decided): ``permitted_daily_update`` states
whether the arm's frozen *method definition* produces daily as-of snapshots that may be
refit under the frozen config (weights, heads and preprocessing stay fixed). It does not
imply a live 2026-27 producer exists. ``live_producer_2026_27`` is recorded separately,
and prospective readiness requires it plus 2026 coverage plus a successful 2026
rehearsal. On current evidence only ``ei_daily`` has a live 2026-27 producer (the #43
refresh on reconciled 2026-27 silver, #304); the other nine arms end at season 2025 in
their archived exports. The reduced diagnostic below is therefore named separately and
cannot support a "beat the M11 ensemble" claim (``m12-contract.md`` gates).

Archived #349 files are only read: parquet is read through DuckDB in-memory connections
and the rating-cache DuckDB file is opened ``read_only=True``. Nothing here writes to
the data tree; CLI output is a single refuse-overwrite JSON file outside the repo.
"""

from __future__ import annotations

import argparse
import csv
import json
import resource
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file
from bil.evaluation import m11_final
from bil.evaluation.m11 import calibrate, game_raw
from bil.evaluation.m11_final_supplement import REPORT_SHA256, verify_report
from bil.evaluation.m11_inputs import BASELINES
from bil.evaluation.m11_ratings import (
    DailyRatings,
    RatingAdapter,
    RatingSnapshot,
    checked_snapshot,
)
from bil.evaluation.m12_reference import (
    ARMS,
    BASE,
    EXPECTED_PACE,
    ensemble_prediction,
    pin_exports,
    records_digest,
)
from bil.models.spm_build import read_json
from bil.models.team_outcomes import BoxIndex, Game, project_minutes

FloatArray = NDArray[np.float64]

QUALIFY_VERSION = "m12-prospective-qualification-v1"
MANIFEST_VERSION = "m12-prospective-comparator-v1"
ISSUE = 541
REDUCED_DIAGNOSTIC_NAME = "m12-reduced-ei-diagnostic"
REDUCED_DIAGNOSTIC_DISCLAIMER = (
    "Reduced diagnostic only (ei_daily alone). It cannot support a claim of beating "
    "the ten-arm M11 ensemble; the full ten-arm reference remains the hurdle."
)
EI_2026_REFRESH_REL = Path("processed/2026-27/issue-304-ei-refresh-v1")
EI_2026_BOX_REL = Path("processed/2026-27/issue-303-espn-box-crosswalk-v1")
CACHE_REL = Path("processed/m11/issue-347-four-model-v1/rating-cache/replay.duckdb")
# Blocking reason gating ei_daily to conditionally_ready (never prospective_ready)
# until an explicit equivalence mapping from the 2026 refresh config identity to the
# frozen M11 ei_daily pin exists in code/data.
EI_REFRESH_EQUIVALENCE_REASON = "refresh_config_equivalence_unconfirmed"
# Pinned identity of the real #304 refresh manifests (config+parents+version digest,
# computed by ei_refresh_config_id). The real-data adapter path raises on drift from
# this pin; synthetic tests inject a different expected ID explicitly.
EI_REFRESH_CONFIG_ID_PIN = "d68bcb1c345d43439be9b717af0ff9cdb88b08a6cc5fe2bc285bd2d63aa1b655"
EVIDENCE_CLASS = (
    "Experimental development evidence. Gold previously inspected, Silver "
    "2025-26 development-exposed, 2026-27 silver preliminary. Retrospective "
    "rehearsal on archived exports; only ei_daily has a live 2026-27 producer."
)

# Arms scored through the M11 rating cache (no canonical parquet artifact in the freeze).
CACHE_ARMS = ("ei_daily", "darko_dpm", "lebron")

PermittedDailyUpdate = Literal["snapshot_refit_under_frozen_config", "none"]


@dataclass(frozen=True)
class _ProducerInfo:
    producer_module: str
    permitted_daily_update: PermittedDailyUpdate
    permitted_basis: str
    live_producer_2026_27: bool
    live_transform_needed: str
    identity_source: str
    refresh_clock: str
    cold_prior_source: str


_ID_FROZEN_VS_MODERN = (
    "Frozen export: int NBA player_id (canonical). Modern 2026-27 feed: VARCHAR "
    "nba_player_id in the ESPN crosswalk (issue-303) with match_status; a validated "
    "cast/match-status transform into canonical int IDs is missing in this producer."
)

PRODUCERS: dict[str, _ProducerInfo] = {
    "epm_v2": _ProducerInfo(
        "bil.models.epm.v2_validate",
        "snapshot_refit_under_frozen_config",
        "Daily runner (stages 2/3) fits every origin on strictly earlier rows under the "
        "frozen EPM v2 config; native head/cold pair attached per origin by native_heads.",
        False,
        "2026 SeasonUniverse inputs from reconciled modern rows plus a canonical-parquet "
        "writer; no 2026-27 daily producer is wired.",
        _ID_FROZEN_VS_MODERN,
        "Daily pregame: snapshot as_of = game date, fit_through strictly before as_of.",
        "Native head cold pair (epm v2_validate.native_heads); not in the freeze entry.",
    ),
    "ei_daily": _ProducerInfo(
        "bil.models.ei_2027_silver_refresh",
        "snapshot_refit_under_frozen_config",
        "Daily EI refresh_origin refits under the W2/8000/8000 refresh config; the #304 "
        "producer runs it on reconciled 2026-27 silver (origins 2026-11-15/12-01). The "
        "refresh adapter identity is a digest of the refresh manifest's "
        "config+parents+version — never the frozen M11 pin (b3cf2c9c… is the shared "
        "M9.6 archive hash, also darko_dpm's, not an EI identity).",
        True,
        "Canonical RatingSnapshot adapter for the refresh ratings.csv (built here for "
        "rehearsal, carrying the refresh-derived config ID) and a 2026 season pin in "
        "the canonical M11 loader. Equivalence of the refresh config identity to the "
        "M11 ei_daily pin is UNCONFIRMED: readiness gates ei_daily to "
        "conditionally_ready with blocking reason "
        "refresh_config_equivalence_unconfirmed until an explicit mapping exists.",
        "Frozen cache: int NBA player_id. 2026 refresh ratings.csv: int player_id "
        "already derived through the issue-303 crosswalk inside the #304 producer.",
        "Daily cutoff (midnight America/New_York on game date D; observations strictly "
        "before cutoff), matching the M12 contract daily clock.",
        "Snapshot-carried cold pair from the M9.6 cache heads (historical) and from the "
        "refresh ratings.csv cold_offense/cold_defense columns (2026).",
    ),
    "darko_dpm": _ProducerInfo(
        "bil.models.darko.validation",
        "snapshot_refit_under_frozen_config",
        "M9.6 daily DPM fits (fit_dpm_as_of on possessions strictly before cutoff) under "
        "the frozen archive config.",
        False,
        "2026 pinned season rows/box-skill inputs and an M9.6-style cache builder for "
        "the modern feed; no live producer is wired.",
        _ID_FROZEN_VS_MODERN,
        "Daily pregame as-of fits; snapshot as_of = game date.",
        "Snapshot-carried cold pair from the M9.6 cache heads; not in the freeze entry.",
    ),
    "lebron": _ProducerInfo(
        "bil.models.lebron.validation",
        "snapshot_refit_under_frozen_config",
        "Daily as-of LEBRON v2 fits on strictly earlier possessions under "
        "lebron-freeze-v2 (lag-1 benchmark rater).",
        False,
        "2026 luck/box-prior input pins and a rating-cache builder for the modern feed; "
        "no live 2026-27 producer is wired.",
        _ID_FROZEN_VS_MODERN,
        "Daily pregame as-of fits; snapshot as_of = game date, fit_through before it.",
        "Snapshot-carried cold pair from cache heads; game_cold -2.7 in the M11 loader.",
    ),
    "openrapm": _ProducerInfo(
        "bil.models.openrapm.reference",
        "snapshot_refit_under_frozen_config",
        "Daily cutoff ridge refits within each season partition (fit_through and "
        "carryover strictly before cutoff) under openrapm-freeze-v3 and its pinned "
        "upstream prior RAPM parent.",
        False,
        "A 2026 season partition: upstream prior parent for 2026 plus daily cutoff "
        "refits on modern rows; partition writer exists only for pinned seasons.",
        _ID_FROZEN_VS_MODERN,
        "Per-season partition with daily cutoffs; cutoff = game date.",
        "Zero cold pair in the M11 loader (heads carry the scoring level only).",
    ),
    "pipm_classic": _ProducerInfo(
        "bil.models.pipm.rating",
        "snapshot_refit_under_frozen_config",
        "Asof clock refits PIPM on games strictly before each cutoff under "
        "pipm-freeze-v1, carrying the previous-season descriptive rating.",
        False,
        "2026 canonical stint/box inputs and a pipm rating run under the frozen config; "
        "freeze status is historical for the M11 harness (ADR-0058).",
        _ID_FROZEN_VS_MODERN,
        "Asof: every regular-season game date as cutoff, inputs strictly before it.",
        "Frozen cold_prior [-1.7, -0.3] in the freeze entry.",
    ),
    "bpm_bpm2": _ProducerInfo(
        "bil.models.bpm.rating",
        "snapshot_refit_under_frozen_config",
        "Asof clock refits BPM 2.0 on inputs strictly before each cutoff under "
        "bpm-freeze-v3 (check_freeze passes at HEAD per the freeze entry).",
        False,
        "2026 canonical inputs for the bpm rating pipeline; no live producer is wired.",
        _ID_FROZEN_VS_MODERN,
        "Asof: every regular-season game date (and the day after the last) as cutoff.",
        "Frozen cold_prior [-1.7, -0.3] in the freeze entry.",
    ),
    "xpm": _ProducerInfo(
        "bil.models.xpm.rolling",
        "snapshot_refit_under_frozen_config",
        "Rolling daily layers (P/B90 box, M60 on-court) at every evaluation date using "
        "games strictly before the cutoff and dated parents under xpm-freeze-v2.",
        False,
        "2026 dated parents (box priors, RAPM prior, stack features) from modern rows; "
        "freeze is historical at HEAD and bound in M11 by export hash (ADR-0063/0071).",
        _ID_FROZEN_VS_MODERN,
        "Rolling daily: evaluation-date cutoffs, windows strictly before cutoff.",
        "Frozen game_cold -2.0 in the freeze entry (no cold_prior pair listed).",
    ),
    "current_pulse": _ProducerInfo(
        "bil.models.pulse.rolling",
        "snapshot_refit_under_frozen_config",
        "Rolling three-season box prior at every evaluation date (strictly earlier "
        "games, decay-weighted) through the dated parent's fold models under "
        "pulse-freeze-v1 for the replayed exports.",
        False,
        "2026 box/shot rolling inputs for the modern feed; the live pulse-freeze-v2 "
        "rebind (ADR-0074) is not the freeze under which the M11 exports were made.",
        _ID_FROZEN_VS_MODERN,
        "Rolling daily: every regular-season game date, three-season strictly-earlier window.",
        "Snapshot-carried cold values from the canonical export; none in freeze entry.",
    ),
    "arc": _ProducerInfo(
        "bil.models.arc_loki.validation",
        "snapshot_refit_under_frozen_config",
        "Daily evaluation snapshots under frozen ARC parameters (arc.py: frozen "
        "s_O/s_D/lambda/k/h for 2023+ daily snapshots); activity requires play "
        "strictly before as_of within 365 days.",
        False,
        "2026 EBV/action-EV prior inputs and a canonical writer; the arc-loki freeze "
        "replays only at its pinned commit, so any code change needs a new freeze path.",
        _ID_FROZEN_VS_MODERN,
        "Daily evaluation snapshots; as_of = game date, inputs strictly before it.",
        "Snapshot-carried cold values from the canonical export; none in freeze entry.",
    ),
}


@dataclass(frozen=True)
class ArmInventory:
    """One frozen arm: fixed settings, permitted update, and what live running needs."""

    arm: str
    family: str
    config_hash: str
    freeze: str
    artifact: str | None
    artifact_sha256: str | None
    source_kind: str
    cold_prior: tuple[float, float] | None
    game_cold: float | None
    game_replacement_total: float | str | None
    freeze_status: str | None
    # Report-dependent fields: filled by build_arm_inventory(freeze, report) and by
    # the lazy ARM_INVENTORY loader when the published report is locatable; None in a
    # freeze-only inventory (never silently dropped from the record).
    calibration_head_projected: dict[str, float] | None
    intercept: float | None
    producer_module: str
    permitted_daily_update: PermittedDailyUpdate
    permitted_basis: str
    live_producer_2026_27: bool
    live_transform_needed: str
    identity_source: str
    refresh_clock: str
    cold_prior_source: str

    def record(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "family": self.family,
            "config_hash": self.config_hash,
            "freeze": self.freeze,
            "artifact": self.artifact,
            "artifact_sha256": self.artifact_sha256,
            "source_kind": self.source_kind,
            "cold_prior": list(self.cold_prior) if self.cold_prior is not None else None,
            "game_cold": self.game_cold,
            "game_replacement_total": self.game_replacement_total,
            "freeze_status": self.freeze_status,
            "calibration_head_projected": (
                dict(self.calibration_head_projected)
                if self.calibration_head_projected is not None
                else None
            ),
            "intercept": self.intercept,
            "producer_module": self.producer_module,
            "permitted_daily_update": self.permitted_daily_update,
            "permitted_basis": self.permitted_basis,
            "live_producer_2026_27": self.live_producer_2026_27,
            "live_transform_needed": self.live_transform_needed,
            "identity_source": self.identity_source,
            "refresh_clock": self.refresh_clock,
            "cold_prior_source": self.cold_prior_source,
        }


def require_config_hash(arm: str, actual: str, expected: str) -> None:
    """Fail closed on any config-hash drift from the frozen pin."""
    if actual != expected:
        raise ValueError(f"{arm}: config_hash drift actual={actual} expected={expected}")


def _nested(payload: Mapping[str, Any], *path: str) -> Mapping[str, Any]:
    node: Any = payload
    for key in path:
        if not isinstance(node, Mapping) or key not in node:
            raise ValueError(f"Frozen record is missing {'.'.join(path)}")
        node = node[key]
    if not isinstance(node, Mapping):
        raise ValueError(f"Frozen record {'.'.join(path)} is not a mapping")
    return node


def _float_map(values: Mapping[str, Any], what: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for key, value in values.items():
        number = float(value)
        if not np.isfinite(number):
            raise ValueError(f"{what}:{key}: non-finite frozen value")
        out[str(key)] = number
    return out


def build_arm_inventory(
    freeze: Mapping[str, Any], report: Mapping[str, Any] | None = None
) -> tuple[ArmInventory, ...]:
    """Derive the ten-arm inventory from the #349 freeze pins plus the producer table.

    Fixed settings (config hash, freeze, artifact digests, cold/game-cold priors)
    come from the freeze; calibration head and intercept additionally come from the
    published M11 report when one is supplied. With ``report=None`` those two fields
    are explicitly ``None`` (freeze-only inventory) rather than fabricated. The
    permitted-update classification and live-producer fields come from the explicit
    ``PRODUCERS`` table above; an arm missing there fails closed rather than defaulting.
    A supplied report missing any arm's head/intercept also fails closed.
    """
    pins = {str(pin["arm"]): pin for pin in pin_exports(freeze)}
    models = _nested(freeze, "models")
    heads: Mapping[str, Any] = {}
    intercepts_raw: Mapping[str, Any] = {}
    if report is not None:
        heads = _nested(report, "m11", "heads", "projected")
        intercepts_raw = _nested(report, "m11", "development_intercepts")
    out: list[ArmInventory] = []
    for arm in ARMS:
        if arm not in PRODUCERS:
            raise ValueError(f"{arm}: no producer classification recorded")
        if arm not in pins or arm not in models:
            raise ValueError(f"{arm}: missing from the #349 freeze")
        if report is not None and (arm not in heads or arm not in intercepts_raw):
            raise ValueError(f"{arm}: missing frozen head/intercept in the M11 report")
        entry = models[arm]
        pin = pins[arm]
        producer = PRODUCERS[arm]
        cold_raw = entry.get("cold_prior")
        cold_prior = None if cold_raw is None else (float(cold_raw[0]), float(cold_raw[1]))
        game_cold_raw = entry.get("game_cold")
        replacement = pin.get("game_replacement_total")
        out.append(
            ArmInventory(
                arm=arm,
                family=str(pin["family"]),
                config_hash=str(pin["config_hash"]),
                freeze=str(pin["freeze"]),
                artifact=str(pin["artifact"]) if "artifact" in pin else None,
                artifact_sha256=str(pin["artifact_sha256"]) if "artifact_sha256" in pin else None,
                source_kind=(
                    "canonical_parquet"
                    if "artifact" in pin
                    else "openrapm_partitions"
                    if "partitions_sha256" in pin
                    else "rating_cache"
                ),
                cold_prior=cold_prior,
                game_cold=None if game_cold_raw is None else float(game_cold_raw),
                game_replacement_total=replacement
                if isinstance(replacement, (float, int, str)) or replacement is None
                else str(replacement),
                freeze_status=str(entry["freeze_status"])
                if entry.get("freeze_status") is not None
                else None,
                calibration_head_projected=(
                    _float_map(heads[arm], f"{arm} head") if report is not None else None
                ),
                intercept=float(intercepts_raw[arm]) if report is not None else None,
                producer_module=producer.producer_module,
                permitted_daily_update=producer.permitted_daily_update,
                permitted_basis=producer.permitted_basis,
                live_producer_2026_27=producer.live_producer_2026_27,
                live_transform_needed=producer.live_transform_needed,
                identity_source=producer.identity_source,
                refresh_clock=producer.refresh_clock,
                cold_prior_source=producer.cold_prior_source,
            )
        )
    return tuple(out)


def _research_candidates(name: str) -> tuple[Path, ...]:
    """Committed ``docs/research`` locations, checkout-relative then cwd-relative.

    The module-relative candidate works in a source checkout (``PYTHONPATH=src``);
    the cwd candidate covers a pip-installed package run from a repository root
    (the hosted-CI layout, where ``docs/research`` is not shipped in the wheel).
    """
    return (
        Path(__file__).resolve().parents[3] / "docs" / "research" / name,
        Path.cwd() / "docs" / "research" / name,
    )


def research_file(name: str) -> Path:
    """Locate a committed research file or fail loudly listing the searched paths."""
    candidates = _research_candidates(name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    searched = ", ".join(str(candidate) for candidate in candidates)
    raise FileNotFoundError(f"Committed research file {name} not found; searched: {searched}")


def _find_research_file(name: str) -> Path | None:
    for candidate in _research_candidates(name):
        if candidate.is_file():
            return candidate
    return None


def verified_frozen_inputs(
    report_path: Path | None = None, freeze_path: Path | None = None
) -> tuple[dict[str, Any], dict[str, Any], str, str]:
    """Load the committed freeze+report after pinning both digests (fail closed).

    Mirrors ``m12_reference.replay``: the report must match the published
    ``REPORT_SHA256`` pin (via ``m11_final_supplement.verify_report``) and
    ``report["freeze_sha256"]`` must equal the freeze file's SHA-256. A substituted
    report or a mismatched freeze raises instead of sealing downstream. Returns
    ``(freeze, report, freeze_sha256, report_sha256)``.
    """
    resolved_report = (
        report_path if report_path is not None else research_file(m11_final.REPORT.name)
    )
    resolved_freeze = (
        freeze_path if freeze_path is not None else research_file(m11_final.FREEZE.name)
    )
    report = verify_report(resolved_report)
    report_sha256 = sha256_file(resolved_report)
    if report_sha256 != REPORT_SHA256:  # verify_report already enforces; belt & braces
        raise ValueError(
            f"The M11 final report differs from its published version ({report_sha256})"
        )
    freeze_sha256 = sha256_file(resolved_freeze)
    if str(report.get("freeze_sha256")) != freeze_sha256:
        raise ValueError("The M11 final report and freeze manifest differ")
    freeze: dict[str, Any] = dict(read_json(resolved_freeze))
    return freeze, report, freeze_sha256, report_sha256


def load_frozen_report(path: Path | None = None) -> dict[str, Any]:
    """The published M11 report, verified against its pinned digest.

    With no explicit path the committed report is located (checkout or repo-root
    cwd) and a missing file raises ``FileNotFoundError`` — never a silent empty.
    A substituted file raises via ``verify_report``'s pinned SHA-256.
    """
    resolved = path if path is not None else research_file(m11_final.REPORT.name)
    return verify_report(resolved)


def frozen_weights(
    report: Mapping[str, Any],
) -> tuple[dict[str, list[float]], dict[str, list[float]], dict[str, list[str]]]:
    """Game/possession weights and ensemble members from the published report."""
    development = _nested(report, "analysis", "development")
    game_weights_raw = _nested(development, "game_weights")
    poss_weights_raw = _nested(development, "possession_weights")
    members_raw = _nested(development, "members")
    game_weights = {str(k): [float(x) for x in v] for k, v in game_weights_raw.items()}
    poss_weights = {str(k): [float(x) for x in v] for k, v in poss_weights_raw.items()}
    members = {str(k): [str(x) for x in v] for k, v in members_raw.items()}
    if members.get("all") != list(ARMS) or members.get("base") != list(BASE):
        raise ValueError("Ensemble members in the report differ from the registered sets")
    for weights in (game_weights, poss_weights):
        for name in ("all", "base"):
            if name not in weights:
                raise ValueError(f"Missing frozen {name} ensemble weights")
    return game_weights, poss_weights, members


def _with_report_fields(
    inventory: Sequence[ArmInventory], report: Mapping[str, Any]
) -> tuple[ArmInventory, ...]:
    """Fill calibration head/intercept from the published report (strict, fail-closed)."""
    heads = _nested(report, "m11", "heads", "projected")
    intercepts_raw = _nested(report, "m11", "development_intercepts")
    out: list[ArmInventory] = []
    for item in inventory:
        if item.arm not in heads or item.arm not in intercepts_raw:
            raise ValueError(f"{item.arm}: missing frozen head/intercept in the M11 report")
        out.append(
            replace(
                item,
                calibration_head_projected=_float_map(heads[item.arm], f"{item.arm} head"),
                intercept=float(intercepts_raw[item.arm]),
            )
        )
    return tuple(out)


def _load_default_inventory() -> tuple[ArmInventory, ...]:
    """Ten-arm inventory from the committed freeze + PRODUCERS constants.

    The freeze is essential: if it cannot be located this raises
    ``FileNotFoundError`` (loud at the use site, never a silent empty tuple).
    The published report is an enrichment only: when locatable it fills the
    head/intercept fields, otherwise they stay explicitly ``None``.
    """
    freeze = dict(read_json(research_file(m11_final.FREEZE.name)))
    inventory = build_arm_inventory(freeze)
    report_path = _find_research_file(m11_final.REPORT.name)
    if report_path is not None:
        inventory = _with_report_fields(inventory, load_frozen_report(report_path))
    return inventory


_ARM_INVENTORY_CACHE: tuple[ArmInventory, ...] | None = None


def __getattr__(name: str) -> Any:
    """Lazy ``ARM_INVENTORY`` (PEP 562): built on first access, never at import.

    Importing this module must succeed in any layout (source checkout or
    pip-installed package without ``docs/research`` shipped); accessing
    ``ARM_INVENTORY`` builds the ten-arm inventory from committed inputs or
    raises a clear ``FileNotFoundError``.
    """
    if name == "ARM_INVENTORY":
        global _ARM_INVENTORY_CACHE
        if _ARM_INVENTORY_CACHE is None:
            _ARM_INVENTORY_CACHE = _load_default_inventory()
        return _ARM_INVENTORY_CACHE
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def frozen_heads_intercepts(
    report: Mapping[str, Any],
) -> tuple[dict[str, dict[str, float]], dict[str, float]]:
    """Projected game heads and development intercepts for all twelve names."""
    heads_raw = _nested(report, "m11", "heads", "projected")
    intercepts_raw = _nested(report, "m11", "development_intercepts")
    heads: dict[str, dict[str, float]] = {}
    for arm in (*ARMS, *BASELINES):
        if arm not in heads_raw or arm not in intercepts_raw:
            raise ValueError(f"{arm}: missing frozen head/intercept")
        head = _float_map(heads_raw[arm], f"{arm} head")
        if set(head) != {"a", "b", "sigma"}:
            raise ValueError(f"{arm}: projected head must carry exactly a/b/sigma")
        heads[arm] = head
    intercepts = {arm: float(intercepts_raw[arm]) for arm in (*ARMS, *BASELINES)}
    return heads, intercepts


# --- coverage probe (read-only) ---------------------------------------------------------------


def _season_expr(column: str) -> str:
    return f"CASE WHEN month({column}) >= 7 THEN year({column}) ELSE year({column}) - 1 END"


def _parquet_probe(path: Path, date_column: str) -> dict[str, Any]:
    """Min/max dates and season span of one parquet file, opened read-only by DuckDB."""
    import duckdb

    if not path.is_file():
        return {"path": str(path), "exists": False, "rows": None}
    with duckdb.connect() as db:
        columns = [
            str(row[0])
            for row in db.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]).fetchall()
        ]
        if date_column not in columns:
            raise ValueError(f"{path}: missing date column {date_column}")
        has_season = "season" in columns
        season_min = "min(season)" if has_season else f"min({_season_expr(date_column)})"
        season_max = "max(season)" if has_season else f"max({_season_expr(date_column)})"
        row = db.execute(
            f"SELECT count(*), min({date_column}), max({date_column}), "
            f"count(DISTINCT {date_column}), {season_min}, {season_max} FROM read_parquet(?)",
            [str(path)],
        ).fetchone()
    assert row is not None
    return {
        "path": str(path),
        "exists": True,
        "rows": int(row[0]),
        "date_column": date_column,
        "as_of_min": str(row[1]) if row[1] is not None else None,
        "as_of_max": str(row[2]) if row[2] is not None else None,
        "distinct_as_of_dates": int(row[3]),
        "season_min": int(row[4]) if row[4] is not None else None,
        "season_max": int(row[5]) if row[5] is not None else None,
    }


def _ei_refresh_probe(data: Path) -> dict[str, Any]:
    """2026-27 EI refresh origins under the data tree (CSV/JSON reads only)."""
    root = data / EI_2026_REFRESH_REL
    origins_root = root / "rehearsal_origins"
    if not origins_root.is_dir():
        return {"root": str(root), "exists": False, "origins": []}
    origins: list[dict[str, Any]] = []
    for ratings_path in sorted(origins_root.glob("*/*/ratings.csv")):
        with ratings_path.open(newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        as_ofs = sorted({row["as_of"] for row in rows})
        players = {row["player_id"] for row in rows}
        manifest_path = ratings_path.parent / "manifest.json"
        manifest: dict[str, Any] = {}
        if manifest_path.is_file():
            manifest = dict(read_json(manifest_path))
        origins.append(
            {
                "origin_dir": str(ratings_path.parent),
                "artifact_id": manifest.get("artifact_id"),
                "origin": manifest.get("origin"),
                "rows": len(rows),
                "players": len(players),
                "as_of_min": as_ofs[0] if as_ofs else None,
                "as_of_max": as_ofs[-1] if as_ofs else None,
                "ratings_sha256": sha256_file(ratings_path),
                "config": manifest.get("config"),
                "version": manifest.get("version"),
                "mode": (
                    manifest.get("source_resolution", {}).get("mode")
                    if isinstance(manifest.get("source_resolution"), Mapping)
                    else None
                ),
                "working_tree_clean": manifest.get("working_tree_clean"),
            }
        )
    return {"root": str(root), "exists": True, "origins": origins}


def probe_coverage(data: Path, freeze: Mapping[str, Any]) -> dict[str, Any]:
    """Read-only min/max as-of coverage per arm artifact, partition and cache table.

    Never writes to the archived #349 files: parquet reads run on an in-memory DuckDB
    connection and the rating-cache file is opened with ``read_only=True``. Missing
    files are recorded with ``exists=False`` (readiness then fails closed), not raised.
    """
    import duckdb

    pins = {str(pin["arm"]): pin for pin in pin_exports(freeze)}
    arms: dict[str, Any] = {}
    cache_path = data / CACHE_REL
    cache_by_model: dict[str, dict[str, Any]] = {}
    if cache_path.is_file():
        with duckdb.connect(str(cache_path), read_only=True) as db:
            for model_id, rows, a_min, a_max, distinct, s_min, s_max in db.execute(
                "SELECT model_id, count(*), min(as_of_date), max(as_of_date), "
                f"count(DISTINCT as_of_date), min({_season_expr('as_of_date')}), "
                f"max({_season_expr('as_of_date')}) FROM ratings GROUP BY model_id ORDER BY 1"
            ).fetchall():
                cache_by_model[str(model_id)] = {
                    "path": str(cache_path),
                    "exists": True,
                    "rows": int(rows),
                    "date_column": "as_of_date",
                    "as_of_min": str(a_min) if a_min is not None else None,
                    "as_of_max": str(a_max) if a_max is not None else None,
                    "distinct_as_of_dates": int(distinct),
                    "season_min": int(s_min) if s_min is not None else None,
                    "season_max": int(s_max) if s_max is not None else None,
                }
    for arm in ARMS:
        pin = pins[arm]
        entry: dict[str, Any]
        if "artifact" in pin:
            probed = _parquet_probe(data / str(pin["artifact"]), "as_of_date")
            entry = {**probed, "max_season": probed.get("season_max")}
        elif "partitions_sha256" in pin:
            partitions = [
                _parquet_probe(
                    data / "processed" / "openrapm" / "v3" / key / "ratings.parquet", "cutoff"
                )
                for key in sorted(pin["partitions_sha256"])
            ]
            present = [p for p in partitions if p.get("exists")]
            entry = {
                "exists": bool(present),
                "source_kind": "openrapm_partitions",
                "partitions": partitions,
                "rows": sum(int(p["rows"]) for p in present) if present else None,
                "season_min": min(
                    (p["season_min"] for p in present if p.get("season_min") is not None),
                    default=None,
                ),
                "season_max": max(
                    (p["season_max"] for p in present if p.get("season_max") is not None),
                    default=None,
                ),
                "as_of_min": min(
                    (str(p["as_of_min"]) for p in present if p.get("as_of_min") is not None),
                    default=None,
                ),
                "as_of_max": max(
                    (str(p["as_of_max"]) for p in present if p.get("as_of_max") is not None),
                    default=None,
                ),
                "max_season": max(
                    (p["season_max"] for p in present if p.get("season_max") is not None),
                    default=None,
                ),
                "distinct_as_of_dates": (
                    sum(int(p["distinct_as_of_dates"]) for p in present) if present else None
                ),
            }
        else:
            probed_cache = cache_by_model.get(arm)
            if probed_cache is None:
                entry = {
                    "path": str(cache_path),
                    "exists": False,
                    "rows": None,
                    "max_season": None,
                }
            else:
                entry = {**probed_cache, "max_season": probed_cache.get("season_max")}
        arms[arm] = entry
    ei_live = _ei_refresh_probe(data)
    if ei_live["origins"]:
        arms["ei_daily"] = {
            **arms["ei_daily"],
            "live_2026_refresh": ei_live,
            "max_season_including_live_2026": 2026,
        }
    else:
        arms["ei_daily"] = {**arms["ei_daily"], "live_2026_refresh": ei_live}
    return {"arms": arms, "rating_cache_path": str(cache_path)}


# --- rehearsal ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class GameDay:
    season: int
    day: date
    games: tuple[Game, ...]

    def __post_init__(self) -> None:
        ids = [game.game_id for game in self.games]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.day}: duplicated game keys")
        for game in self.games:
            if game.season != self.season or game.day != self.day:
                raise ValueError(f"{game.game_id}: game outside its rehearsal day")


def common_projected_minutes(
    index: BoxIndex, games: Sequence[Game]
) -> dict[tuple[str, str], dict[int, float]]:
    """Projected minutes per (game, team) from strictly earlier logs; arm-independent."""
    out: dict[tuple[str, str], dict[int, float]] = {}
    for game in games:
        if game.home is None or game.away is None:
            raise ValueError(f"Game {game.game_id} lacks a home/away assignment")
        for team in (game.home, game.away):
            out[game.game_id, team] = project_minutes(index, game.season, team, game.day).minutes
    return out


def _minutes_digest(minutes: Mapping[tuple[str, str], Mapping[int, float]]) -> str:
    rows = [
        [game_id, team, int(player), float(value)]
        for (game_id, team), team_minutes in sorted(minutes.items())
        for player, value in sorted(team_minutes.items())
    ]
    return records_digest(rows)


def _peak_rss_mib() -> float:
    """Process-cumulative peak RSS (parent+children rusage maximum), m12_rehearsal pattern.

    ``ru_maxrss`` is a monotonic process-wide peak, not a per-arm allocation: the
    value recorded at an attempt is the largest RSS the process (plus children) has
    reached up to that point, dominated by whoever loaded adapters/logs earlier.
    """
    peak = sum(
        resource.getrusage(kind).ru_maxrss
        for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    return peak / (1024**2 if sys.platform == "darwin" else 1024)


def _reason_code(message: str) -> str:
    lowered = message.lower()
    if "config" in lowered and "drift" in lowered:
        return "config_hash_drift"
    if "missing" in lowered and "snapshot" in lowered:
        return "missing_snapshot"
    if "future" in lowered:
        return "future_snapshot"
    if "no games" in lowered:
        return "no_games_on_day"
    if "home/away" in lowered:
        return "game_without_home_away"
    if "head" in lowered:
        return "missing_or_invalid_head"
    if "minutes" in lowered:
        return "projected_minutes_recomputation_mismatch"
    if "clock" in lowered:
        return "snapshot_clock_mismatch"
    return "rehearsal_failed"


def rehearse(
    adapters: Mapping[str, RatingAdapter],
    game_days: Sequence[GameDay],
    index: BoxIndex,
    *,
    pace: float,
    heads: Mapping[str, Mapping[str, float]],
    game_weights_all: Sequence[float],
    members_all: Sequence[str],
    expected_config_hashes: Mapping[str, str] | None = None,
    game_weights_base: Sequence[float] | None = None,
    members_base: Sequence[str] | None = None,
    arms: Sequence[str] | None = None,
    label: str = "rehearsal",
) -> dict[str, Any]:
    """Attempt every arm on every sampled day; failures are recorded, never raised.

    Each attempt uses ``checked_snapshot`` (point-in-time clock), ``game_raw`` with
    ``view="projected"`` keeping its cold-share return, and the frozen projected head.
    Projected minutes are recomputed deterministically from the one shared ``BoxIndex``
    per arm and compared across arms: ``game_raw`` computes its own minutes internally
    from that same index (there is no shared-minutes threading through ``game_raw``), so
    the comparison proves deterministic recomputation on shared inputs, not that arms
    consumed a shared minutes object. Attempt wall time excludes adapter loading
    (adapters are built before this call); recorded RSS is the process-cumulative
    rusage peak at the attempt, not a per-arm allocation. The ten-arm/base ensembles
    use the frozen game weights when every member succeeded.
    """
    attempted = list(arms) if arms is not None else list(adapters)
    expected = dict(expected_config_hashes or {})
    per_day: list[dict[str, Any]] = []
    per_arm_attempts: dict[str, list[dict[str, Any]]] = {arm: [] for arm in attempted}
    all_minutes_recomputation_identical = True
    ensembles_spec: list[tuple[str, Sequence[float], Sequence[str]]] = [
        ("all", game_weights_all, members_all)
    ]
    if game_weights_base is not None and members_base is not None:
        ensembles_spec.append(("base", game_weights_base, members_base))

    for game_day in game_days:
        games = list(game_day.games)
        day_record: dict[str, Any] = {
            "season": game_day.season,
            "day": game_day.day.isoformat(),
            "games": [game.game_id for game in games],
        }
        reference_minutes: dict[tuple[str, str], dict[int, float]] | None = None
        minutes_error: str | None = None
        if games:
            try:
                reference_minutes = common_projected_minutes(index, games)
            except Exception as exc:  # recorded per arm below, not raised
                minutes_error = f"{type(exc).__name__}: {exc}"
        day_minutes_recomputation_identical = True
        if reference_minutes is not None:
            day_record["projected_minutes_digest"] = _minutes_digest(reference_minutes)
            day_record["minutes_players"] = sum(
                len(team_minutes) for team_minutes in reference_minutes.values()
            )
        else:
            day_record["projected_minutes_digest"] = None
            day_record["minutes_players"] = 0
        raws: dict[str, FloatArray] = {}
        arm_records: dict[str, Any] = {}
        for arm in attempted:
            started = time.perf_counter()
            record: dict[str, Any] = {"arm": arm}
            try:
                if not games:
                    raise ValueError("no games on rehearsal day")
                if minutes_error is not None:
                    raise ValueError(f"projected minutes failed: {minutes_error}")
                adapter = adapters.get(arm)
                if adapter is None:
                    raise ValueError(f"{arm}: missing adapter")
                if arm in expected:
                    require_config_hash(arm, adapter.config_hash, expected[arm])
                head = heads.get(arm)
                if head is None:
                    raise ValueError(f"{arm}: missing frozen projected head")
                snapshot = checked_snapshot(adapter, game_day.season, game_day.day)
                if arm in expected:
                    require_config_hash(arm, snapshot.config_hash, expected[arm])
                minutes = common_projected_minutes(index, games)
                if reference_minutes is None or minutes != reference_minutes:
                    day_minutes_recomputation_identical = False
                    raise ValueError(f"{arm}: projected minutes recomputation differs across arms")
                rated_ids = {int(p) for p in snapshot.player_id.tolist()}
                total_minutes = 0.0
                rated_minutes = 0.0
                rated_players = 0
                player_slots = 0
                for team_minutes in minutes.values():
                    for player, value in team_minutes.items():
                        player_slots += 1
                        total_minutes += float(value)
                        if player in rated_ids:
                            rated_players += 1
                            rated_minutes += float(value)
                raw, cold_share = game_raw(games, index, adapter, pace, view="projected")
                margin, prob = calibrate(raw, head)
                raws[arm] = np.asarray(raw, dtype=np.float64)
                record.update(
                    {
                        "status": "success",
                        "reason_code": None,
                        "reason": None,
                        "config_hash": snapshot.config_hash,
                        "as_of_date": snapshot.as_of_date.isoformat(),
                        "freshness_lag_days": (game_day.day - snapshot.as_of_date).days,
                        "cold_share_mean": float(np.mean(cold_share)) if cold_share else 0.0,
                        "cold_share_max": float(np.max(cold_share)) if cold_share else 0.0,
                        "cold_share_by_team_game": [float(x) for x in cold_share],
                        "minutes_coverage_rated_share": (
                            rated_minutes / total_minutes if total_minutes > 0 else 0.0
                        ),
                        "minutes_players": player_slots,
                        "rated_players": rated_players,
                        "game_cold_applied": snapshot.game_cold,
                        "cold_prior_applied": [float(x) for x in snapshot.cold],
                        "raw_margin": [float(x) for x in raw.tolist()],
                        "calibrated_margin": [float(x) for x in margin.tolist()],
                        "home_win_prob": [float(x) for x in prob.tolist()],
                    }
                )
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                record.update(
                    {
                        "status": "failure",
                        "reason_code": _reason_code(message),
                        "reason": message,
                        "config_hash": (adapters[arm].config_hash if arm in adapters else None),
                        "as_of_date": None,
                        "freshness_lag_days": None,
                        "cold_share_mean": None,
                        "cold_share_max": None,
                        "cold_share_by_team_game": None,
                        "minutes_coverage_rated_share": None,
                        "minutes_players": None,
                        "rated_players": None,
                        "game_cold_applied": None,
                        "cold_prior_applied": None,
                        "raw_margin": None,
                        "calibrated_margin": None,
                        "home_win_prob": None,
                    }
                )
            record["attempt_wall_seconds"] = time.perf_counter() - started
            record["process_peak_rss_mib_at_attempt"] = _peak_rss_mib()
            arm_records[arm] = record
            per_arm_attempts[arm].append(record)
        if not day_minutes_recomputation_identical:
            all_minutes_recomputation_identical = False
        day_record["projected_minutes_recomputation_identical"] = (
            day_minutes_recomputation_identical
        )
        day_record["arms"] = arm_records
        ensemble_records: dict[str, Any] = {}
        for name, weights, members in ensembles_spec:
            missing = [member for member in members if member not in raws]
            if missing:
                ensemble_records[name] = {
                    "status": "skipped",
                    "reason_code": "missing_member_arms",
                    "missing_arms": missing,
                    "prediction": None,
                    "prediction_sha256": None,
                }
                continue
            try:
                prediction = ensemble_prediction(
                    None, {m: (raws[m],) for m in members}, list(weights), list(members)
                )
            except Exception as exc:
                ensemble_records[name] = {
                    "status": "failure",
                    "reason_code": "ensemble_failed",
                    "reason": f"{type(exc).__name__}: {exc}",
                    "missing_arms": [],
                    "prediction": None,
                    "prediction_sha256": None,
                }
                continue
            values = [float(x) for x in prediction.tolist()]
            ensemble_records[name] = {
                "status": "success",
                "reason_code": None,
                "missing_arms": [],
                "prediction": values,
                "prediction_sha256": records_digest(values),
            }
        day_record["ensembles"] = ensemble_records
        per_day.append(day_record)

    per_arm_summary: dict[str, Any] = {}
    for arm, attempts in per_arm_attempts.items():
        successes = [a for a in attempts if a["status"] == "success"]
        cold_values = [float(a["cold_share_mean"]) for a in successes]
        coverage_values = [float(a["minutes_coverage_rated_share"]) for a in successes]
        lag_values = [int(a["freshness_lag_days"]) for a in successes]
        per_arm_summary[arm] = {
            "attempts": len(attempts),
            "successes": len(successes),
            "failures": len(attempts) - len(successes),
            "failure_reasons": dict(
                Counter(str(a["reason_code"]) for a in attempts if a["status"] == "failure")
            ),
            "cold_share_mean": float(np.mean(cold_values)) if cold_values else None,
            "minutes_coverage_rated_share_mean": (
                float(np.mean(coverage_values)) if coverage_values else None
            ),
            "freshness_lag_days": {
                "min": min(lag_values) if lag_values else None,
                "max": max(lag_values) if lag_values else None,
                "mean": float(np.mean(lag_values)) if lag_values else None,
            },
            "attempt_wall_seconds_total": float(
                sum(float(a["attempt_wall_seconds"]) for a in attempts)
            ),
            "process_peak_rss_mib_max": max(
                (float(a["process_peak_rss_mib_at_attempt"]) for a in attempts),
                default=None,
            ),
        }
    return {
        "label": label,
        "version": QUALIFY_VERSION,
        "pace": pace,
        "arms_attempted": attempted,
        "projected_minutes_recomputation_identical_all_days": (all_minutes_recomputation_identical),
        "per_day": per_day,
        "per_arm_summary": per_arm_summary,
    }


# --- EI 2026 refresh adapter (the one live producer transform) -----------------------------------


def ei_refresh_config_id(manifests: Sequence[Mapping[str, Any]]) -> str:
    """Refresh adapter's own config ID: digest of manifest config+parents+version.

    Every origin must agree on that payload; the ID is derived from the refresh
    manifests themselves and is never the frozen M11 ``ei_daily`` pin.
    """
    payloads: list[dict[str, Any]] = []
    for manifest in manifests:
        missing = [key for key in ("config", "parents", "version") if key not in manifest]
        if missing:
            raise ValueError(f"EI refresh manifest missing {missing} for a config identity")
        payloads.append(
            {
                "config": manifest["config"],
                "parents": manifest["parents"],
                "version": manifest["version"],
            }
        )
    if not payloads:
        raise ValueError("No EI refresh manifests supplied for a config identity")
    if any(payload != payloads[0] for payload in payloads[1:]):
        raise ValueError("EI refresh origins disagree on config+parents+version")
    return records_digest(payloads[0])


def ei_refresh_adapter(
    origin_dirs: Sequence[Path],
    *,
    expected_config_id: str | None = EI_REFRESH_CONFIG_ID_PIN,
) -> tuple[DailyRatings, list[dict[str, Any]]]:
    """Build a DailyRatings adapter from #304 EI refresh ``ratings.csv`` origins.

    The adapter identity is ``ei_refresh_config_id`` (digest of the refresh
    manifests' config+parents+version), never the frozen M11 pin. By default the
    derived ID must equal the pinned real-refresh identity
    ``EI_REFRESH_CONFIG_ID_PIN`` and drift raises; synthetic tests inject a
    different expected ID (or ``None`` to skip the pin) explicitly. Each origin
    is verified fail-closed: ``ratings.csv`` SHA-256 must match the manifest's
    ``outputs`` pin, eligibility must show ``cutoff == as_of`` with
    ``window_last < as_of``, and duplicate origin dirs/as_of raise instead of
    silently overwriting. Provenance surfaces mode/working-tree/version/spm
    origin; readiness folds retrospective/not-clean flags into its reasons.
    """
    resolved_dirs = [Path(origin_dir).resolve() for origin_dir in origin_dirs]
    if len(set(resolved_dirs)) != len(resolved_dirs):
        raise ValueError(f"Duplicate EI refresh origin directories: {origin_dirs}")
    loaded: list[tuple[Path, dict[str, Any]]] = []
    for origin_dir in resolved_dirs:
        manifest_path = origin_dir / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"EI refresh origin lacks manifest.json: {origin_dir}")
        manifest: dict[str, Any] = dict(read_json(manifest_path))
        outputs = manifest.get("outputs")
        pinned = outputs.get("ratings.csv") if isinstance(outputs, Mapping) else None
        if not isinstance(pinned, str) or not pinned:
            raise ValueError(f"{manifest_path}: missing outputs.ratings.csv pin")
        ratings_path = origin_dir / "ratings.csv"
        actual = sha256_file(ratings_path)
        if actual != pinned:
            raise ValueError(
                f"{ratings_path}: ratings.csv sha256 {actual} != manifest pin {pinned}"
            )
        loaded.append((origin_dir, manifest))
    config_id = ei_refresh_config_id([manifest for _, manifest in loaded])
    if expected_config_id is not None and config_id != expected_config_id:
        raise ValueError(
            f"EI refresh config identity drift: derived {config_id} != pinned {expected_config_id}"
        )
    snapshots: dict[tuple[int, date], RatingSnapshot] = {}
    provenance: list[dict[str, Any]] = []
    for origin_dir, manifest in loaded:
        ratings_path = origin_dir / "ratings.csv"
        eligibility = manifest.get("eligibility")
        if not isinstance(eligibility, Mapping):
            raise ValueError(f"{origin_dir}: refresh manifest lacks eligibility")
        by_as_of: dict[str, list[dict[str, str]]] = {}
        with ratings_path.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                by_as_of.setdefault(row["as_of"], []).append(row)
        for as_of_text, rows in sorted(by_as_of.items()):
            as_of = date.fromisoformat(as_of_text)
            if str(eligibility.get("cutoff")) != as_of_text:
                raise ValueError(
                    f"{origin_dir}: eligibility cutoff {eligibility.get('cutoff')!r} "
                    f"!= ratings as_of {as_of_text}"
                )
            window_last_text = eligibility.get("window_last")
            if (
                not isinstance(window_last_text, str)
                or date.fromisoformat(window_last_text) >= as_of
            ):
                raise ValueError(
                    f"{origin_dir}: eligibility window_last {window_last_text!r} "
                    f"must precede as_of {as_of_text}"
                )
            cold_o = {float(row["cold_offense"]) for row in rows}
            cold_d = {float(row["cold_defense"]) for row in rows}
            if len(cold_o) != 1 or len(cold_d) != 1:
                raise ValueError(f"{ratings_path}: inconsistent cold priors for {as_of_text}")
            ordered = sorted(rows, key=lambda row: int(row["player_id"]))
            season = as_of.year if as_of.month >= 7 else as_of.year - 1
            if (season, as_of) in snapshots:
                raise ValueError(
                    f"Duplicate EI refresh as_of {as_of_text} across origin directories"
                )
            snapshots[season, as_of] = RatingSnapshot(
                "ei_daily",
                config_id,
                as_of,
                season,
                np.array([int(row["player_id"]) for row in ordered], dtype=np.int64),
                np.array([float(row["rating_offense"]) for row in ordered], dtype=np.float64),
                np.array([float(row["rating_defense"]) for row in ordered], dtype=np.float64),
                cold=(cold_o.pop(), cold_d.pop()),
            )
            resolution = manifest.get("source_resolution")
            provenance.append(
                {
                    "origin_dir": str(origin_dir),
                    "artifact_id": manifest.get("artifact_id"),
                    "origin": manifest.get("origin"),
                    "config": manifest.get("config"),
                    "parents": manifest.get("parents"),
                    "version": manifest.get("version"),
                    "config_id": config_id,
                    "mode": resolution.get("mode") if isinstance(resolution, Mapping) else None,
                    "working_tree_clean": manifest.get("working_tree_clean"),
                    "spm_origin": eligibility.get("spm_origin"),
                    "as_of": as_of_text,
                    "rows": len(rows),
                    "ratings_sha256": sha256_file(ratings_path),
                }
            )
    if not snapshots:
        raise ValueError("No EI refresh ratings found in the supplied origin directories")
    return DailyRatings("ei_daily", config_id, snapshots), provenance


# --- readiness and comparator manifest ----------------------------------------------------------


def _success_counts(rehearsals: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = {}
    for run in rehearsals:
        for day in run.get("per_day", []) or []:
            season = day.get("season")
            for arm, record in (day.get("arms", {}) or {}).items():
                bucket = counts.setdefault(
                    str(arm), {"attempts": 0, "successes": 0, "successes_2026": 0}
                )
                bucket["attempts"] += 1
                if record.get("status") == "success":
                    bucket["successes"] += 1
                    if season == 2026:
                        bucket["successes_2026"] += 1
    return counts


def _has_live_2026_coverage(live: Any) -> bool:
    """True only with a season-2026 origin carrying actual ratings rows."""
    if not isinstance(live, Mapping):
        return False
    for origin in live.get("origins") or []:
        if not isinstance(origin, Mapping):
            continue
        rows = origin.get("rows")
        if not isinstance(rows, int) or isinstance(rows, bool) or rows <= 0:
            continue
        raw_date = origin.get("origin") or origin.get("as_of_min")
        try:
            day = date.fromisoformat(str(raw_date)[:10])
        except (TypeError, ValueError):
            continue
        season = day.year if day.month >= 7 else day.year - 1
        if season == 2026:
            return True
    return False


def readiness_decisions(
    inventory: Sequence[ArmInventory],
    coverage: Mapping[str, Any],
    rehearsals: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Per-arm prospective/conditionally/retrospective decision with explicit reasons.

    ``ei_daily`` can never be ``prospective_ready`` on current evidence: its 2026
    refresh identity is a manifest-derived config ID whose equivalence to the frozen
    M11 pin is unconfirmed, so ``refresh_config_equivalence_unconfirmed`` is a
    blocking reason gating it to ``conditionally_ready`` (when live coverage and a
    successful 2026 rehearsal exist). Provenance reasons are default-deny: the
    retrospective/not-clean reasons are present unless coverage origins **and**
    rehearsal provenance affirmatively show a non-retrospective mode and a clean
    working tree; missing flags block like bad ones.
    """
    arms_coverage: Mapping[str, Any] = coverage.get("arms", {}) or {}
    successes = _success_counts(rehearsals)
    out: dict[str, dict[str, Any]] = {}
    for item in inventory:
        cov = arms_coverage.get(item.arm, {}) or {}
        max_season = cov.get("max_season")
        live = cov.get("live_2026_refresh") or {}
        live_origins = live.get("origins") or [] if isinstance(live, Mapping) else []
        has_live_coverage = _has_live_2026_coverage(live)
        arm_counts = successes.get(item.arm, {"attempts": 0, "successes": 0, "successes_2026": 0})
        reasons: list[str] = []
        conditions: list[str] = []
        if not item.live_producer_2026_27:
            reasons.append("no_live_2026_27_producer")
        if not has_live_coverage and (max_season is None or int(max_season) < 2026):
            reasons.append(f"export_coverage_ends_season_{max_season}")
        if item.live_producer_2026_27 and arm_counts["successes_2026"] == 0:
            reasons.append("no_successful_2026_rehearsal")
        if arm_counts["successes"] == 0:
            reasons.append("no_successful_historical_rehearsal")
        conditionally_candidate = False
        if item.arm == "ei_daily" and item.live_producer_2026_27:
            reasons.append(EI_REFRESH_EQUIVALENCE_REASON)
            # Default-deny provenance (N2): collect mode/working-tree observations
            # from coverage origins and rehearsal provenance; block unless every
            # observation affirmatively shows mode != retrospective and clean=True.
            observations: list[Mapping[str, Any]] = [
                origin for origin in live_origins if isinstance(origin, Mapping)
            ]
            for run in rehearsals:
                for entry in run.get("ei_refresh_provenance", []) or []:
                    if isinstance(entry, Mapping):
                        observations.append(entry)
            if not observations or any(
                origin.get("mode") is None or origin.get("mode") == "retrospective"
                for origin in observations
            ):
                reasons.append("refresh_source_resolution_retrospective")
            if not observations or any(
                origin.get("working_tree_clean") is not True for origin in observations
            ):
                reasons.append("refresh_working_tree_not_clean")
            conditionally_candidate = (
                has_live_coverage
                and arm_counts["successes_2026"] > 0
                and arm_counts["successes"] > 0
            )
            conditions.append(
                "Confirm equivalence of the 2026 EI refresh config identity (digest of "
                "refresh manifest config+parents+version) to the frozen M11 ei_daily "
                "pin before prospective enrollment; until then ei_daily is "
                "conditionally_ready only."
            )
            conditions.append(
                "2026-27 silver is preliminary (303 games through 2026-11-30 in the "
                "box crosswalk); conclusions are preliminary and the successful 2026 "
                "rehearsal evidence is a single game-day."
            )
        prospective_ready = not reasons
        retrospective_ready = arm_counts["successes"] > 0
        conditionally_ready = conditionally_candidate and not prospective_ready
        decision = (
            "prospective_ready"
            if prospective_ready
            else "conditionally_ready"
            if conditionally_ready
            else "retrospective_only"
            if retrospective_ready
            else "not_ready"
        )
        out[item.arm] = {
            "decision": decision,
            "prospective_ready": prospective_ready,
            "conditionally_ready": decision == "conditionally_ready",
            "retrospective_ready": retrospective_ready,
            "reasons": reasons,
            "conditions": conditions,
            "rehearsal_attempts": arm_counts["attempts"],
            "rehearsal_successes": arm_counts["successes"],
            "rehearsal_successes_2026": arm_counts["successes_2026"],
            "coverage_max_season": max_season,
            "live_2026_coverage": has_live_coverage,
        }
    return out


def baseline_readiness() -> dict[str, dict[str, Any]]:
    """team_daily/hca need no rating export: both are computed at forecast time."""
    return {
        "team_daily": {
            "decision": "prospective_ready",
            "prospective_ready": True,
            "basis": (
                "Ridge team ratings from strictly earlier games under the frozen #39 "
                "config; no player-rating export required."
            ),
        },
        "hca": {
            "decision": "prospective_ready",
            "prospective_ready": True,
            "basis": "Zero raw signal plus the frozen home term; no rating export required.",
        },
    }


_TIMING_KEY_PARTS = ("wall_seconds", "peak_rss")


def timing_free_projection(payload: Any) -> Any:
    """Recursive copy with wall-time/process-RSS fields removed (timing-free pin)."""
    if isinstance(payload, Mapping):
        return {
            str(key): timing_free_projection(value)
            for key, value in payload.items()
            if not any(part in str(key) for part in _TIMING_KEY_PARTS)
        }
    if isinstance(payload, (list, tuple)):
        return [timing_free_projection(item) for item in payload]
    return payload


def rehearsal_digest(rehearsals: Sequence[Mapping[str, Any]]) -> str:
    """Digest over the timing-free projection, so the pin is reproducible across runs."""
    return records_digest(timing_free_projection([dict(run) for run in rehearsals]))


def _require_sha256(label: str, value: str) -> None:
    if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
        raise ValueError(f"{label} sha256 is not a SHA-256 digest: {value!r}")


def _comparator_block(readiness: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The comparator block, derived deterministically from readiness (re-derived on read)."""
    all_prospective = all(row["prospective_ready"] for row in readiness.values())
    return {
        "full_reference_name": "m12-reference-v1-ten-arm",
        "full_reference_prospective_status": (
            "prospective_ready" if all_prospective else "not_prospective"
        ),
        "reduced_diagnostic": {
            "name": REDUCED_DIAGNOSTIC_NAME,
            "arms": ["ei_daily"],
            "status": "diagnostic_only",
            "can_support_beat_m11_ensemble_claim": False,
            "disclaimer": REDUCED_DIAGNOSTIC_DISCLAIMER,
        },
        "disclaimer": REDUCED_DIAGNOSTIC_DISCLAIMER,
    }


def build_comparator_manifest(
    *,
    inventory: Sequence[ArmInventory],
    coverage: Mapping[str, Any],
    rehearsals: Sequence[Mapping[str, Any]],
    heads_projected: Mapping[str, Mapping[str, float]],
    intercepts: Mapping[str, float],
    game_weights: Mapping[str, Sequence[float]],
    possession_weights: Mapping[str, Sequence[float]],
    members: Mapping[str, Sequence[str]],
    freeze: Mapping[str, Any],
    freeze_sha256: str,
    report_sha256: str,
    pace: float = EXPECTED_PACE,
) -> dict[str, Any]:
    """Assemble the exact prospective comparator manifest (unsealed).

    ``freeze_sha256``/``report_sha256`` are the committed files' SHA-256 digests as
    verified by ``verified_frozen_inputs``; they are recorded here and rechecked
    against the committed files by ``read_comparator_manifest``.
    """
    _require_sha256("freeze", freeze_sha256)
    _require_sha256("report", report_sha256)
    readiness = readiness_decisions(inventory, coverage, rehearsals)
    weights_payload = {
        "game_weights": {k: list(v) for k, v in game_weights.items()},
        "possession_weights": {k: list(v) for k, v in possession_weights.items()},
        "members": {k: list(v) for k, v in members.items()},
    }
    pins = pin_exports(freeze)
    manifest: dict[str, Any] = {
        "version": MANIFEST_VERSION,
        "issue": ISSUE,
        "evidence_class": EVIDENCE_CLASS,
        "arms": list(ARMS),
        "baselines": list(BASELINES),
        "inventory": [item.record() for item in inventory],
        "pins": pins,
        "pins_sha256": records_digest(pins),
        "freeze_records_sha256": records_digest(dict(freeze)),
        "freeze_sha256": freeze_sha256,
        "report_sha256": report_sha256,
        "weights": {**weights_payload, "sha256": records_digest(weights_payload)},
        "intercepts": {str(k): float(v) for k, v in intercepts.items()},
        "heads_projected": {
            str(k): {str(kk): float(vv) for kk, vv in v.items()} for k, v in heads_projected.items()
        },
        "pace": pace,
        "coverage": coverage,
        "rehearsal_digest": rehearsal_digest(rehearsals),
        "rehearsals": [dict(run) for run in rehearsals],
        "readiness": readiness,
        "baseline_readiness": baseline_readiness(),
        "comparator": _comparator_block(readiness),
    }
    return manifest


def seal_comparator_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy carrying ``manifest_sha256`` over its canonical encoding."""
    sealed = {str(k): v for k, v in manifest.items() if k != "manifest_sha256"}
    sealed["manifest_sha256"] = records_digest(sealed)
    return sealed


def _is_repo_root(path: Path) -> bool:
    return (path / "docs" / "research" / m11_final.FREEZE.name).is_file()


def _repo_roots() -> tuple[Path, ...]:
    """Directories that are this repository's root in either layout.

    A directory counts as a repo root only if it carries the committed
    ``docs/research`` freeze: the module-relative root in a source checkout, and
    the cwd in a pip-installed run launched from a repository checkout (CI).
    """
    roots: list[Path] = []
    for candidate in (Path(__file__).resolve().parents[3], Path.cwd().resolve()):
        if _is_repo_root(candidate) and candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def _output_repo_roots(resolved: Path) -> tuple[Path, ...]:
    """Repo roots relevant to one output path, including its own ancestors.

    Walking the output's parents catches installed-layout writes inside a
    checkout launched from an unrelated cwd: any ancestor carrying the
    committed freeze marker makes the destination inside that repository.
    """
    roots: list[Path] = list(_repo_roots())
    for parent in (resolved, *resolved.parents):
        if _is_repo_root(parent) and parent not in roots:
            roots.append(parent)
    return tuple(roots)


def write_comparator_manifest(manifest: Mapping[str, Any], output: Path) -> Path:
    """Write the sealed manifest JSON with exclusive-create outside the repository.

    Enforcement lives here (not only in ``main``): the resolved output must lie
    outside every detected repository root (source-checkout and installed/CI
    layouts alike), an existing path is refused, and the file is created with
    mode ``"x"`` so a racing writer cannot clobber a sealed manifest.
    """
    resolved = output.resolve()
    if any(resolved.is_relative_to(root) for root in _output_repo_roots(resolved)):
        raise ValueError(f"Comparator manifest output must be outside the repository: {resolved}")
    if resolved.exists():
        raise ValueError(f"Refusing to overwrite existing comparator manifest: {resolved}")
    sealed = seal_comparator_manifest(manifest)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(sealed, indent=2, sort_keys=True) + "\n"
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        raise ValueError(
            f"Refusing to overwrite existing comparator manifest: {resolved}"
        ) from None
    return resolved


def read_comparator_manifest(path: Path) -> dict[str, Any]:
    """Load a comparator manifest and verify it against the committed frozen inputs.

    Checks, in order: canonical-digest self-consistency; weights self-digest and
    equality with the committed report (weights, members, heads, intercepts);
    pace against the frozen pin; export pins against the committed freeze;
    freeze/report file digests against the verified committed pair;
    ``freeze_records_sha256`` against the committed freeze; inventory records
    exactly equal to a rebuild from committed freeze+report (so
    ``live_producer_2026_27`` and every other inventory field come from code-owned
    ``PRODUCERS``/freeze data, never from the manifest's own records); readiness
    and the comparator block re-derived from that rebuilt inventory; and the
    constant fields (version, issue, arms, baselines, evidence class). Coverage
    and rehearsal records are evidence inputs: they are digest-pinned (timing-free)
    and readiness is re-derived from them, but they are not independently
    re-observed here — this verifies internal consistency plus binding to the
    committed frozen inputs for every frozen-parameter field.
    """
    manifest: dict[str, Any] = dict(read_json(path))
    stored = manifest.pop("manifest_sha256", None)
    if stored is None or records_digest(manifest) != stored:
        raise ValueError("Comparator manifest differs from its canonical digest")
    manifest["manifest_sha256"] = stored
    weights = manifest.get("weights")
    if not isinstance(weights, Mapping) or not {
        "game_weights",
        "possession_weights",
        "members",
        "sha256",
    } <= set(weights):
        raise ValueError("Comparator manifest is missing its pinned ensemble weights")
    expected_weights = records_digest(
        {
            "game_weights": weights["game_weights"],
            "possession_weights": weights["possession_weights"],
            "members": weights["members"],
        }
    )
    if expected_weights != weights["sha256"]:
        raise ValueError("Comparator weights differ from their pinned digest")
    pins = manifest.get("pins")
    if not isinstance(pins, list) or records_digest(pins) != manifest.get("pins_sha256"):
        raise ValueError("Comparator export pins differ from their pinned digest")
    rehearsals = manifest.get("rehearsals")
    if not isinstance(rehearsals, list) or rehearsal_digest(rehearsals) != manifest.get(
        "rehearsal_digest"
    ):
        raise ValueError("Comparator rehearsal evidence differs from its pinned digest")
    # Bind every frozen-parameter field to the committed inputs: freeze+report
    # digests must match the verified committed pair, embedded pins must equal
    # the committed freeze's pins, and heads/intercepts/weights/members/pace must
    # equal the values derived from the committed report/freeze. A substituted
    # report fails verified_frozen_inputs; a hand-edited embedded value fails here.
    committed_freeze, committed_report, committed_freeze_sha, committed_report_sha = (
        verified_frozen_inputs()
    )
    if (
        manifest.get("freeze_sha256") != committed_freeze_sha
        or manifest.get("report_sha256") != committed_report_sha
    ):
        raise ValueError("Comparator freeze/report digests differ from the committed frozen inputs")
    if pin_exports(committed_freeze) != pins:
        raise ValueError("Comparator export pins differ from the committed freeze pins")
    committed_heads, committed_intercepts = frozen_heads_intercepts(committed_report)
    if manifest.get("heads_projected") != committed_heads:
        raise ValueError("Comparator heads differ from the committed report")
    if manifest.get("intercepts") != committed_intercepts:
        raise ValueError("Comparator intercepts differ from the committed report")
    committed_game_weights, committed_poss_weights, committed_members = frozen_weights(
        committed_report
    )
    if (
        weights["game_weights"] != committed_game_weights
        or weights["possession_weights"] != committed_poss_weights
        or weights["members"] != committed_members
    ):
        raise ValueError("Comparator weights/members differ from the committed report")
    if manifest.get("pace") != EXPECTED_PACE:
        raise ValueError("Comparator pace differs from the frozen pace pin")
    if manifest.get("freeze_records_sha256") != records_digest(committed_freeze):
        raise ValueError("Comparator freeze records digest differs from the committed freeze")
    # R2: rebuild the inventory from committed freeze+report (live_producer_2026_27
    # and all classification fields come from code-owned PRODUCERS/freeze data) and
    # require the embedded records to match exactly; derive readiness from the
    # REBUILT inventory. Editing an embedded live_producer flag and resealing fails.
    rebuilt_inventory = build_arm_inventory(committed_freeze, committed_report)
    if [item.record() for item in rebuilt_inventory] != manifest.get("inventory"):
        raise ValueError("Comparator inventory differs from the rebuild from committed inputs")
    coverage = manifest.get("coverage")
    if not isinstance(coverage, Mapping):
        raise ValueError("Comparator manifest is missing its coverage probe")
    rederived_readiness = readiness_decisions(rebuilt_inventory, coverage, rehearsals)
    if rederived_readiness != manifest.get("readiness"):
        raise ValueError("Comparator readiness differs from the re-derived readiness")
    if baseline_readiness() != manifest.get("baseline_readiness"):
        raise ValueError("Comparator baseline readiness differs from the re-derived value")
    # Constant fields and the comparator block are re-derived, never trusted as-is.
    constants_match = (
        manifest.get("version") == MANIFEST_VERSION
        and manifest.get("issue") == ISSUE
        and manifest.get("arms") == list(ARMS)
        and manifest.get("baselines") == list(BASELINES)
        and manifest.get("evidence_class") == EVIDENCE_CLASS
    )
    if not constants_match:
        raise ValueError("Comparator constant fields differ from the registered constants")
    if manifest.get("comparator") != _comparator_block(rederived_readiness):
        raise ValueError("Comparator block differs from the re-derived comparator block")
    return manifest


# --- real-data builder and CLI --------------------------------------------------------------------


def sample_game_days(
    games: Sequence[Game],
    seasons: Sequence[int] = (2023, 2024, 2025),
    per_season: int = 5,
) -> tuple[GameDay, ...]:
    """Evenly spaced mid-season regular game-days per season (deterministic)."""
    out: list[GameDay] = []
    for season in seasons:
        by_day: dict[date, list[Game]] = {}
        for game in games:
            if (
                game.season == season
                and not game.playoff
                and game.home is not None
                and game.away is not None
            ):
                by_day.setdefault(game.day, []).append(game)
        days = sorted(by_day)
        if not days:
            continue
        picks: list[date] = []
        for index in range(per_season):
            # Mid-season quantiles avoid opener snapshots with almost no history.
            fraction = 0.25 + 0.6 * (index / max(per_season - 1, 1))
            picks.append(days[min(int(fraction * len(days)), len(days) - 1)])
        for day in dict.fromkeys(picks):
            out.append(GameDay(season, day, tuple(sorted(by_day[day], key=lambda g: g.game_id))))
    return tuple(out)


def _real_rehearsals(
    data: Path,
    freeze: Mapping[str, Any],
    heads: Mapping[str, Mapping[str, float]],
    game_weights: Mapping[str, Sequence[float]],
    members: Mapping[str, Sequence[str]],
    *,
    per_season_days: int = 5,
) -> list[dict[str, Any]]:
    """Run the archived-export rehearsal plus the EI-only 2026 rehearsal on real data."""
    from bil.evaluation.m12_reference import _adapters
    from bil.models.darko import validation as darko
    from bil.models.expected_impact_outer import ADDENDUM, parse_config
    from bil.models.refresh_cadence import _published_games

    published, _margins = _published_games(data / "processed")
    pace = float(published["pace"])
    if abs(pace - EXPECTED_PACE) > 1e-9:
        raise ValueError(f"Frozen pace differs: {pace} vs {EXPECTED_PACE}")
    config_by_arm = {str(pin["arm"]): str(pin["config_hash"]) for pin in pin_exports(freeze)}
    logs, all_games = darko._load_all_logs_and_games(
        data / "raw", parse_config(ADDENDUM.read_text())
    )
    hist_index = BoxIndex.build({season: logs[season] for season in (2022, 2023, 2024, 2025)})
    game_days = sample_game_days(all_games, per_season=per_season_days)
    adapters = _adapters(data, dict(freeze), (2023, 2024, 2025))
    try:
        historical = rehearse(
            adapters,
            game_days,
            hist_index,
            pace=pace,
            heads=heads,
            game_weights_all=game_weights["all"],
            members_all=members["all"],
            expected_config_hashes=config_by_arm,
            game_weights_base=game_weights.get("base"),
            members_base=members.get("base"),
            label="archived_exports_2023_2025",
        )
    finally:
        del adapters
    runs: list[dict[str, Any]] = [{**historical, "games_loaded": len(all_games)}]

    # EI-only 2026 rehearsal: snapshot origins 2026-11-15 (games exist) and
    # 2026-12-01 (no games in the preliminary box crosswalk yet; recorded as such).
    import duckdb

    from bil.features.box_build import load_appearances
    from bil.models.team_outcomes import team_games

    crosswalk_dir = data / EI_2026_BOX_REL
    refresh_root = data / EI_2026_REFRESH_REL / "rehearsal_origins"
    origin_dirs = sorted(path.parent for path in refresh_root.glob("*/*/ratings.csv"))
    if not origin_dirs:
        raise FileNotFoundError(f"No EI 2026 refresh origins under {refresh_root}")
    # The refresh adapter carries its OWN manifest-derived config ID (never the
    # frozen M11 pin), pinned against EI_REFRESH_CONFIG_ID_PIN inside the adapter.
    # The EI run's expected hash is that same module-level pin (not the adapter's
    # own value, which would be a tautology), and readiness gates ei_daily to
    # conditionally_ready until equivalence to the M11 pin is explicitly established.
    ei_adapter, ei_provenance = ei_refresh_adapter(origin_dirs)
    with duckdb.connect() as connection:
        logs_2026, _ = load_appearances(connection, crosswalk_dir, season_start_year=2026)
    games_2026, _counts = team_games(crosswalk_dir, 2026)
    index_2026 = BoxIndex.build({2025: logs[2025], 2026: logs_2026})
    days_2026: list[GameDay] = []
    for origin in (date(2026, 11, 15), date(2026, 12, 1)):
        day_games = tuple(
            sorted(
                (g for g in games_2026 if g.day == origin),
                key=lambda g: g.game_id,
            )
        )
        days_2026.append(GameDay(2026, origin, day_games))
    ei_run = rehearse(
        {"ei_daily": ei_adapter},
        tuple(days_2026),
        index_2026,
        pace=pace,
        heads=heads,
        game_weights_all=game_weights["all"],
        members_all=members["all"],
        expected_config_hashes={"ei_daily": EI_REFRESH_CONFIG_ID_PIN},
        game_weights_base=game_weights.get("base"),
        members_base=members.get("base"),
        arms=("ei_daily",),
        label="ei_2026_refresh_rehearsal",
    )
    runs.append(
        {
            **ei_run,
            "ei_refresh_provenance": ei_provenance,
            "games_2026_loaded": len(games_2026),
            "note": (
                "EI-only reduced diagnostic run; 2026-12-01 has no games in the "
                "preliminary box crosswalk (303 games through 2026-11-30)."
            ),
        }
    )
    return runs


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="comparator manifest JSON (must not exist; outside the repository)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=None,
        help="published M11 report JSON (default: committed docs/research/m11-final-benchmark.json)",
    )
    parser.add_argument("--per-season-days", type=int, default=5)
    parser.add_argument(
        "--probe-only",
        action="store_true",
        help="skip the real rehearsal (readiness then records no rehearsal successes)",
    )
    args = parser.parse_args(argv)
    data = args.data.resolve()
    output = args.output.resolve()
    if any(output.is_relative_to(root) for root in _output_repo_roots(output)):
        raise ValueError(f"Output must be outside the repository: {output}")
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing comparator manifest: {output}")
    freeze, report, freeze_sha256, report_sha256 = verified_frozen_inputs(report_path=args.report)
    inventory = build_arm_inventory(freeze, report)
    heads, intercepts = frozen_heads_intercepts(report)
    game_weights, poss_weights, members = frozen_weights(report)
    coverage = probe_coverage(data, freeze)
    if args.probe_only:
        rehearsals: list[dict[str, Any]] = [
            {"label": "skipped_probe_only", "status": "skipped", "per_day": []}
        ]
    else:
        try:
            rehearsals = _real_rehearsals(
                data,
                freeze,
                heads,
                game_weights,
                members,
                per_season_days=args.per_season_days,
            )
        except Exception as exc:
            rehearsals = [
                {
                    "label": "real_rehearsal_build",
                    "status": "build_failed",
                    "reason": f"{type(exc).__name__}: {exc}",
                    "per_day": [],
                }
            ]
    manifest = build_comparator_manifest(
        inventory=inventory,
        coverage=coverage,
        rehearsals=rehearsals,
        heads_projected=heads,
        intercepts=intercepts,
        game_weights=game_weights,
        possession_weights=poss_weights,
        members=members,
        freeze=freeze,
        freeze_sha256=freeze_sha256,
        report_sha256=report_sha256,
    )
    write_comparator_manifest(manifest, output)
    verified = read_comparator_manifest(output)
    ready = [arm for arm, row in verified["readiness"].items() if row["prospective_ready"]]
    conditional = [arm for arm, row in verified["readiness"].items() if row["conditionally_ready"]]
    print(
        json.dumps(
            {
                "output": str(output),
                "manifest_sha256": verified["manifest_sha256"],
                "rehearsal_digest": verified["rehearsal_digest"],
                "prospective_ready": ready,
                "conditionally_ready": conditional,
                "reduced_diagnostic": REDUCED_DIAGNOSTIC_NAME,
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
