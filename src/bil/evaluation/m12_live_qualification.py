"""Live-production qualification of the complete ten-arm reference and its minutes variant (#638).

This is a *qualification harness*, not a producer. It extends the #541 inventory
(``bil.evaluation.m12_qualify``, imported — never copied with divergent fields) with
per-arm source rights, as-of availability, live config identity, prerequisites,
measured-or-unknown latency/memory, parity gaps and a named owner/blocker for every
missing live producer. It first tests EI configuration equivalence at field level
against the frozen M11 pin semantics, then attempts bounded offline proof on archived
days through the existing loaders (``checked_snapshot``), exercises the minutes variant
with an explicit supplied minutes vector and a 5-minute perturbation, re-derives keys,
budgets and input IDs in a grader coded independently of the writer helpers, and times
a cold archived refresh plus the #540 simultaneous-tip machinery including failure
cases.

Stop rule (issue #638, roadmap §delivery-and-data): any unverified arm, identity,
time, rights or cost blocks the full-reference claim. Synthetic/archived rehearsal
results are labelled as such and never establish live readiness. No capture, no
enrollment, no collector or frozen-reference changes happen here; archived #349 files
and #304 refresh origins are read only, and CLI output is a single refuse-overwrite
JSON evidence file outside the repository.

Frozen ``game_raw`` (``bil.evaluation.m11``) has no supplied-minutes parameter: it
computes projected minutes internally from a ``BoxIndex``. The minutes-variant path
below therefore replicates its exact arithmetic (``checked_snapshot`` +
minutes-weighted ``team_net`` sum, home-minus-away times pace/100) with an explicit
supplied vector, and asserts bit-level agreement with ``game_raw`` when the supplied
vector *is* the projected vector. The perturbation then proves the arms consume the
supplied vector deterministically, with consumed heads/weights/members/preprocessing
digests verified across both head-applied controls (unchecked cases labelled, never
assumed).
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m11 import calibrate, game_raw
from bil.evaluation.m11_ratings import RatingAdapter, RatingSnapshot, checked_snapshot
from bil.evaluation.m12_qualify import (
    EI_REFRESH_CONFIG_ID_PIN,
    ArmInventory,
    common_projected_minutes,
    ei_refresh_adapter,
    ei_refresh_config_id,
)
from bil.evaluation.m12_reference import (
    EXPECTED_PACE,
    ensemble_prediction,
    pin_exports,
    records_digest,
)
from bil.models.team_outcomes import BoxIndex, Game, team_net

FloatArray = NDArray[np.float64]

VERSION = "m12-live-qualification-v1"
ISSUE = 638
EVIDENCE_LABEL = "archived_or_synthetic_rehearsal_not_live_readiness"
# Contract budgets (docs/research/m12-contract.md, roadmap clock contract): 120 s cold
# daily refresh, 240 s origin-to-seal including controls leaving 60 s of deadline
# slack (hard seal deadline 300 s), 4 GiB aggregate peak RSS.
BUDGET_COLD_REFRESH_SECONDS = 120.0
BUDGET_SEAL_SECONDS = 240.0
BUDGET_SEAL_SLACK_SECONDS = 60.0
BUDGET_RSS_GIB = 4.0
TEAM_MINUTES_BUDGET = 240.0
FAILURE_CASES = ("revision", "restart", "lost_receipt", "earlier_tip", "duplicate", "missing")
_CASE_DISPOSITIONS: dict[str, str] = {
    "revision": "invalid_correction",
    "lost_receipt": "missing",
    "earlier_tip": "not_before_tip",
    "duplicate": "duplicate",
    "missing": "missing",
}
# The single successful 2026 EI game-day recorded by #541 (m12-prospective-qualification.md).
EI_541_REHEARSAL_DAY = {
    "origin": "2026-11-15",
    "games": 9,
    "status": "success",
    "cold_share_mean": 0.0,
    "minutes_coverage_rated_share": 1.0,
    "freshness_lag_days": 0,
}

_NEXT_STEP: dict[str, str] = {
    "epm_v2": "Wire 2026 SeasonUniverse inputs from reconciled modern rows plus a "
    "canonical-parquet writer under the frozen EPM v2 config in bil.models.epm.v2_validate.",
    "ei_daily": "Decide/record an explicit identity mapping (or a new freeze) binding the "
    "#304 refresh digest to the frozen M11 ei_daily arm, plus strict-rolling clean-tree "
    "origins; the adapter in bil.evaluation.m12_qualify already exists.",
    "darko_dpm": "Build 2026 pinned rows/box-skill inputs and an M9.6-style cache builder "
    "for the modern feed in bil.models.darko.validation.",
    "lebron": "Pin 2026 luck/box-prior inputs and build a rating-cache writer in "
    "bil.models.lebron.validation.",
    "openrapm": "Create the 2026 season partition (upstream prior parent plus daily cutoff "
    "refits) in bil.models.openrapm.reference.",
    "pipm_classic": "Produce 2026 canonical stint/box inputs and a frozen-config rating run "
    "in bil.models.pipm.rating (freeze is historical for the M11 harness, ADR-0058).",
    "bpm_bpm2": "Wire 2026 canonical inputs into the bpm rating pipeline in bil.models.bpm.rating.",
    "xpm": "Build 2026 dated parents (box priors, RAPM prior, stack features) in "
    "bil.models.xpm.rolling; freeze is historical at HEAD (ADR-0063/0071).",
    "current_pulse": "Build 2026 box/shot rolling inputs in bil.models.pulse.rolling and "
    "decide explicitly between the pulse-freeze-v1 export binding and the live v2 rebind "
    "(ADR-0074).",
    "arc": "Build 2026 EBV/action-EV prior inputs and a canonical writer in "
    "bil.models.arc_loki.validation; the arc-loki freeze replays only at its pinned commit.",
}


def rights_posture(arm: str, source_kind: str) -> dict[str, Any]:
    """ADR-0051 posture for an arm's source. Local private research only, no redistribution.

    Historical frozen arms sit on the gold/silver local archive; live admission would
    require the primary ADR-0051 sources (NBA CDN liveData / SportsDataverse V3 +
    GameRotation) passing all 26 per-game accounting checks. The one wired 2026 feed
    (EI #304) is ``silver_preliminary`` (Bentes possessions corroborated by ESPN box,
    ESPN restricted to private-research corroboration): permitted for private local
    production, but it is *not* admitted gold/silver and cannot by itself support the
    prospective claim. Arms with no wired feed get ``permitted_live_private=None``
    (unassessed until producer inputs are pinned) rather than an invented rights block.
    """
    if arm == "ei_daily":
        return {
            "adr0051_posture": (
                "silver_preliminary_2026_bentes_plus_espn_private_corroborator_"
                "no_redistribution_primary_26check_incomplete"
            ),
            "permitted_live_private": True,
            "tier_if_live": "silver_preliminary",
            "admitted_as_gold_or_silver": False,
            "loose_note": (
                "Permit covers private local production only; primary liveData/V3 sources "
                "must pass all 26 checks before any admitted-tier claim."
            ),
        }
    return {
        "adr0051_posture": (
            "adr0051_local_private_archive_no_redistribution_live_admission_"
            "requires_primary_sources_passing_26_checks"
        ),
        "permitted_live_private": None,
        "tier_if_live": "gold_or_silver_primary_required",
        "admitted_as_gold_or_silver": False,
        "source_kind": source_kind,
        "loose_note": (
            "No live 2026-27 feed is wired for this arm, so live rights are unassessed "
            "until its producer inputs are pinned; nothing here authorizes capture."
        ),
    }


def parity_gaps(record: Mapping[str, Any], coverage_arm: Mapping[str, Any] | None) -> list[str]:
    """Parity gaps of a live producer vs the frozen reference, from the #541 record fields."""
    live = bool(record.get("live_producer_2026_27"))
    if live:
        gaps = [
            f"export_format:{record.get('source_kind')} "
            "(live #304 ratings.csv writer exists; format/identity differ from frozen cache)"
        ]
    else:
        gaps = [
            f"export_format:{record.get('source_kind')} (frozen artifact vs live writer absent)"
        ]
    identity = str(record.get("identity_source", ""))
    if "VARCHAR" in identity:
        gaps.append("identity_crosswalk: VARCHAR nba_player_id -> int player_id transform missing")
    max_season = (coverage_arm or {}).get("max_season")
    if str(record.get("arm")) == "ei_daily":
        gaps.append(
            "season_coverage: archived cache ends season "
            f"{max_season} but live 2026 origins exist (silver_preliminary, retrospective)"
        )
        gaps.append(
            "identity_mapping: live refresh digest has no mapping to the frozen pin "
            "(see EI equivalence)"
        )
    else:
        gaps.append(
            f"season_coverage: archived export ends season {max_season} (no season-2026 rows)"
        )
    if not live:
        gaps.append("live_writer: no season-2026 producer/writer bound to the frozen config hash")
    return gaps


def build_live_inventory(
    inventory: Sequence[ArmInventory],
    coverage: Mapping[str, Any] | None = None,
    measurements: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    ei_live_config_id: str | None = None,
) -> list[dict[str, Any]]:
    """Extend the #541 ten-arm inventory (imported records, embedded verbatim) per arm.

    Each row is the #541 ``record()`` dict plus qualification fields: source rights,
    as-of availability from the coverage probe, frozen-vs-live config identity,
    missing prerequisites, measured-or-explicitly-unknown latency/memory, parity gaps,
    and the producer blocker with its owner module. Exactly the ten ``ARMS`` in #541
    order are required; anything else fails closed.
    """
    from bil.evaluation.m12_reference import ARMS

    if [item.arm for item in inventory] != list(ARMS):
        raise ValueError("Live inventory requires exactly the ten #541 arms in registered order")
    arms_coverage: Mapping[str, Any] = (coverage or {}).get("arms", {}) or {}
    measured = measurements or {}
    live_digest = ei_live_config_id if ei_live_config_id is not None else EI_REFRESH_CONFIG_ID_PIN
    rows: list[dict[str, Any]] = []
    for item in inventory:
        base = item.record()
        cov = arms_coverage.get(item.arm, {}) or {}
        max_season = cov.get("max_season")
        live_coverage = (
            bool((cov.get("live_2026_refresh") or {}).get("origins"))
            if (isinstance(cov.get("live_2026_refresh"), Mapping))
            else False
        )
        if item.arm == "ei_daily":
            identity: dict[str, Any] = {
                "frozen_config_hash": item.config_hash,
                "live_config_digest": live_digest,
                "digest_equal_to_frozen_pin": live_digest == item.config_hash,
                "identity_status": (
                    "digest_equal_to_frozen_pin"
                    if live_digest == item.config_hash
                    else "live_refresh_digest_differs_from_frozen_pin"
                ),
            }
        else:
            identity = {
                "frozen_config_hash": item.config_hash,
                "live_config_digest": None,
                "digest_equal_to_frozen_pin": None,
                "identity_status": "no_live_identity",
            }
        arm_measurement = measured.get(item.arm)
        latency: dict[str, Any] = (
            dict(arm_measurement)
            if arm_measurement is not None
            else {
                "status": "unknown",
                "measured_wall_seconds": None,
                "measured_peak_rss_mib": None,
                "note": "no runnable producer path measured; recorded unknown, not fabricated",
            }
        )
        rows.append(
            {
                **base,
                "source_rights": rights_posture(item.arm, item.source_kind),
                "as_of_availability": {
                    "snapshot_clock": item.refresh_clock,
                    "coverage_end_season": max_season,
                    "as_of_min": cov.get("as_of_min"),
                    "as_of_max": cov.get("as_of_max"),
                    "live_2026_coverage": live_coverage,
                    "note": (
                        "Season is the season-start year; a spring-2026 as-of is season 2025."
                    ),
                },
                "config_identity": identity,
                "prerequisites_missing": [item.live_transform_needed],
                "expected_latency_memory": latency,
                "parity_gaps": parity_gaps(base, cov if isinstance(cov, Mapping) else {}),
                "producer_blocker": {
                    "owner_module": item.producer_module,
                    "missing_piece": item.live_transform_needed,
                    "next_step": _NEXT_STEP.get(item.arm, ""),
                    "live_producer_2026_27": item.live_producer_2026_27,
                },
            }
        )
    return rows


# --- EI configuration equivalence (first test) --------------------------------------------------


def m96_archive_origin_and_version(
    path: Path, expected_sha256: str | None = None
) -> tuple[str, str]:
    """SPM origin + version read from the M9.6 archive file itself (no hard-coded literals).

    The archive file's SHA-256 is the frozen M11 pin shared by ``ei_daily``/``darko_dpm``;
    when ``expected_sha256`` is given the file must match it, so the returned
    ``protocol.final_target_origin`` is bound to that pin. Returns
    ``(final_target_origin, version)`` from the archive payload.
    """
    from bil.data.pilot_sources import sha256_file
    from bil.models.spm_build import read_json

    if expected_sha256 is not None:
        actual = sha256_file(path)
        if actual != expected_sha256:
            raise ValueError(f"M9.6 archive sha256 {actual} != frozen pin {expected_sha256}")
    archive: Any = read_json(path)
    if not isinstance(archive, Mapping):
        raise ValueError("M9.6 archive is not a mapping")
    protocol: Any = archive.get("protocol")
    if not isinstance(protocol, Mapping):
        raise ValueError("M9.6 archive lacks protocol mapping")
    origin = protocol.get("final_target_origin")
    version = archive.get("version")
    if not isinstance(origin, str) or not origin.startswith("contiguous@"):
        raise ValueError(f"M9.6 archive final_target_origin invalid: {origin!r}")
    if not isinstance(version, str) or not version:
        raise ValueError(f"M9.6 archive version invalid: {version!r}")
    return origin, version


def frozen_ei_payload(
    addendum_config: Mapping[str, Any],
    *,
    addendum_sha256: str,
    spm_manifest_sha256: str,
    spm_origin: str,
    version_label: str,
) -> dict[str, Any]:
    """Frozen EI method payload from the #36 addendum config (producer defaults).

    The frozen M11 ``ei_daily`` pin (``b3cf2c9c…``) is the SHA-256 of the M9.6 archive
    file ``darko/m9_dpm_validation_v2.json`` — shared with ``darko_dpm`` — not a digest
    of this payload. The payload itself is what the M9.6 replay and the #304 refresh
    both read from the addendum (window/penalties/SPM fit), so field-level equivalence
    is testable even though the pin is an archive-file hash.
    """
    ei = (
        addendum_config.get("models", {}).get("ei", {})
        if isinstance(addendum_config.get("models"), Mapping)
        else {}
    )
    return {
        "window": ei.get("window"),
        "offense_ridge": ei.get("offense_ridge"),
        "defense_ridge": ei.get("defense_ridge"),
        "spm_fit_sha256": addendum_config.get("spm_fit_sha256"),
        "spm_origin": spm_origin,
        "spm_manifest_sha256": spm_manifest_sha256,
        "addendum_sha256": addendum_sha256,
        "version": version_label,
    }


@dataclass(frozen=True)
class EIFieldDiff:
    field: str
    frozen_value: Any
    refresh_value: Any
    status: str  # match | mismatch | incommensurable
    note: str

    def record(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "frozen_value": self.frozen_value,
            "refresh_value": self.refresh_value,
            "status": self.status,
            "note": self.note,
        }


def _refresh_flat(manifest: Mapping[str, Any]) -> dict[str, Any]:
    config_raw: Any = manifest.get("config")
    config: Mapping[str, Any] = config_raw if isinstance(config_raw, Mapping) else {}
    parents_raw: Any = manifest.get("parents")
    parents: Mapping[str, Any] = parents_raw if isinstance(parents_raw, Mapping) else {}
    eligibility_raw: Any = manifest.get("eligibility")
    eligibility: Mapping[str, Any] = eligibility_raw if isinstance(eligibility_raw, Mapping) else {}
    inputs_raw: Any = manifest.get("inputs")
    inputs: Mapping[str, Any] = inputs_raw if isinstance(inputs_raw, Mapping) else {}
    return {
        "window": config.get("window"),
        "offense_ridge": config.get("offense_ridge"),
        "defense_ridge": config.get("defense_ridge"),
        "spm_fit_sha256": inputs.get("spm_fit"),
        "spm_origin": eligibility.get("spm_origin"),
        "spm_manifest_sha256": parents.get("spm_manifest_sha256"),
        "addendum_sha256": parents.get("addendum_sha256"),
        "version": manifest.get("version"),
    }


def ei_equivalence(
    frozen_payload: Mapping[str, Any],
    refresh_manifests: Sequence[Mapping[str, Any]],
    frozen_pin: str,
) -> dict[str, Any]:
    """Field-level EI equivalence verdict: refresh config vs frozen payload + pin.

    ``fields_match`` covers the method payload (W2 window, 8000/8000 penalties,
    SPM fit file + contiguous origin, SPM manifest, addendum). ``identity_equivalent``
    is strict digest equality between the refresh config ID (``ei_refresh_config_id``:
    digest of manifest config+parents+version) and the frozen M11 pin. The pin is an
    archive-file SHA-256 shared with ``darko_dpm``, in a different hash domain from
    the refresh digest, so identity equivalence cannot be claimed from field matches
    alone — enrollment as the frozen-pin arm requires both.
    """
    if not refresh_manifests:
        raise ValueError("No EI refresh manifests supplied for equivalence")
    refresh_id = ei_refresh_config_id(list(refresh_manifests))
    flats = [_refresh_flat(m) for m in refresh_manifests]
    manifests_agree = all(flat == flats[0] for flat in flats[1:])
    refresh = flats[0]
    notes = {
        "window": "Temporal window name from the frozen EI definition.",
        "offense_ridge": "Offense residual ridge penalty.",
        "defense_ridge": "Defense residual ridge penalty.",
        "spm_fit_sha256": "Locked SPM prior fit file (final_contiguous_fit.json).",
        "spm_origin": "SPM prior origin recorded in refresh eligibility.",
        "spm_manifest_sha256": "SPM run manifest pin checked by both producers.",
        "addendum_sha256": "Frozen #36 addendum file digest.",
        "version": "Engine/archive provenance string; differs by construction.",
    }
    diffs: list[EIFieldDiff] = []
    for field in (
        "window",
        "offense_ridge",
        "defense_ridge",
        "spm_fit_sha256",
        "spm_origin",
        "spm_manifest_sha256",
        "addendum_sha256",
        "version",
    ):
        frozen_value = frozen_payload.get(field)
        refresh_value = refresh.get(field)
        if field in ("offense_ridge", "defense_ridge"):
            match = (
                frozen_value is not None
                and refresh_value is not None
                and float(frozen_value) == float(refresh_value)
            )
        else:
            match = frozen_value is not None and frozen_value == refresh_value
        diffs.append(
            EIFieldDiff(
                field, frozen_value, refresh_value, "match" if match else "mismatch", notes[field]
            )
        )
    identity_equal = refresh_id == frozen_pin
    diffs.append(
        EIFieldDiff(
            "config_identity_digest",
            frozen_pin,
            refresh_id,
            "match" if identity_equal else "incommensurable",
            "Frozen pin is the M9.6 archive-file SHA-256 (shared with darko_dpm); "
            "refresh ID is a digest of manifest config+parents+version. Different "
            "hash domains: equality would be coincidental, not a mapping.",
        )
    )
    method_fields = [d for d in diffs if d.field != "config_identity_digest"]
    # Version is provenance, not method: exclude it from fields_match.
    fields_match = manifests_agree and all(
        d.status == "match" for d in method_fields if d.field != "version"
    )
    equivalent = bool(fields_match and identity_equal)
    if equivalent:
        verdict = "equivalent"
    elif fields_match:
        verdict = "method_fields_match_identity_not_equivalent"
    else:
        verdict = "not_equivalent"
    return {
        "verdict": verdict,
        "fields_match": fields_match,
        "identity_equivalent": identity_equal,
        "equivalent_to_frozen_pin": equivalent,
        "can_enroll_as_frozen_pin_arm": equivalent,
        "manifests_agree": manifests_agree,
        "refresh_config_id": refresh_id,
        "frozen_pin": frozen_pin,
        "diff_table": [d.record() for d in diffs],
    }


# --- supplied-minutes variant --------------------------------------------------------------------


def supplied_game_raw(
    games: Sequence[Game],
    adapter: RatingAdapter,
    pace: float,
    minutes_by_game_team: Mapping[tuple[str, str], Mapping[int, float]],
) -> tuple[FloatArray, list[float]]:
    """``game_raw(view="projected")`` arithmetic with an explicit supplied minutes vector.

    Mirrors the frozen path exactly (same ``checked_snapshot`` team totals, same
    minutes-weighted sum, same pace scaling and cold-share return) except minutes come
    from the caller. Supplying ``project_minutes`` output reproduces ``game_raw``;
    supplying anything else is the minutes variant. Every (game, team) must be present
    exactly once per game; team totals must be positive and finite.
    """
    if not np.isfinite(pace) or pace <= 0:
        raise ValueError("Invalid pace")
    raw: list[float] = []
    cold_shares: list[float] = []
    cached: dict[tuple[int, date], Any] = {}
    expected_keys: set[tuple[str, str]] = set()
    for game in games:
        if game.home is None or game.away is None:
            raise ValueError(f"Game {game.game_id} lacks a home/away assignment")
        expected_keys.add((game.game_id, game.home))
        expected_keys.add((game.game_id, game.away))
    if set(minutes_by_game_team) != expected_keys:
        missing = sorted(expected_keys - set(minutes_by_game_team))
        extra = sorted(set(minutes_by_game_team) - expected_keys)
        raise ValueError(f"Supplied minutes keys mismatch: missing={missing} extra={extra}")
    for game in games:
        assert game.home is not None and game.away is not None
        key = (game.season, game.day)
        if key not in cached:
            cached[key] = checked_snapshot(adapter, *key).team()
        totals: list[float] = []
        for team in (game.home, game.away):
            minutes = dict(minutes_by_game_team[game.game_id, team])
            if any(not isinstance(p, int) or isinstance(p, bool) or p <= 0 for p in minutes) or any(
                not np.isfinite(v) or v < 0 for v in minutes.values()
            ):
                raise ValueError(f"{game.game_id}/{team}: invalid supplied minutes")
            if not minutes or sum(minutes.values()) <= 0:
                raise ValueError(f"{game.game_id}/{team}: supplied minutes total must be positive")
            total, cold = team_net(minutes, cached[key])
            totals.append(total)
            cold_shares.append(cold if minutes else 1.0)
        raw.append((totals[0] - totals[1]) * pace / 100.0)
    return np.asarray(raw, dtype=np.float64), cold_shares


def perturb_minutes(
    minutes: Mapping[tuple[str, str], Mapping[int, float]],
    *,
    game_id: str,
    team: str,
    donor: int,
    recipient: int,
    amount: float = 5.0,
) -> dict[tuple[str, str], dict[int, float]]:
    """Copy ``minutes`` with ``amount`` shifted donor -> recipient on one (game, team)."""
    if amount <= 0 or not np.isfinite(amount):
        raise ValueError("Perturbation amount must be positive and finite")
    if donor == recipient:
        raise ValueError("Donor and recipient must differ")
    out = {key: dict(value) for key, value in minutes.items()}
    slot = out.get((game_id, team))
    if slot is None or donor not in slot or recipient not in slot:
        raise ValueError(f"{game_id}/{team}: donor/recipient not in supplied minutes")
    if slot[donor] < amount:
        raise ValueError(
            f"{game_id}/{team}: donor {donor} has {slot[donor]} minutes < shift {amount}"
        )
    slot[donor] -= amount
    slot[recipient] += amount
    return out


def apply_frozen_heads(
    raws: Mapping[str, Sequence[float]],
    *,
    heads: Mapping[str, Mapping[str, float]] | None = None,
    weights: Sequence[float] | None = None,
    members: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Route raw margins through frozen heads/ensemble exactly as ``q.rehearse`` does.

    Returns calibrated margins per arm, the ensemble prediction when weights+members
    are supplied, and digests of the parameters *actually read* by this call (heads
    per arm consumed, weights list and members list passed to
    ``ensemble_prediction``). A writer that applies different heads/members therefore
    produces different consumed digests — the comparison in
    ``minutes_variant_assessment`` is a real check, not a re-hash of one dict.
    """
    calibrated: dict[str, list[float]] = {}
    consumed_heads: dict[str, dict[str, float]] = {}
    if heads is not None:
        for arm, raw in raws.items():
            head = heads[arm]
            consumed_heads[arm] = {str(k): float(head[k]) for k in sorted(head)}
            margin, _prob = calibrate(np.asarray(raw, dtype=np.float64), head)
            calibrated[arm] = [float(x) for x in margin.tolist()]
    ensemble: list[float] | None = None
    consumed_weights: list[float] | None = None
    consumed_members: list[str] | None = None
    if weights is not None and members is not None:
        consumed_weights = [float(w) for w in weights]
        consumed_members = [str(m) for m in members]
        prediction = ensemble_prediction(
            None,
            {m: (np.asarray(raws[m], dtype=np.float64),) for m in consumed_members},
            consumed_weights,
            consumed_members,
        )
        ensemble = [float(x) for x in prediction.tolist()]
    return {
        "calibrated_margin": calibrated,
        "ensemble_prediction": ensemble,
        "consumed_digests": {
            "heads_sha256": records_digest(consumed_heads) if heads is not None else None,
            "game_weights_sha256": (
                records_digest(consumed_weights) if consumed_weights is not None else None
            ),
            "members_sha256": (
                records_digest(consumed_members) if consumed_members is not None else None
            ),
            "arms_consumed": sorted(raws),
        },
    }


def compare_consumed_digests(
    baseline: Mapping[str, Any],
    variant: Mapping[str, Any],
    *,
    heads_applicable: bool,
    weights_applicable: bool,
    members_applicable: bool,
    preprocessing_applicable: bool = True,
    not_applicable_reason: str | None = None,
) -> dict[str, Any]:
    """Field-wise consumed-parameter comparison; unchecked fields are labelled, never True."""

    def _check(field: str, applicable: bool, reason: str | None) -> dict[str, Any]:
        base = baseline.get(field)
        var = variant.get(field)
        if not applicable:
            return {
                "status": "not_checked",
                "identical": None,
                "baseline_consumed_sha256": base,
                "variant_consumed_sha256": var,
                "reason": reason,
            }
        identical = base is not None and base == var
        return {
            "status": "verified_equal" if identical else "mismatch",
            "identical": identical,
            "baseline_consumed_sha256": base,
            "variant_consumed_sha256": var,
            "reason": None,
        }

    heads_check = _check("heads_sha256", heads_applicable, "no heads supplied to the assessment")
    weights_check = _check("game_weights_sha256", weights_applicable, not_applicable_reason)
    members_check = _check("members_sha256", members_applicable, not_applicable_reason)
    preprocessing_check = _check(
        "preprocessing_sha256", preprocessing_applicable, "snapshot preprocessing not applicable"
    )
    checks = [heads_check, weights_check, members_check, preprocessing_check]
    if any(check["identical"] is False for check in checks):
        overall: bool | None = False
    elif heads_applicable and heads_check["identical"] is True:
        overall = True
    else:
        overall = None
    return {
        "heads_check": heads_check,
        "weights_check": weights_check,
        "members_check": members_check,
        "preprocessing_check": preprocessing_check,
        "consumed_parameters_verified_identical": overall,
        "baseline_arms_consumed": baseline.get("arms_consumed"),
        "variant_arms_consumed": variant.get("arms_consumed"),
        "membership_arms_equal": baseline.get("arms_consumed") == variant.get("arms_consumed"),
    }


def _preprocessing_digest(adapters: Mapping[str, RatingAdapter], games: Sequence[Game]) -> str:
    """Digest of snapshot preprocessing actually loaded per arm-day (config/cold/clock)."""
    rows: list[Any] = []
    days = sorted({(g.season, g.day) for g in games})
    for arm in sorted(adapters):
        for season, day in days:
            snap = checked_snapshot(adapters[arm], season, day)
            rows.append(
                [
                    arm,
                    season,
                    day.isoformat(),
                    snap.config_hash,
                    snap.as_of_date.isoformat(),
                    snap.clock_type,
                    [float(x) for x in snap.cold],
                    snap.game_cold,
                    snap.model_id,
                ]
            )
    return records_digest(rows)


def minutes_variant_assessment(
    adapters: Mapping[str, RatingAdapter],
    games: Sequence[Game],
    index: BoxIndex,
    pace: float = EXPECTED_PACE,
    *,
    heads: Mapping[str, Mapping[str, float]] | None = None,
    weights: Sequence[float] | None = None,
    members: Sequence[str] | None = None,
    weights_not_applicable_reason: str | None = None,
    amount: float = 5.0,
) -> dict[str, Any]:
    """Baseline-vs-perturbed supplied-minutes proof across arms on one game-day.

    Both controls are routed through the head-applied prediction path (frozen
    ``game_raw`` for the baseline control, supplied-minutes raws for the variant, each
    then ``calibrate``d — and ensembled when weights/members are supplied — exactly as
    ``q.rehearse`` does). Digests compared are those captured from the parameters each
    control *actually consumed* during that routing (heads per arm, game weights,
    members, snapshot preprocessing), so a control applying different heads/members
    fails the check. Checks that cannot apply (e.g. ten-arm weights for the single-arm
    EI diagnostic) are labelled ``not_checked`` with a reason — never ``None == None``.
    """
    if not games or not adapters:
        raise ValueError("Minutes assessment needs at least one game and one arm")
    baseline = common_projected_minutes(index, games)
    first = games[0]
    assert first.home is not None
    team_minutes = baseline[first.game_id, first.home]
    ranked = sorted(team_minutes.items(), key=lambda kv: (-kv[1], kv[0]))
    donor = next((p for p, v in ranked if v >= amount), None)
    recipient = next((p for p, _ in ranked if p != donor), None)
    if donor is None or recipient is None:
        raise ValueError("No eligible donor/recipient pair for the minutes perturbation")
    perturbed = perturb_minutes(
        baseline,
        game_id=first.game_id,
        team=first.home,
        donor=donor,
        recipient=recipient,
        amount=amount,
    )
    per_arm: dict[str, Any] = {}
    all_changed = True
    all_equivalent = True
    deterministic = True
    frozen_raws: dict[str, list[float]] = {}
    supplied_raws: dict[str, list[float]] = {}
    perturbed_raws: dict[str, list[float]] = {}
    for arm, adapter in adapters.items():
        frozen_raw, _ = game_raw(games, index, adapter, pace, view="projected")
        supplied_raw, _ = supplied_game_raw(games, adapter, pace, baseline)
        perturbed_raw, _ = supplied_game_raw(games, adapter, pace, perturbed)
        perturbed_raw_again, _ = supplied_game_raw(games, adapter, pace, perturbed)
        max_equiv = float(np.max(np.abs(supplied_raw - frozen_raw))) if frozen_raw.size else 0.0
        changes = [float(x) for x in (perturbed_raw - supplied_raw).tolist()]
        changed = any(abs(x) > 1e-9 for x in changes)
        same_again = bool(np.array_equal(perturbed_raw, perturbed_raw_again))
        all_equivalent = all_equivalent and max_equiv <= 1e-9
        all_changed = all_changed and changed
        deterministic = deterministic and same_again
        frozen_raws[arm] = [float(x) for x in frozen_raw.tolist()]
        supplied_raws[arm] = [float(x) for x in supplied_raw.tolist()]
        perturbed_raws[arm] = [float(x) for x in perturbed_raw.tolist()]
        per_arm[arm] = {
            "baseline_max_abs_diff_vs_game_raw": max_equiv,
            "perturbed_raw_change": changes,
            "perturbed_changed": changed,
            "perturbed_deterministic_rerun": same_again,
            "baseline_supplied_raw": supplied_raws[arm],
            "perturbed_supplied_raw": perturbed_raws[arm],
        }

    # Head-applied routing for every control (frozen baseline, supplied baseline,
    # perturbed variant), capturing the parameters each routing actually consumed.
    def _applied(raws: Mapping[str, Sequence[float]]) -> dict[str, Any]:
        applied = apply_frozen_heads(raws, heads=heads, weights=weights, members=members)
        digests = dict(applied["consumed_digests"])
        digests["preprocessing_sha256"] = _preprocessing_digest(adapters, games)
        applied["consumed_digests"] = digests
        return applied

    frozen_applied = _applied(frozen_raws)
    supplied_applied = _applied(supplied_raws)
    variant_applied = _applied(perturbed_raws)
    for arm in adapters:
        if heads is not None:
            per_arm[arm]["baseline_calibrated_margin"] = frozen_applied["calibrated_margin"][arm]
            per_arm[arm]["variant_calibrated_margin"] = variant_applied["calibrated_margin"][arm]
    weights_applicable = weights is not None and members is not None
    consumed = compare_consumed_digests(
        frozen_applied["consumed_digests"],
        variant_applied["consumed_digests"],
        heads_applicable=heads is not None,
        weights_applicable=weights_applicable,
        members_applicable=weights_applicable,
        preprocessing_applicable=True,
        not_applicable_reason=(
            weights_not_applicable_reason
            or "ten-arm ensemble weights/members not supplied to this assessment"
        ),
    )
    consumed["supplied_baseline_consumed_digests"] = supplied_applied["consumed_digests"]
    consumed["supplied_baseline_matches_frozen_consumed"] = (
        supplied_applied["consumed_digests"] == frozen_applied["consumed_digests"]
    )
    return {
        "game_id": first.game_id,
        "team": first.home,
        "donor": donor,
        "recipient": recipient,
        "amount": amount,
        "baseline_minutes_digest": records_digest(
            [
                [gid, team, int(p), float(v)]
                for (gid, team), slot in sorted(baseline.items())
                for p, v in sorted(slot.items())
            ]
        ),
        "perturbed_minutes_digest": records_digest(
            [
                [gid, team, int(p), float(v)]
                for (gid, team), slot in sorted(perturbed.items())
                for p, v in sorted(slot.items())
            ]
        ),
        "supplied_reproduces_game_raw_all_arms": all_equivalent,
        "all_arms_changed_under_perturbation": all_changed,
        "deterministic_rerun_all_arms": deterministic,
        "baseline_ensemble_prediction": frozen_applied["ensemble_prediction"],
        "variant_ensemble_prediction": variant_applied["ensemble_prediction"],
        "ensemble_changed_under_perturbation": (
            frozen_applied["ensemble_prediction"] is not None
            and variant_applied["ensemble_prediction"] is not None
            and frozen_applied["ensemble_prediction"] != variant_applied["ensemble_prediction"]
        ),
        "consumed_parameters": consumed,
        "per_arm": per_arm,
    }


# --- independent grader ---------------------------------------------------------------------------
# Coded from raw snapshot arrays + supplied minutes only. It deliberately does not call
# supplied_game_raw, team_net, records_digest or any writer helper: lookups, cold
# fallback, budgets and input IDs are re-derived here with fresh joins.


def _grader_input_id(
    *, arm: str, game_id: str, team: str, snapshot: RatingSnapshot, slot: Mapping[int, float]
) -> str:
    totals = snapshot.o_impact + snapshot.d_impact
    cold_total = snapshot.game_cold if snapshot.game_cold is not None else float(sum(snapshot.cold))
    by_player = {
        int(pid): float(total)
        for pid, total in zip(snapshot.player_id.tolist(), totals.tolist(), strict=True)
    }
    rows = [
        [int(player), float(value), by_player.get(int(player), cold_total)]
        for player, value in sorted(slot.items())
    ]
    payload = {
        "arm": arm,
        "game_id": game_id,
        "team": team,
        "config_hash": snapshot.config_hash,
        "as_of": snapshot.as_of_date.isoformat(),
        "season": snapshot.season,
        "rows": rows,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def independent_grader(
    games: Sequence[Game],
    pace: float,
    snapshots: Mapping[str, RatingSnapshot],
    minutes_by_game_team: Mapping[tuple[str, str], Mapping[int, float]],
    writer_raws: Mapping[str, Sequence[float]],
    writer_input_ids: Mapping[tuple[str, str, str], str] | None = None,
    *,
    tol: float = 1e-8,
) -> dict[str, Any]:
    """Re-derive keys, team-minute budgets, input IDs and raw margins from raw inputs.

    A mismatch on any arm/game is recorded (never raised) and fails the grader;
    qualification of the minutes variant / writer path requires ``status == "pass"``.
    """
    mismatches: list[str] = []
    budget_violations: list[dict[str, Any]] = []
    expected_keys: list[tuple[str, str]] = []
    for game in games:
        if game.home is None or game.away is None:
            mismatches.append(f"{game.game_id}: missing home/away in grader input")
            continue
        expected_keys.extend([(game.game_id, game.home), (game.game_id, game.away)])
    if sorted(minutes_by_game_team) != sorted(expected_keys):
        mismatches.append("supplied minutes keys differ from the expected game/team keys")
    for key in expected_keys:
        slot = minutes_by_game_team.get(key, {})
        total = float(sum(float(v) for v in slot.values()))
        if abs(total - TEAM_MINUTES_BUDGET) > 1e-6:
            budget_violations.append(
                {
                    "game_id": key[0],
                    "team": key[1],
                    "total_minutes": total,
                    "budget": TEAM_MINUTES_BUDGET,
                }
            )
    if set(writer_raws) != set(snapshots):
        mismatches.append("writer arms differ from grader snapshot arms")
    per_arm: dict[str, Any] = {}
    for arm, snapshot in snapshots.items():
        totals_by_player = {
            int(pid): float(total)
            for pid, total in zip(
                snapshot.player_id.tolist(),
                (snapshot.o_impact + snapshot.d_impact).tolist(),
                strict=True,
            )
        }
        cold_total = (
            float(snapshot.game_cold)
            if snapshot.game_cold is not None
            else float(sum(snapshot.cold))
        )
        derived: list[float] = []
        input_ids: dict[str, str] = {}
        for game in games:
            if game.home is None or game.away is None:
                continue
            team_totals: list[float] = []
            for team in (game.home, game.away):
                slot = minutes_by_game_team.get((game.game_id, team), {})
                net = 0.0
                for player in sorted(slot):
                    rating = totals_by_player.get(int(player), cold_total)
                    net += float(slot[player]) / 48.0 * rating
                team_totals.append(net)
                input_ids[f"{game.game_id}|{team}"] = _grader_input_id(
                    arm=arm, game_id=game.game_id, team=team, snapshot=snapshot, slot=slot
                )
            derived.append((team_totals[0] - team_totals[1]) * pace / 100.0)
        writer = [float(x) for x in writer_raws.get(arm, [])]
        max_diff = (
            max((abs(a - b) for a, b in zip(derived, writer, strict=True)), default=0.0)
            if len(derived) == len(writer)
            else None
        )
        if max_diff is None or max_diff > tol:
            mismatches.append(f"{arm}: writer raw margins differ from grader re-derivation")
        id_mismatch: list[str] = []
        if writer_input_ids is not None:
            for game in games:
                if game.home is None or game.away is None:
                    continue
                for team in (game.home, game.away):
                    expected_id = input_ids[f"{game.game_id}|{team}"]
                    supplied_id = writer_input_ids.get((arm, game.game_id, team))
                    if supplied_id != expected_id:
                        id_mismatch.append(f"{game.game_id}|{team}")
            if id_mismatch:
                mismatches.append(f"{arm}: input IDs differ for {id_mismatch}")
        per_arm[arm] = {
            "derived_raw": derived,
            "max_abs_diff_vs_writer": max_diff,
            "input_id_mismatches": id_mismatch,
            "grader_input_ids": input_ids,
        }
    if budget_violations:
        mismatches.append(f"team-minute budget violations: {len(budget_violations)}")
    return {
        "status": "pass" if not mismatches else "fail",
        "mismatches": mismatches,
        "budget_violations": budget_violations,
        "expected_games": len(games),
        "per_arm": per_arm,
    }


def _independent_jsonable(value: Any) -> Any:
    """Fresh recursive conversion for the grader-side input pin (no writer helpers)."""
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _independent_jsonable(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise ValueError("naive clock in independent input pin")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {str(k): _independent_jsonable(v) for k, v in value.items()}
    if isinstance(value, (frozenset, set)):
        return sorted((_independent_jsonable(v) for v in value), key=repr)
    if isinstance(value, (tuple, list)):
        return [_independent_jsonable(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(f"independent pin: unsupported value type {type(value)!r}")


def independent_input_pin(snapshot: Any, forecast: Any) -> str:
    """Grader-side re-derivation of the #540 delivery input pin from raw inputs.

    Reimplemented from the ``m12_delivery.input_pin`` definition (canonical JSON of
    the snapshot with UTC-stamped clocks plus the forecast box digests, SHA-256) with
    no writer-helper import: dataclasses are walked field-by-field, datetimes are
    stamped in UTC, tuples become lists. This computes the pin value only; it does not
    re-check the delivery strictness gates (those are the reader's job in #540).
    """
    payload = {
        "snapshot": _independent_jsonable(snapshot),
        "box": [str(x) for x in forecast.box_sha256],
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


# --- budgets, failure accounting, readiness --------------------------------------------------------


def peak_rss_mib() -> float:
    """Process-cumulative peak RSS (self+children rusage), the #540/#541 pattern."""
    peak = sum(
        resource.getrusage(kind).ru_maxrss
        for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    return peak / (1024**2 if sys.platform == "darwin" else 1024)


def budget_assessment(
    *,
    cold_refresh_seconds: float | None,
    seal_seconds: float | None,
    peak_rss_mib_value: float | None,
) -> dict[str, Any]:
    """Measured-vs-budget record. Missing measurements fail closed (within=False)."""

    def _check(measured: float | None, budget: float) -> dict[str, Any]:
        return {
            "measured": measured,
            "budget": budget,
            "within_budget": bool(measured is not None and measured <= budget),
        }

    seal_slack_remaining = (
        BUDGET_SEAL_SECONDS + BUDGET_SEAL_SLACK_SECONDS - seal_seconds
        if seal_seconds is not None
        else None
    )
    rss_gib = peak_rss_mib_value / 1024.0 if peak_rss_mib_value is not None else None
    return {
        "label": EVIDENCE_LABEL,
        "cold_refresh_seconds": _check(cold_refresh_seconds, BUDGET_COLD_REFRESH_SECONDS),
        "seal_seconds": _check(seal_seconds, BUDGET_SEAL_SECONDS),
        "seal_slack_seconds": BUDGET_SEAL_SLACK_SECONDS,
        "seal_seconds_remaining_with_slack": seal_slack_remaining,
        "peak_rss_gib": _check(rss_gib, BUDGET_RSS_GIB),
        "peak_rss_mib_measured": peak_rss_mib_value,
        "within_all_budgets": bool(
            cold_refresh_seconds is not None
            and seal_seconds is not None
            and rss_gib is not None
            and cold_refresh_seconds <= BUDGET_COLD_REFRESH_SECONDS
            and seal_seconds <= BUDGET_SEAL_SECONDS
            and rss_gib <= BUDGET_RSS_GIB
        ),
    }


def failure_case_accounting(
    counts: Mapping[str, int],
    expected_games: int,
    *,
    restart_verified: bool | None = None,
) -> dict[str, Any]:
    """Account every expected game across dispositions; name any missing failure case."""
    accounted = int(sum(int(v) for v in counts.values()))
    cases_present: dict[str, bool] = {}
    for case in FAILURE_CASES:
        if case == "restart":
            cases_present[case] = restart_verified is True
        else:
            cases_present[case] = int(counts.get(_CASE_DISPOSITIONS[case], 0)) > 0
    return {
        "expected_games": expected_games,
        "accounted_games": accounted,
        "counts": {str(k): int(v) for k, v in counts.items()},
        "all_games_accounted": accounted == expected_games,
        "cases_present": cases_present,
        "missing_cases": [c for c, present in cases_present.items() if not present],
    }


def _clean_ok(attempt: Mapping[str, Any]) -> bool:
    """Gate on the clean-build attempt only.

    The next-day record is adapter-load evidence only: the same read-only adapters are
    queried on a later day with no state carried and no refit, so it is recorded but
    deliberately not a readiness gate (no clean-vs-incremental same-day comparison is
    claimed). Current verdicts are unaffected: the nine arms block on missing
    producers and EI on identity before any attempt gate is reached.
    """
    value = attempt.get("clean_build")
    if isinstance(value, Mapping):
        return value.get("status") == "success"
    return value is True


def readiness_verdicts(
    live_rows: Sequence[Mapping[str, Any]],
    attempts: Mapping[str, Mapping[str, Any]],
    ei_assessment: Mapping[str, Any] | None,
    budgets: Mapping[str, Any] | None,
    *,
    grader_pass: bool = False,
) -> dict[str, dict[str, Any]]:
    """Per-arm qualification verdict with owner + blocker. Full claim needs all qualified."""
    out: dict[str, dict[str, Any]] = {}
    timing_ok = bool((budgets or {}).get("within_all_budgets"))
    for row in live_rows:
        arm = str(row["arm"])
        blocker = row.get("producer_blocker", {}) or {}
        owner = str(blocker.get("owner_module", ""))
        attempt = attempts.get(arm, {}) or {}
        clean_ok = _clean_ok(attempt)
        reasons: list[str] = []
        diagnostic = None
        if not row.get("live_producer_2026_27"):
            verdict = "blocked_missing_producer"
            reasons.append("no_live_2026_27_producer")
        elif arm == "ei_daily" and not bool((ei_assessment or {}).get("equivalent_to_frozen_pin")):
            verdict = "blocked_identity"
            reasons.append("refresh_identity_not_equivalent_to_frozen_pin")
            if bool((ei_assessment or {}).get("fields_match")) and clean_ok:
                diagnostic = "conditional_diagnostic_only"
                reasons.append("method_fields_match_but_identity_mapping_absent")
        elif (row.get("source_rights", {}) or {}).get("permitted_live_private") is False:
            verdict = "blocked_rights"
            reasons.append("live_production_not_permitted_under_adr0051_posture")
        elif not timing_ok:
            verdict = "blocked_timing"
            reasons.append("measured_time_or_memory_exceeds_contract_budget")
        elif not clean_ok:
            verdict = "blocked_missing_producer"
            reasons.append("archived_clean_build_attempt_not_successful")
        elif not grader_pass:
            verdict = "blocked_identity"
            reasons.append("independent_grader_did_not_pass")
        else:
            verdict = "qualified"
        if verdict == "qualified":
            blocker_text = ""
        elif verdict == "blocked_identity" and arm == "ei_daily":
            blocker_text = (
                "No explicit mapping from refresh digest "
                f"{(ei_assessment or {}).get('refresh_config_id')} to frozen pin "
                f"{(ei_assessment or {}).get('frozen_pin')}; the pin is the shared M9.6 "
                "archive-file hash, so EI remains a separately labelled diagnostic."
            )
            owner = "bil.models.ei_2027_silver_refresh + bil.evaluation.m12_qualify (adapter)"
        else:
            blocker_text = str(blocker.get("missing_piece", ""))
        out[arm] = {
            "verdict": verdict,
            "qualified": verdict == "qualified",
            "diagnostic_status": diagnostic,
            "owner": owner,
            "blocker": blocker_text,
            "reasons": reasons,
        }
    return out


def overall_verdict(verdicts: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    qualified = sorted(arm for arm, row in verdicts.items() if row.get("qualified"))
    return {
        "full_reference_qualified": len(verdicts) == 10 and len(qualified) == 10,
        "qualified_arms": qualified,
        "blocked_arms": {
            arm: str(row.get("verdict"))
            for arm, row in verdicts.items()
            if not row.get("qualified")
        },
        "label": EVIDENCE_LABEL,
        "note": (
            "Synthetic/archived rehearsal cannot establish live readiness; a missing "
            "producer, identity mapping, rights admission or timed live run blocks N."
        ),
    }


# --- evidence sealing / writing ---------------------------------------------------------------------


def seal_evidence(payload: Mapping[str, Any]) -> dict[str, Any]:
    sealed = {str(k): v for k, v in payload.items() if k != "evidence_sha256"}
    sealed["evidence_sha256"] = records_digest(sealed)
    return sealed


def _is_repo_root(path: Path) -> bool:
    return (path / "docs" / "research" / "m11-final-freeze.json").is_file()


def _output_repo_roots(resolved: Path) -> tuple[Path, ...]:
    roots: list[Path] = []
    for candidate in (Path(__file__).resolve().parents[3], Path.cwd().resolve(), *resolved.parents):
        if _is_repo_root(candidate) and candidate not in roots:
            roots.append(candidate)
    return tuple(roots)


def write_evidence(payload: Mapping[str, Any], output: Path) -> Path:
    """Seal and write evidence JSON: exclusive-create, outside the repository only."""
    resolved = output.resolve()
    if any(resolved.is_relative_to(root) for root in _output_repo_roots(resolved)):
        raise ValueError(f"Evidence output must be outside the repository: {resolved}")
    if resolved.exists():
        raise ValueError(f"Refusing to overwrite existing evidence: {resolved}")
    sealed = seal_evidence(payload)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(sealed, indent=2, sort_keys=True) + "\n"
    try:
        with resolved.open("x", encoding="utf-8") as handle:
            handle.write(text)
    except FileExistsError:
        raise ValueError(f"Refusing to overwrite existing evidence: {resolved}") from None
    return resolved


def read_evidence(path: Path) -> dict[str, Any]:
    payload: dict[str, Any] = dict(json.loads(path.read_text(encoding="utf-8")))
    stored = payload.pop("evidence_sha256", None)
    if stored is None or records_digest(payload) != stored:
        raise ValueError("Evidence differs from its canonical digest")
    if payload.get("version") != VERSION or payload.get("issue") != ISSUE:
        raise ValueError("Evidence constant fields differ from the registered constants")
    payload["evidence_sha256"] = stored
    return payload


# --- #540 delivery timing battery (synthetic, lazy heavy imports) -----------------------------------


def synthetic_delivery_battery(root: Path) -> dict[str, Any]:
    """15-game simultaneous-tip battery through #540 machinery, incl. failure cases.

    Synthetic rehearsal evidence only (labelled, never live readiness): clean batch,
    restart/recovery idempotence, revision (invalid-correction only; see return note),
    lost caller receipt recovered by slot from the witness, duplicate, missing delivery
    and an earlier-tip case each exercised through ``read_delivery`` dispositions.
    Grader-side evidence input pins are re-derived with ``independent_input_pin``,
    never the writer's ``input_pin`` helper. The battery wall includes a deliberate
    pre-slate sleep until the slate origin (~2 s idle), which overstates seal latency:
    the within-budget conclusion is therefore conservative in that component.
    """
    from datetime import UTC, datetime, timedelta

    from bil.evaluation import m12_rehearsal as rehearsal
    from bil.evaluation.m12_delivery import Evidence, counts, make_bundle, read_delivery
    from bil.evaluation.m12_witness import initialize, recover, submit

    started = time.perf_counter()
    public = initialize(root)
    start = datetime.now(UTC) + timedelta(seconds=2)
    plan = rehearsal.slate(start)
    denominator = submit(root, "denominator", plan.payload())
    sleep_started = time.perf_counter()
    time.sleep(max(0.0, (start - datetime.now(UTC)).total_seconds()))
    sleep_seconds = time.perf_counter() - sleep_started
    deliveries: dict[str, list[bytes]] = {}
    payloads: dict[str, bytes] = {}
    evidence: dict[str, Evidence] = {}
    from dataclasses import replace as _replace

    for game in plan.games:
        snapshot, projection = rehearsal.controls_for(game)
        fixture = rehearsal.candidate(projection)
        projection = _replace(projection, generated_at=datetime.now(UTC))
        payload = make_bundle(plan, denominator, game, snapshot, projection, fixture)
        payloads[game.game_id] = payload
        deliveries[game.game_id] = [submit(root, game.game_id, payload)]
    sealed_at = time.perf_counter()
    for game in plan.games:
        from bil.evaluation.m12_rehearsal import controls_for

        # Grader-side evidence: pin re-derived independently, not via the writer helper.
        evidence[game.game_id] = Evidence(
            game,
            independent_input_pin(*controls_for(game)),
            game.scheduled_tip + timedelta(minutes=7),
        )
    clean = read_delivery(public, plan, denominator, deliveries, evidence)
    first = plan.games[0]
    replay = submit(root, first.game_id, payloads[first.game_id])
    restart_identical = replay == deliveries[first.game_id][0]
    recovered = recover(root, public, first.game_id) == replay

    def _counts(rows: Mapping[str, Any]) -> dict[str, int]:
        return counts(rows)

    variants: dict[str, dict[str, int]] = {}
    deliveries_lost = dict(deliveries)
    del deliveries_lost[plan.games[1].game_id]
    variants["lost_receipt"] = _counts(
        read_delivery(public, plan, denominator, deliveries_lost, evidence)
    )
    # Lost caller receipt/ack: the witness slot file remains; recover() by slot must
    # return the original sealed bytes, and grading with the recovered bytes admits.
    lost_gid = plan.games[1].game_id
    recovered_bytes = recover(root, public, lost_gid)
    lost_recovered_identical = recovered_bytes == deliveries[lost_gid][0]
    deliveries_recovered = dict(deliveries_lost)
    deliveries_recovered[lost_gid] = [recovered_bytes]
    variants["lost_receipt_recovered"] = _counts(
        read_delivery(public, plan, denominator, deliveries_recovered, evidence)
    )
    deliveries_missing = dict(deliveries)
    del deliveries_missing[plan.games[3].game_id]
    variants["missing"] = _counts(
        read_delivery(public, plan, denominator, deliveries_missing, evidence)
    )
    deliveries_dup = dict(deliveries)
    dup_key = plan.games[2].game_id
    deliveries_dup[dup_key] = deliveries_dup[dup_key] * 2
    variants["duplicate"] = _counts(
        read_delivery(public, plan, denominator, deliveries_dup, evidence)
    )
    changed = _replace(
        first,
        scheduled_tip=first.scheduled_tip + timedelta(hours=1),
        schedule_sha256=hashlib.sha256(b"correction").hexdigest(),
        schedule_available_at=start + timedelta(seconds=1),
    )
    variants["revision"] = _counts(
        read_delivery(
            public,
            plan,
            denominator,
            deliveries,
            {**evidence, first.game_id: _replace(evidence[first.game_id], latest=changed)},
        )
    )
    from bil.evaluation.m12_delivery import origin as _origin

    earlier = {
        **evidence,
        first.game_id: _replace(evidence[first.game_id], actual_tip=_origin(first)),
    }
    variants["earlier_tip"] = _counts(read_delivery(public, plan, denominator, deliveries, earlier))
    wall = time.perf_counter() - started
    clean_counts = _counts(clean)
    # Each variant is a separate 15-game grading pass; cases exercised are recorded
    # per variant (never summed across variants into one denominator).
    cases_exercised = {
        "revision": int(variants["revision"].get("invalid_correction", 0)) > 0,
        "restart": bool(restart_identical and recovered),
        "lost_receipt": bool(
            int(variants["lost_receipt"].get("missing", 0)) > 0
            and lost_recovered_identical
            and int(variants["lost_receipt_recovered"].get("admitted", 0)) == len(plan.games)
        ),
        "earlier_tip": int(variants["earlier_tip"].get("not_before_tip", 0)) > 0,
        "duplicate": int(variants["duplicate"].get("duplicate", 0)) > 0,
        "missing": int(variants["missing"].get("missing", 0)) > 0,
    }
    accounting = failure_case_accounting(
        clean_counts,
        expected_games=len(plan.games),
        restart_verified=bool(restart_identical and recovered),
    )
    return {
        "label": EVIDENCE_LABEL,
        "games": len(plan.games),
        "clean_counts": clean_counts,
        "variants": variants,
        "cases_exercised": cases_exercised,
        "restart_identical": restart_identical,
        "recovered_after_restart": recovered,
        "wall_seconds_total_battery": wall,
        "seconds_to_last_ack_approx": sealed_at - started,
        "pre_slate_sleep_seconds": sleep_seconds,
        "wall_note": (
            "Total wall includes the deliberate pre-slate sleep until the slate origin "
            "(idle wait); that component overstates seal latency, so the within-budget "
            "reading is conservative for it. Multiple grading passes are included."
        ),
        "independent_input_pin_used_for_evidence": True,
        "lost_receipt_recovered_identical": lost_recovered_identical,
        "revision_case_scope": (
            "invalid-correction only exercised here (real clocks); valid-correction "
            "admission is covered by tests/test_m12_delivery.py deterministic tests "
            "and the valid-correction/recover test in test_m12_live_qualification.py"
        ),
        "peak_rss_mib": peak_rss_mib(),
        "clean_batch_accounting": accounting,
    }


# --- real-data CLI -----------------------------------------------------------------------------------


def _ei_single_day_record(ei_run: Mapping[str, Any], adapter: RatingAdapter) -> dict[str, Any]:
    """Compare the archived 2026-11-15 EI attempt against the #541 rehearsal record."""
    snapshot_next: dict[str, Any]
    try:
        snap = checked_snapshot(adapter, 2026, date(2026, 12, 1))
        snapshot_next = {"status": "success", "as_of": snap.as_of_date.isoformat()}
    except Exception as exc:  # recorded, not raised
        snapshot_next = {"status": "failure", "reason": f"{type(exc).__name__}: {exc}"}
    day = (ei_run.get("per_day") or [{}])[0]
    record = (day.get("arms") or {}).get("ei_daily") or {}
    games = day.get("games") or []
    matches = {
        "games": len(games) == EI_541_REHEARSAL_DAY["games"],
        "status": record.get("status") == EI_541_REHEARSAL_DAY["status"],
        "cold_share_mean": record.get("cold_share_mean") == EI_541_REHEARSAL_DAY["cold_share_mean"],
        "minutes_coverage": record.get("minutes_coverage_rated_share")
        == EI_541_REHEARSAL_DAY["minutes_coverage_rated_share"],
        "freshness_lag_days": record.get("freshness_lag_days")
        == EI_541_REHEARSAL_DAY["freshness_lag_days"],
    }
    return {
        "origin": EI_541_REHEARSAL_DAY["origin"],
        "games": len(games),
        "record": {
            "status": record.get("status"),
            "cold_share_mean": record.get("cold_share_mean"),
            "minutes_coverage_rated_share": record.get("minutes_coverage_rated_share"),
            "freshness_lag_days": record.get("freshness_lag_days"),
            "config_hash": record.get("config_hash"),
        },
        "matches_541_record": matches,
        "all_match": all(matches.values()),
        "next_origin_snapshot_adapter_load": snapshot_next,
    }


def _build_real_evidence(
    data: Path, *, skip_rehearsal: bool, skip_delivery: bool
) -> dict[str, Any]:
    from bil.evaluation import m12_qualify as q
    from bil.evaluation.m12_reference import _adapters
    from bil.models.spm_build import read_json as _read_json

    started = time.perf_counter()
    freeze, report, freeze_sha256, report_sha256 = q.verified_frozen_inputs()
    inventory = q.build_arm_inventory(freeze, report)
    heads, _intercepts = q.frozen_heads_intercepts(report)
    game_weights, _poss_weights, members = q.frozen_weights(report)
    coverage = q.probe_coverage(data, freeze)

    # EI equivalence from the real #304 manifests + frozen addendum payload (first test).
    from bil.data.pilot_sources import sha256_file
    from bil.models.expected_impact import SPM_MANIFEST
    from bil.models.expected_impact_outer import ADDENDUM, parse_config

    refresh_root = data / q.EI_2026_REFRESH_REL / "rehearsal_origins"
    origin_dirs = sorted(p.parent for p in refresh_root.glob("*/*/ratings.csv"))
    if not origin_dirs:
        raise FileNotFoundError(f"No EI 2026 refresh origins under {refresh_root}")
    manifests = [dict(_read_json(d / "manifest.json")) for d in origin_dirs]
    frozen_pin = str(freeze["models"]["ei_daily"]["config_hash"])
    addendum_sha = sha256_file(ADDENDUM)
    archive_path = data / "processed" / str(freeze["m96_archive"]["path"])
    spm_origin, archive_version = m96_archive_origin_and_version(archive_path, frozen_pin)
    frozen_payload = frozen_ei_payload(
        parse_config(ADDENDUM.read_text(encoding="utf-8")),
        addendum_sha256=addendum_sha,
        spm_manifest_sha256=SPM_MANIFEST,
        spm_origin=spm_origin,
        version_label=f"m9.6-archive:{archive_version}",
    )
    equivalence = ei_equivalence(frozen_payload, manifests, frozen_pin)

    attempts: dict[str, Any] = {}
    measurements: dict[str, Any] = {}
    grader_record: dict[str, Any] = {"status": "not_run", "note": "rehearsal skipped"}
    minutes_record: dict[str, Any] = {"status": "not_run", "note": "rehearsal skipped"}
    ei_minutes_record: dict[str, Any] = {"status": "not_run", "note": "rehearsal skipped"}
    ei_day_record: dict[str, Any] = {"status": "not_run"}
    cold_wall: float | None = None
    if not skip_rehearsal:
        from bil.models.darko import validation as darko
        from bil.models.expected_impact_outer import ADDENDUM as _ADD
        from bil.models.refresh_cadence import _published_games

        published, _margins = _published_games(data / "processed")
        pace = float(published["pace"])
        if abs(pace - EXPECTED_PACE) > 1e-9:
            raise ValueError(f"Frozen pace differs: {pace} vs {EXPECTED_PACE}")
        config_by_arm = {str(pin["arm"]): str(pin["config_hash"]) for pin in pin_exports(freeze)}
        logs, all_games = darko._load_all_logs_and_games(
            data / "raw", parse_config(_ADD.read_text())
        )
        hist_index = BoxIndex.build({s: logs[s] for s in (2022, 2023, 2024, 2025)})
        game_days = q.sample_game_days(all_games, seasons=(2025,), per_season=2)
        adapters = _adapters(data, dict(freeze), (2025,))
        try:
            historical = q.rehearse(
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
                label="archived_2025_clean_plus_next_day_load",
            )
            per_day = historical["per_day"]
            for arm in adapters:
                days = [d["arms"][arm] for d in per_day]
                attempts[arm] = {
                    "mode": "archived_export_replay",
                    "clean_build": days[0] if days else {"status": "failure"},
                    "next_day_adapter_load": {
                        "record": days[1] if len(days) > 1 else {"status": "failure"},
                        "evidence_kind": (
                            "adapter_load_only_same_readonly_adapters_no_state_carried_no_refit"
                        ),
                        "readiness_gate": False,
                    },
                    "producer_refit_2026": {
                        "status": "blocked_missing_producer",
                        "note": "archived replay only; no 2026 producer refit exists",
                    },
                }
                summary = historical["per_arm_summary"][arm]
                measurements[arm] = {
                    "status": "measured_archived_replay",
                    "measured_wall_seconds": summary["attempt_wall_seconds_total"],
                    "measured_peak_rss_mib": summary["process_peak_rss_mib_max"],
                    "note": "adapter loading excluded (built before rehearsal); "
                    "process-cumulative peak RSS, not a per-arm allocation",
                }
            # Minutes variant + independent grader on the first archived day.
            day0 = game_days[0]
            try:
                minutes_record = {
                    "status": "success",
                    **minutes_variant_assessment(
                        adapters,
                        day0.games,
                        hist_index,
                        pace,
                        heads=heads,
                        weights=game_weights["all"],
                        members=members["all"],
                    ),
                }
                baseline_minutes = common_projected_minutes(hist_index, day0.games)
                writer_raws = {
                    arm: minutes_record["per_arm"][arm]["baseline_supplied_raw"] for arm in adapters
                }
                snapshots = {
                    arm: checked_snapshot(adapters[arm], 2025, day0.day) for arm in adapters
                }
                # The supplied-minutes writer emits no input IDs, so none are compared
                # here (never manufactured by the grader itself); the grader still
                # re-derives keys, budgets and raw margins and records its own IDs.
                # Input-ID comparison is exercised on synthetic fixtures in tests.
                grader_record = independent_grader(
                    day0.games, pace, snapshots, baseline_minutes, writer_raws
                )
                grader_record["writer_input_ids_supplied"] = False
            except Exception as exc:  # recorded, not raised
                minutes_record = {"status": "failure", "reason": f"{type(exc).__name__}: {exc}"}
                grader_record = {"status": "fail", "reason": minutes_record["reason"]}
        finally:
            pass
        # EI 2026 single archived day through frozen heads, vs the #541 record.
        import duckdb

        from bil.evaluation.m12_qualify import GameDay as _GD
        from bil.features.box_build import load_appearances
        from bil.models.team_outcomes import team_games

        ei_adapter, _provenance = ei_refresh_adapter(origin_dirs)
        crosswalk_dir = data / q.EI_2026_BOX_REL
        with duckdb.connect() as connection:
            logs_2026, _ = load_appearances(connection, crosswalk_dir, season_start_year=2026)
        games_2026, _counts = team_games(crosswalk_dir, 2026)
        index_2026 = BoxIndex.build({2025: logs[2025], 2026: logs_2026})
        day_1115 = tuple(
            sorted((g for g in games_2026 if g.day == date(2026, 11, 15)), key=lambda g: g.game_id)
        )
        day_1201 = tuple(
            sorted((g for g in games_2026 if g.day == date(2026, 12, 1)), key=lambda g: g.game_id)
        )
        ei_run = q.rehearse(
            {"ei_daily": ei_adapter},
            (_GD(2026, date(2026, 11, 15), day_1115), _GD(2026, date(2026, 12, 1), day_1201)),
            index_2026,
            pace=pace,
            heads=heads,
            game_weights_all=game_weights["all"],
            members_all=members["all"],
            expected_config_hashes={"ei_daily": EI_REFRESH_CONFIG_ID_PIN},
            arms=("ei_daily",),
            label="ei_2026_single_day",
        )
        ei_day_record = _ei_single_day_record(ei_run, ei_adapter)
        ei_attempt_day = ei_run["per_day"][0]["arms"]["ei_daily"]
        attempts["ei_daily"] = {
            "mode": "ei_2026_refresh_adapter_archived_origins",
            "clean_build": ei_attempt_day,
            "next_day_adapter_load": {
                "adapter_load_status": (
                    "success"
                    if ei_day_record["next_origin_snapshot_adapter_load"]["status"] == "success"
                    else "failure"
                ),
                "evidence_kind": "adapter_load_only_snapshot_load_no_state_carried_no_refit",
                "readiness_gate": False,
                "snapshot_only": ei_day_record["next_origin_snapshot_adapter_load"],
                "game_attempt_2026_12_01": ei_run["per_day"][1]["arms"]["ei_daily"],
                "note": (
                    "2026-12-01 snapshot load succeeds but its game attempt fails "
                    "no_games_on_day; this is load evidence only, not an incremental "
                    "producer proof and not a readiness gate."
                ),
            },
            "producer_refit_2026": {
                "status": "producer_exists_origins_archived",
                "note": "bounded run reuses #304 archived origins via the adapter; "
                "no refresh_origin refit was executed in this qualification",
            },
        }
        measurements["ei_daily"] = {
            "status": "measured_adapter_and_rehearsal",
            "measured_wall_seconds": ei_run["per_arm_summary"]["ei_daily"][
                "attempt_wall_seconds_total"
            ],
            "measured_peak_rss_mib": ei_run["per_arm_summary"]["ei_daily"][
                "process_peak_rss_mib_max"
            ],
            "note": "EI adapter build + two-origin rehearsal; process-cumulative peak RSS",
        }
        try:
            ei_minutes_record = {
                "status": "success",
                **minutes_variant_assessment(
                    {"ei_daily": ei_adapter},
                    day_1115,
                    index_2026,
                    pace,
                    heads=heads,
                    weights_not_applicable_reason=(
                        "single-arm EI diagnostic: ten-arm ensemble weights/members "
                        "not applicable (nine members absent)"
                    ),
                ),
            }
        except Exception as exc:
            ei_minutes_record = {"status": "failure", "reason": f"{type(exc).__name__}: {exc}"}
        cold_wall = time.perf_counter() - started
        del adapters, ei_adapter

    live_rows = build_live_inventory(
        inventory,
        coverage,
        measurements,
        ei_live_config_id=equivalence["refresh_config_id"],
    )

    delivery_record: dict[str, Any] = {"status": "skipped"}
    seal_seconds: float | None = None
    if not skip_delivery:
        from tempfile import TemporaryDirectory

        with TemporaryDirectory(prefix="bil-638-delivery-") as tmp:
            delivery_record = synthetic_delivery_battery(Path(tmp) / "witness")
        seal_seconds = float(delivery_record["wall_seconds_total_battery"])

    budgets = budget_assessment(
        cold_refresh_seconds=cold_wall,
        seal_seconds=seal_seconds,
        peak_rss_mib_value=peak_rss_mib(),
    )
    verdicts = readiness_verdicts(
        live_rows,
        attempts,
        equivalence,
        budgets,
        grader_pass=(grader_record.get("status") == "pass"),
    )
    # Strip bulky raw margins from attempts kept in evidence? Keep records (bounded days).
    return {
        "version": VERSION,
        "issue": ISSUE,
        "label": EVIDENCE_LABEL,
        "freeze_sha256": freeze_sha256,
        "report_sha256": report_sha256,
        "pace": EXPECTED_PACE,
        "ei_equivalence": equivalence,
        "ei_single_day_2026_11_15": ei_day_record,
        "live_inventory": live_rows,
        "attempts": attempts,
        "minutes_variant_historical_2025": minutes_record,
        "minutes_variant_ei_2026": ei_minutes_record,
        "independent_grader_historical_2025": {
            k: v for k, v in grader_record.items() if k != "per_arm"
        }
        | {
            "per_arm_summary": {
                arm: {
                    "max_abs_diff_vs_writer": row.get("max_abs_diff_vs_writer"),
                    "input_id_mismatches": row.get("input_id_mismatches"),
                }
                for arm, row in (grader_record.get("per_arm") or {}).items()
            }
        },
        "timing_battery": {
            "cold_archive_load_to_attempt_batch_seconds": cold_wall,
            "delivery_battery": delivery_record,
            "budgets": budgets,
            "note": "cold timing starts at CLI main entry (excludes interpreter/import); "
            "archived load is not a live producer refit; delivery wall includes multiple "
            "grading passes over the 15-game synthetic slate (conservative seal proxy)",
        },
        "readiness_verdicts": verdicts,
        "overall": overall_verdict(verdicts),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="evidence JSON (must not exist; outside the repository)",
    )
    parser.add_argument(
        "--skip-rehearsal", action="store_true", help="inventory + EI equivalence only"
    )
    parser.add_argument(
        "--skip-delivery", action="store_true", help="skip the #540 synthetic battery"
    )
    args = parser.parse_args(argv)
    output = args.output.resolve()
    if output.exists():
        raise ValueError(f"Refusing to overwrite existing evidence: {output}")
    if any(output.is_relative_to(root) for root in _output_repo_roots(output)):
        raise ValueError(f"Evidence output must be outside the repository: {output}")
    payload = _build_real_evidence(
        args.data.resolve(), skip_rehearsal=args.skip_rehearsal, skip_delivery=args.skip_delivery
    )
    _ = copy.deepcopy(payload)  # ensure JSON-shaped deep copy is possible; raises on cycles
    written = write_evidence(payload, output)
    verified = read_evidence(written)
    print(
        json.dumps(
            {
                "output": str(written),
                "evidence_sha256": verified["evidence_sha256"],
                "ei_verdict": verified["ei_equivalence"]["verdict"],
                "overall": verified["overall"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
