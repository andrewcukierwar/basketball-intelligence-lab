"""Lean-set live qualification for M12 v2 (#679, parent #668).

Additive extension of the #541/#638 qualification machinery to the lean
control set ``{ei_daily, darko_dpm, epm_v2}`` produced daily for 2026-27 by
the Live 1-3 producers (#675 EI, #676 darko, #677 EPM v2; #678 sealer for the
matched-minutes vector). ``m12_qualify`` and ``m12_live_qualification`` are
imported, never modified; the ten-arm frozen pins and readiness constants are
untouched, and no lean digest below aliases a frozen ten-arm hash (in
particular ``b3cf2c9c...`` is the shared M9.6 *archive-file* hash, never an
EI or darko lean identity).

Per arm and origin date this module

1. loads the producer's per-origin output through ``checked_snapshot`` under
   the arm's registered lean identity (``LEAN_IDENTITIES``, fail closed on
   any unknown digest or manifest/parquet disagreement);
2. forecasts the date's scheduled games through the frozen M11 projected
   heads exactly as #638 did (``game_raw(view="projected")`` + ``calibrate``),
   plus the matched-minutes supplied-vector variant fed by the #678 sealed
   #170 candidate minutes (consumed-parameter digests as in #638; bench
   minutes proof via #638's ``minutes_variant_assessment``);
3. independently replays each arm's projected game forecasts from the raw
   snapshot files (fresh CSV/Parquet reads, own arithmetic) and requires
   exact agreement;
4. records a readiness verdict per arm-date
   (``qualified`` / ``conditionally_ready`` / ``blocked_*``) with reasons and
   conditions, wall time and process peak RSS.

Games come from the pinned remaining-schedule denominator snapshot (file
SHA-256 verified against ``pin.json`` when supplied); projected minutes use
the strictly-earlier box-index path shared with #541 (2025 logs plus the
#675 live-feed crosswalk logs for 2026). Evidence JSON is digest-sealed,
exclusive-create, and written outside the repository.
"""

from __future__ import annotations

import argparse
import csv
import json
import resource
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file
from bil.evaluation.m11 import calibrate, game_raw
from bil.evaluation.m11_ratings import (
    DailyRatings,
    RatingAdapter,
    canonical_parquet,
    checked_snapshot,
)
from bil.evaluation.m12_live_qualification import (
    apply_frozen_heads,
    compare_consumed_digests,
    minutes_variant_assessment,
    supplied_game_raw,
)
from bil.evaluation.m12_qualify import (
    EI_REFRESH_CONFIG_ID_PIN,
    common_projected_minutes,
    ei_refresh_adapter,
    frozen_heads_intercepts,
    require_config_hash,
    verified_frozen_inputs,
)
from bil.evaluation.m12_reference import EXPECTED_PACE, records_digest
from bil.evaluation.rfc3161_receipts import ReceiptError, verify_sealed_receipt
from bil.features.box_build import load_appearances
from bil.models.availability_minutes import VERSION as SEALED_MINUTES_VERSION
from bil.models.epm.v2_validate import load_heads, with_heads
from bil.models.spm_build import read_json
from bil.models.team_outcomes import BoxIndex, Game

FloatArray = NDArray[np.float64]

VERSION = "m12-lean-qualification-v1"
ISSUE = 679
LEAN_ARMS: tuple[str, ...] = ("ei_daily", "darko_dpm", "epm_v2")
SEASON = 2026
BUDGET_SECONDS = 240.0
BUDGET_RSS_MIB = 4096.0
EVIDENCE_CLASS = (
    "Experimental development evidence. Real 2026-27 producer outputs and the "
    "pinned schedule denominator; December origins are retrospective "
    "rehearsals on captured feeds, not genuine pre-tip enrollment receipts. "
    "Lean identities only; no ten-arm equivalence is claimed."
)

DARKO_LEAN_DIGEST = "7771916d610484f6072a10682428d8303f18714343729fc3e34e5958aa5469b1"
# SHA-256 of src/bil/models/darko/live_2027.py (unchanged by #697; the darko
# producer is NOT edited, so its registered digest above does not change). Used
# only for the runtime-archive provenance fallback in ``darko_lean_adapter``.
DARKO_MODULE_SHA256 = "3be363fbc42ba67ee63c7ebddf2228e9948e444c42098e5144e6da8b3103f5bb"
EPM_LEAN_DIGEST = "20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48"
# SHA-256 of src/bil/models/epm/v2_live_2027.py after the #697 changes
# (mandatory schedule pin + producer tree state; ADR-0081), embedded in the
# producer's method payload (hence committed by the method digest above;
# recomputation verified against the published v4 manifests). Supersedes the
# #677 calendar-fix digest 17443834... / module b94c4e75... for the 2026-27 trial.
EPM_MODULE_SHA256 = "6ee20f96a1354dd3a4b484e7571dfbd15d4911ddde73ce7cd521a89afc016701"
FROZEN_ARCHIVE_HASH = "b3cf2c9c3ff540d9ba0dbe3ea831dbeaf65aaed37132fdc13d856fa0c0829d65"


@dataclass(frozen=True)
class LeanIdentity:
    arm: str
    digest: str
    identity_source: str
    producer_module: str
    module_sha256: str | None = None

    def record(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "lean_digest": self.digest,
            "identity_source": self.identity_source,
            "producer_module": self.producer_module,
            "producer_module_sha256": self.module_sha256,
            "aliases_frozen_pin": self.digest == FROZEN_ARCHIVE_HASH,
        }


LEAN_IDENTITIES: dict[str, LeanIdentity] = {
    "ei_daily": LeanIdentity(
        "ei_daily",
        EI_REFRESH_CONFIG_ID_PIN,
        "ADR-0079 lean-set registration of the EI refresh config identity "
        "(digest of refresh manifest config+parents+version; #675).",
        "bil.models.ei_2027_live",
    ),
    "darko_dpm": LeanIdentity(
        "darko_dpm",
        DARKO_LEAN_DIGEST,
        "darko-live-2027 config digest over the frozen M9.6 box fit, Kalman "
        "params, temporal config and ridges (#676); stable across feed rebuilds.",
        "bil.models.darko.live_2027",
        module_sha256=DARKO_MODULE_SHA256,
    ),
    "epm_v2": LeanIdentity(
        "epm_v2",
        EPM_LEAN_DIGEST,
        "Stable method digest (canonical config_hash) of the #697 "
        "mandatory-pin producer (ADR-0081); identical across origins/rebuilds "
        "and committing to the producer module SHA-256, per-origin inputs "
        "carried separately as input_digest. Read from the published "
        "epm-v2-live-v4 manifests (2026-11-15/11-30/12-10/12-14/12-15 all agree).",
        "bil.models.epm.v2_live_2027",
        module_sha256=EPM_MODULE_SHA256,
    ),
}


def lean_identity(arm: str) -> LeanIdentity:
    identity = LEAN_IDENTITIES.get(arm)
    if identity is None:
        raise ValueError(f"{arm}: not a lean-set arm (registered: {sorted(LEAN_IDENTITIES)})")
    return identity


def require_lean_digest(arm: str, actual: str, source: str) -> None:
    """Fail closed on any digest outside the registered lean identity table."""
    expected = lean_identity(arm).digest
    if actual != expected:
        raise ValueError(
            f"{arm}: unknown lean identity digest from {source}: "
            f"actual={actual} registered={expected}"
        )


def peak_rss_mib() -> float:
    """Process-cumulative peak RSS (self+children rusage), the #638 pattern."""
    peak = sum(
        resource.getrusage(kind).ru_maxrss
        for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )
    return peak / (1024**2 if sys.platform == "darwin" else 1024)


def _iso_day(day: date) -> str:
    return day.isoformat()


def _manifest(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"missing producer manifest: {path}")
    return dict(read_json(path))


def _check_manifest_fields(
    arm: str, manifest: Mapping[str, Any], *, day: date, source: str
) -> None:
    for key, expected in (
        ("model_id", arm),
        ("as_of_date", _iso_day(day)),
        ("season", SEASON),
        ("clock_type", "pregame"),
    ):
        actual = manifest.get(key)
        if actual != expected:
            raise ValueError(
                f"{arm}: producer manifest {key}={actual!r} != {expected!r} ({source})"
            )


def _qualifier_runtime_root() -> Path:
    """Repo/runtime root this qualifier module runs from (``parents[3]`` of this file)."""
    return Path(__file__).resolve().parents[3]


def _runtime_revision(runtime_root: Path | None = None) -> str | None:
    """REVISION text of the qualifier runtime (``None`` outside an archive runtime)."""
    base = _qualifier_runtime_root() if runtime_root is None else runtime_root
    path = base / "REVISION"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    return text.splitlines()[0].strip() if text else None


def _darko_module_path() -> Path:
    return Path(__file__).resolve().parents[1] / "models" / "darko" / "live_2027.py"


def _runtime_archive_basis(
    manifest_git: Any,
    manifest_module_sha256: Any,
    runtime_root: Path | None = None,
) -> dict[str, Any] | None:
    """Qualify a darko ``clean=false`` manifest as runtime-archive provenance (#697).

    Darko's producer (unchanged; digest ``7771916d...``) records
    ``{"head": None, "clean": False}`` when run from the pinned git-archive
    runtime, which has no ``.git``. Accept that shape as provenance-ok ONLY
    when all of the following hold, and record the basis explicitly:

    - the manifest git block is ``clean=false`` with no recorded head/commit
      (i.e. false only because no ``.git`` existed at the producer runtime —
      a dirty real git tree records a head and still flags);
    - a ``REVISION`` file is present in the runtime the qualifier runs from
      and that runtime has no ``.git`` (a git-archive snapshot, clean by
      construction);
    - darko's recorded module SHA-256 (manifest ``module_sha256`` when
      present, else the module file in this runtime) matches the registered
      ``DARKO_MODULE_SHA256``.
    """
    if not isinstance(manifest_git, Mapping):
        return None
    if manifest_git.get("clean") is not False:
        return None
    head = manifest_git.get("head", manifest_git.get("commit"))
    if head is not None:
        return None
    base = _qualifier_runtime_root() if runtime_root is None else runtime_root
    if (base / ".git").exists():
        return None
    revision_path = base / "REVISION"
    if not revision_path.is_file():
        return None
    revision = revision_path.read_text(encoding="utf-8").strip()
    revision = revision.splitlines()[0].strip() if revision else ""
    if not revision:
        return None
    module_path = _darko_module_path()
    if runtime_root is not None:
        override = runtime_root / "src" / "bil" / "models" / "darko" / "live_2027.py"
        if override.is_file():
            module_path = override
    if not module_path.is_file():
        return None
    computed = sha256_file(module_path)
    if computed != DARKO_MODULE_SHA256:
        return None
    if manifest_module_sha256 is not None and manifest_module_sha256 != DARKO_MODULE_SHA256:
        return None
    return {
        "source": "runtime-archive",
        "revision": revision,
        "basis": (
            "darko manifest git clean=false with head=None (no .git at producer "
            "runtime); qualifier runtime has REVISION and no .git (git-archive "
            "snapshot, clean by construction); darko module SHA-256 matches the "
            "registered pin"
        ),
        "darko_module_sha256": computed,
        "registered_darko_module_sha256": DARKO_MODULE_SHA256,
        "manifest_module_sha256": manifest_module_sha256,
    }


# --- producer adapters (fail closed on unknown digests) -------------------------------------------


def resolve_ei_origin_dirs(root: Path, day: date) -> list[Path]:
    """The single #675 EI artifact dir for ``day`` under ``root/<day>/<day>/<artifact>/``."""
    pattern_root = root / _iso_day(day) / _iso_day(day)
    found = sorted(path.parent for path in pattern_root.glob("*/ratings.csv"))
    if len(found) != 1:
        raise FileNotFoundError(
            f"ei_daily: missing producer origin for {_iso_day(day)} under {pattern_root} "
            f"(found {len(found)} ratings.csv)"
        )
    return found


def ei_producer_manifest(root: Path, day: date) -> dict[str, Any]:
    """Adjacent #675 producer manifest (provenance class), when published."""
    path = root / _iso_day(day) / "producer_manifest.json"
    if not path.is_file():
        return {}
    return dict(read_json(path))


def ei_lean_adapter(
    root: Path,
    day: date,
    *,
    expected_config_id: str | None = None,
    synthetic_pin_ok: bool = False,
) -> tuple[DailyRatings, list[dict[str, Any]]]:
    """EI snapshot for one origin through the #541 fail-closed refresh adapter.

    The expected identity defaults to the registered lean pin (ADR-0079,
    ``EI_REFRESH_CONFIG_ID_PIN``). Injecting a different pin is refused
    unless ``synthetic_pin_ok`` is set explicitly (synthetic tests only);
    the production dispatch and CLI never inject (review NB2).
    """
    identity = lean_identity("ei_daily")
    if (
        expected_config_id is not None
        and expected_config_id != identity.digest
        and not synthetic_pin_ok
    ):
        raise ValueError(
            "ei_daily: unknown lean identity digest injected via expected_config_id: "
            f"{expected_config_id} (registered {identity.digest}); "
            "pass synthetic_pin_ok=True only for synthetic fixtures"
        )
    expected = identity.digest if expected_config_id is None else expected_config_id
    dirs = resolve_ei_origin_dirs(root, day)
    adapter, provenance = ei_refresh_adapter(dirs, expected_config_id=expected)
    require_config_hash("ei_daily", adapter.config_hash, expected)
    if not synthetic_pin_ok:
        require_lean_digest("ei_daily", adapter.config_hash, "ei_refresh_adapter deriving")
    extra = ei_producer_manifest(root, day)
    if extra:
        for entry in provenance:
            entry["producer_receipt_class"] = extra.get("receipt_class")
            entry["producer_capture_before_cutoff"] = extra.get("capture_before_cutoff")
            entry["producer_manifest_sha256"] = sha256_file(
                root / _iso_day(day) / "producer_manifest.json"
            )
    return adapter, provenance


def darko_lean_adapter(
    root: Path, day: date, *, runtime_root: Path | None = None
) -> tuple[DailyRatings, list[dict[str, Any]]]:
    """darko_dpm snapshot for one origin from the canonical parquet (#676 contract).

    ``runtime_root`` overrides the qualifier-runtime root used only for the
    #697 runtime-archive provenance fallback (tests); production derives it
    from this module's own location.
    """
    identity = lean_identity("darko_dpm")
    origin_dir = root / _iso_day(day)
    manifest = _manifest(origin_dir / "manifest.json")
    _check_manifest_fields("darko_dpm", manifest, day=day, source=str(origin_dir))
    if not isinstance(manifest.get("config_hash"), str):
        raise ValueError(f"darko_dpm: producer manifest lacks config_hash ({origin_dir})")
    require_lean_digest("darko_dpm", str(manifest["config_hash"]), f"{origin_dir}/manifest.json")
    recorded_module_sha = manifest.get("module_sha256")
    if recorded_module_sha is not None and recorded_module_sha != identity.module_sha256:
        raise ValueError(
            f"darko_dpm: unknown lean identity (producer module sha256) from "
            f"{origin_dir}/manifest.json: actual={recorded_module_sha} "
            f"registered={identity.module_sha256}"
        )
    parquet = origin_dir / "ratings.parquet"
    if not parquet.is_file():
        raise FileNotFoundError(f"darko_dpm: missing producer parquet: {parquet}")
    adapter = canonical_parquet("darko_dpm", identity.digest, parquet)
    snapshot = checked_snapshot(adapter, SEASON, day)
    players = manifest.get("players")
    if not isinstance(players, int) or isinstance(players, bool):
        raise ValueError(f"darko_dpm: producer manifest lacks integer players count ({origin_dir})")
    if players != len(snapshot.player_id):
        raise ValueError(
            f"darko_dpm: manifest players={players} != parquet rows {len(snapshot.player_id)}"
        )
    provenance = [
        {
            "origin_dir": str(origin_dir),
            "ratings_parquet": str(parquet),
            "ratings_sha256": sha256_file(parquet),
            "manifest_sha256": sha256_file(origin_dir / "manifest.json"),
            "config_hash": identity.digest,
            "version": manifest.get("version"),
            "git": manifest.get("git"),
            "module_sha256": recorded_module_sha,
            "registered_module_sha256": identity.module_sha256,
            # #697: runtime-archive provenance basis, recorded explicitly when
            # the darko manifest's clean=false is only the no-.git archive
            # shape; otherwise None and a dirty tree still flags.
            "runtime_archive_provenance": _runtime_archive_basis(
                manifest.get("git"), recorded_module_sha, runtime_root
            ),
            "fit_through": manifest.get("fit_through"),
            "players": len(snapshot.player_id),
        }
    ]
    return adapter, provenance


def epm_lean_adapter(root: Path, day: date) -> tuple[DailyRatings, list[dict[str, Any]]]:
    """epm_v2 snapshot for one origin: canonical parquet + native heads (#677 contract).

    Fails closed unless the manifest ``method_digest`` equals the parquet
    ``config_hash`` equals the registered stable lean digest, and both
    output files match their manifest SHA-256 pins. Per-rebuild digests
    (epm-v2-live-v1) are therefore rejected as unknown lean identities.
    """
    identity = lean_identity("epm_v2")
    origin_dir = root / _iso_day(day)
    manifest = _manifest(origin_dir / "manifest.json")
    _check_manifest_fields("epm_v2", manifest, day=day, source=str(origin_dir))
    method_digest = manifest.get("method_digest")
    if not isinstance(method_digest, str) or not method_digest:
        raise ValueError(
            f"epm_v2: producer manifest lacks a stable method_digest ({origin_dir}); "
            "pre-fix rebuild-specific outputs are not lean identities"
        )
    require_lean_digest("epm_v2", method_digest, f"{origin_dir}/manifest.json method_digest")
    recorded_module_sha = manifest.get("module_sha256")
    if recorded_module_sha is not None and recorded_module_sha != identity.module_sha256:
        raise ValueError(
            f"epm_v2: unknown lean identity (producer module sha256) from "
            f"{origin_dir}/manifest.json: actual={recorded_module_sha} "
            f"registered={identity.module_sha256}"
        )
    if manifest.get("config_hash") != method_digest:
        raise ValueError(
            f"epm_v2: manifest config_hash {manifest.get('config_hash')!r} != "
            f"method_digest {method_digest!r} ({origin_dir})"
        )
    files = manifest.get("files")
    if not isinstance(files, Mapping):
        raise ValueError(f"epm_v2: producer manifest lacks files pins ({origin_dir})")
    parquet = origin_dir / "epm_v2.parquet"
    heads_path = origin_dir / "heads.parquet"
    for name, path in (("epm_v2.parquet", parquet), ("heads.parquet", heads_path)):
        if not path.is_file():
            raise FileNotFoundError(f"epm_v2: missing producer file: {path}")
        pinned = files.get(name)
        if not isinstance(pinned, str) or not pinned:
            raise ValueError(f"epm_v2: manifest lacks files pin for {name} ({origin_dir})")
        actual = sha256_file(path)
        if actual != pinned:
            raise ValueError(f"epm_v2: {path} sha256 {actual} != manifest pin {pinned}")
    adapter = canonical_parquet("epm_v2", identity.digest, parquet)
    adapter = with_heads(adapter, load_heads(heads_path))
    snapshot = checked_snapshot(adapter, SEASON, day)
    players = manifest.get("players")
    if players is not None and int(players) != len(snapshot.player_id):
        raise ValueError(
            f"epm_v2: manifest players={players} != parquet rows {len(snapshot.player_id)}"
        )
    provenance = [
        {
            "origin_dir": str(origin_dir),
            "ratings_parquet": str(parquet),
            "ratings_sha256": sha256_file(parquet),
            "heads_parquet": str(heads_path),
            "heads_sha256": sha256_file(heads_path),
            "manifest_sha256": sha256_file(origin_dir / "manifest.json"),
            "config_hash": identity.digest,
            "input_digest_sha256": manifest.get("input_digest_sha256"),
            "version": manifest.get("version"),
            "fit_through": manifest.get("fit_through"),
            "players": len(snapshot.player_id),
            # Tree-state / fit provenance, copied when the producer records
            # it (#697 producer records git {commit,clean,source} + module
            # sha; a runtime-archive source with clean=true is accepted as
            # clean provenance by _provenance_conditions, an absent record
            # is surfaced there, never silently treated as clean).
            "git": manifest.get("git"),
            "producer_tree_state": manifest.get("producer_tree_state", manifest.get("git")),
            "module_sha256": recorded_module_sha,
            "registered_module_sha256": identity.module_sha256,
            "scored_rows": manifest.get("scored_rows"),
            "staleness_days": manifest.get("staleness_days"),
            "feed_max_date": manifest.get("feed_max_date"),
            "scheduled_games": manifest.get("scheduled_games"),
        }
    ]
    return adapter, provenance


def lean_adapter_for_date(
    arm: str, roots: Mapping[str, Path], day: date, *, runtime_root: Path | None = None
) -> tuple[DailyRatings, list[dict[str, Any]]]:
    """Dispatch to the arm's producer adapter for one origin date."""
    root = roots[arm]
    if arm == "ei_daily":
        return ei_lean_adapter(root, day)
    if arm == "darko_dpm":
        return darko_lean_adapter(root, day, runtime_root=runtime_root)
    if arm == "epm_v2":
        return epm_lean_adapter(root, day)
    raise ValueError(f"{arm}: not a lean-set arm")


# --- games and box index -------------------------------------------------------------------------


def load_schedule_games(
    schedule_path: Path, day: date, *, pin_path: Path | None = None
) -> tuple[Game, ...]:
    """Regular-season games on ``day`` from the pinned schedule denominator.

    When ``pin_path`` (``schedule-denominator-v1`` ``pin.json``) is supplied,
    the schedule file SHA-256 must match its ``files`` pin (fail closed).
    """
    if pin_path is not None:
        pin = _manifest(pin_path)
        files = pin.get("files")
        pinned = files.get("schedule.parquet") if isinstance(files, Mapping) else None
        if not isinstance(pinned, str) or not pinned:
            raise ValueError(f"{pin_path}: pin lacks files.schedule.parquet")
        actual = sha256_file(schedule_path)
        if actual != pinned:
            raise ValueError(f"schedule sha256 {actual} != denominator pin {pinned}")
    import duckdb

    season = day.year if day.month >= 7 else day.year - 1
    with duckdb.connect() as connection:
        rows = connection.execute(
            "SELECT game_id, home_team_id, away_team_id FROM read_parquet(?) "
            "WHERE game_date = ? AND left(game_id, 3) = '002' ORDER BY game_id",
            [str(schedule_path), day],
        ).fetchall()
    games: list[Game] = []
    seen: set[str] = set()
    for game_id, home, away in rows:
        game_id, home, away = str(game_id), str(home), str(away)
        if game_id in seen or home == away or not home or not away:
            raise ValueError(f"{game_id}: malformed schedule row home={home!r} away={away!r}")
        seen.add(game_id)
        games.append(Game(game_id, season, day, False, home, away, (home, away), None))
    return tuple(games)


def load_schedule_tips(schedule_path: Path, day: date) -> dict[str, datetime]:
    """Scheduled tip datetimes (tz-aware) per game_id for ``day``, for origin binding."""
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            "SELECT game_id, start_time FROM read_parquet(?) "
            "WHERE game_date = ? AND left(game_id, 3) = '002'",
            [str(schedule_path), day],
        ).fetchall()
    tips: dict[str, datetime] = {}
    for game_id, start_time in rows:
        if not isinstance(start_time, datetime) or start_time.utcoffset() is None:
            raise ValueError(f"{game_id}: schedule start_time is not timezone-aware")
        tips[str(game_id)] = start_time
    return tips


def build_box_index(raw_root: Path, crosswalk_dir: Path) -> tuple[BoxIndex, dict[str, int]]:
    """Strictly-earlier minutes index: 2025 logs + 2026 live-feed crosswalk logs.

    The 2025 snapshot path is the one the frozen darko validation helper
    loads for season 2025; the 2026 logs come from the #675 crosswalk dir.
    ``project_minutes`` only ever reads appearances strictly before the
    game day, so later appearances in the index cannot leak into a forecast.
    """
    import duckdb

    logs_2025_dir = raw_root / "2025-26" / "issue-133-r3-v1"
    with duckdb.connect() as connection:
        logs_2025, _ = load_appearances(connection, logs_2025_dir, season_start_year=2025)
        logs_2026, _ = load_appearances(connection, crosswalk_dir, season_start_year=2026)
    counts = {"appearances_2025": len(logs_2025), "appearances_2026": len(logs_2026)}
    return BoxIndex.build({2025: logs_2025, 2026: logs_2026}), counts


# --- independent replay from raw snapshot files ----------------------------------------------------
# Second code path: fresh CSV/Parquet reads and own arithmetic, mirroring the
# writer's float operation order (``value / 48 * rating``, sequential sums in
# minutes-dict order, ``(home - away) * pace / 100.0``) so agreement is exact.


def _replay_ei_totals(root: Path, day: date) -> tuple[dict[int, float], float]:
    dirs = resolve_ei_origin_dirs(root, day)
    totals: dict[int, float] = {}
    cold_o: set[float] = set()
    cold_d: set[float] = set()
    for origin_dir in dirs:
        with (origin_dir / "ratings.csv").open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                if row["as_of"] != _iso_day(day):
                    continue
                totals[int(row["player_id"])] = float(row["rating_offense"]) + float(
                    row["rating_defense"]
                )
                cold_o.add(float(row["cold_offense"]))
                cold_d.add(float(row["cold_defense"]))
    if not totals or len(cold_o) != 1 or len(cold_d) != 1:
        raise ValueError(f"ei_daily replay: no unambiguous ratings for {_iso_day(day)}")
    if list(totals) != sorted(totals):
        totals = dict(sorted(totals.items()))
    return totals, cold_o.pop() + cold_d.pop()


def _parquet_totals(path: Path, day: date, table: str) -> tuple[dict[int, float], float]:
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            "SELECT player_id, o_impact, d_impact FROM read_parquet(?) "
            "WHERE as_of_date = ? ORDER BY player_id",
            [str(path), day],
        ).fetchall()
    totals = {int(pid): float(o) + float(d) for pid, o, d in rows}
    if not totals:
        raise ValueError(f"replay: no ratings in {path} for {_iso_day(day)}")
    return totals, 0.0 if table == "darko_dpm" else _replay_epm_cold(path.parent, day)


def _replay_epm_cold(origin_dir: Path, day: date) -> float:
    import duckdb

    with duckdb.connect() as connection:
        rows = connection.execute(
            "SELECT DISTINCT cold_o, cold_d FROM read_parquet(?) WHERE as_of_date = ?",
            [str(origin_dir / "heads.parquet"), day],
        ).fetchall()
    if len(rows) != 1:
        raise ValueError(f"epm_v2 replay: ambiguous cold pair for {_iso_day(day)}: {rows}")
    cold_o, cold_d = rows[0]
    return float(cold_o) + float(cold_d)


def replay_raw_margins(
    arm: str,
    roots: Mapping[str, Path],
    day: date,
    games: Sequence[Game],
    pace: float,
    minutes_by_game_team: Mapping[tuple[str, str], Mapping[int, float]],
) -> list[float]:
    """Recompute projected raw margins from the raw producer files only."""
    root = roots[arm]
    if arm == "ei_daily":
        totals_by_player, cold_total = _replay_ei_totals(root, day)
    elif arm == "darko_dpm":
        totals_by_player, cold_total = _parquet_totals(
            root / _iso_day(day) / "ratings.parquet", day, arm
        )
    elif arm == "epm_v2":
        totals_by_player, cold_total = _parquet_totals(
            root / _iso_day(day) / "epm_v2.parquet", day, arm
        )
    else:
        raise ValueError(f"{arm}: not a lean-set arm")
    derived: list[float] = []
    for game in games:
        assert game.home is not None and game.away is not None
        team_totals: list[float] = []
        for team in (game.home, game.away):
            minutes = minutes_by_game_team[game.game_id, team]
            net = 0.0
            for player, value in minutes.items():
                rating = totals_by_player.get(int(player), cold_total)
                net += value / 48 * rating
            team_totals.append(net)
        derived.append((team_totals[0] - team_totals[1]) * pace / 100.0)
    return derived


# --- sealed (#678) matched-minutes vectors ----------------------------------------------------------


@dataclass(frozen=True)
class SealedMinutes:
    minutes: dict[tuple[str, str], dict[int, float]]
    provenance: tuple[dict[str, Any], ...]
    missing: tuple[dict[str, Any], ...]


def _parse_sealed_payload(
    payload: Mapping[str, Any], path: Path
) -> tuple[dict[str, Any], dict[str, datetime]]:
    if payload.get("version") != SEALED_MINUTES_VERSION:
        raise ValueError(f"{path}: sealed minutes version {payload.get('version')!r}")
    stamps: dict[str, datetime] = {}
    for key in ("origin", "generated_at", "frozen_at"):
        raw = payload.get(key)
        if not isinstance(raw, str):
            raise ValueError(f"{path}: sealed forecast lacks {key}")
        stamp = datetime.fromisoformat(raw)
        if stamp.utcoffset() is None:
            raise ValueError(f"{path}: sealed forecast {key} is timezone-naive")
        stamps[key] = stamp
    if not (
        stamps["origin"]
        <= stamps["generated_at"]
        <= stamps["frozen_at"]
        <= stamps["origin"] + timedelta(minutes=5)
    ):
        raise ValueError(
            f"{path}: sealed forecast outside the registered origin..origin+5min window"
        )
    return {
        "game_id": str(payload.get("game_id")),
        "origin": stamps["origin"].isoformat(),
        "generated_at": stamps["generated_at"].isoformat(),
        "frozen_at": stamps["frozen_at"].isoformat(),
        "payload_sha256": sha256_file(path),
    }, stamps


def _funnel_pin_status(root: Path, day: date, game_id: str, payload_sha256: str) -> str:
    """Compare the payload digest to the #678 funnel pin for this game, when present."""
    funnel_path = root / _iso_day(day) / "funnel.json"
    if not funnel_path.is_file():
        return "funnel_absent"
    funnel: dict[str, Any] = dict(read_json(funnel_path))
    games = funnel.get("games")
    entry = games.get(game_id) if isinstance(games, Mapping) else None
    if not isinstance(entry, Mapping):
        return "funnel_unpinned"
    pinned = entry.get("forecast_sha256")
    if pinned is None:
        return "funnel_unpinned"
    if pinned != payload_sha256:
        raise ValueError(
            f"{funnel_path}: funnel forecast_sha256 {pinned} != payload sha256 {payload_sha256}"
        )
    return "funnel_pin_verified"


def _seal_verification_status(
    sealed_dir: Path, payload_sha256: str, frozen_at: datetime
) -> tuple[str, str | None, str | None]:
    """Verify #678 seal artifacts for one forecast dir.

    Returns ``verified_receipt`` only when the sidecar pin matches the
    recomputed payload SHA-256, the RFC 3161 chain verifies offline
    (``verify_sealed_receipt``), and the signed time lies in
    ``[frozen_at, frozen_at + 24h]`` (the #678 ``verify`` window). Unsigned
    dirs (``--no-timestamp`` replays) yield ``unverified_replay_no_receipt``;
    partial or mismatched artifacts raise (per-game malformed, review B1).
    """
    sidecar = sealed_dir / "receipt.json"
    token = sealed_dir / "forecast.tsr"
    if not sidecar.exists() and not token.exists():
        return "unverified_replay_no_receipt", None, None
    if sidecar.exists() != token.exists():
        raise ValueError(f"{sealed_dir}: partial receipt artifacts (receipt/token mismatch)")
    receipt: dict[str, Any] = dict(read_json(sidecar))
    if receipt.get("payload_sha256") != payload_sha256:
        raise ValueError(
            f"{sidecar}: receipt payload_sha256 {receipt.get('payload_sha256')!r} "
            f"!= recomputed {payload_sha256}"
        )
    try:
        signed_at, tsa_id = verify_sealed_receipt(sealed_dir)
    except (ReceiptError, OSError) as error:
        raise ValueError(f"{sealed_dir}: RFC3161 receipt verification failed: {error}") from error
    if not (frozen_at <= signed_at <= frozen_at + timedelta(hours=24)):
        raise ValueError(
            f"{sealed_dir}: receipt signed_at {signed_at.isoformat()} outside "
            f"[frozen_at, frozen_at+24h] (frozen_at={frozen_at.isoformat()})"
        )
    return "verified_receipt", tsa_id, signed_at.isoformat()


def _minutes_slot(raw: Any, path: Path, team: str, label: str) -> dict[int, float]:
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError(f"{path}: sealed {label} minutes missing/empty for {team}")
    slot: dict[int, float] = {}
    for player_text, value in raw.items():
        player = int(player_text)
        amount = float(value)
        if player <= 0 or not np.isfinite(amount) or amount < 0:
            raise ValueError(f"{path}: invalid sealed {label} minutes for {player_text}")
        slot[player] = amount
    total = float(sum(slot.values()))
    if abs(total - 240.0) > 1e-6:
        raise ValueError(f"{path}: sealed {label} minutes for {team} sum {total} != 240")
    return slot


def load_sealed_minutes(
    sealed_roots: Sequence[Path],
    day: date,
    games: Sequence[Game],
    tips: Mapping[str, datetime] | None = None,
) -> SealedMinutes:
    """Candidate minutes vectors from #678 sealed forecasts for ``day``'s games.

    Layout per sealed root is the sealer's ``<root>/<date>/<game_id>/forecast.json``.
    The candidate (availability-adjusted) vector is consumed, as in the #170
    matched scoring. Per game (review B1/B3): the payload SHA-256 is
    recomputed and checked against the funnel pin when present; the RFC 3161
    receipt (sidecar pin + chain + signed window) is verified when present —
    unsigned ``--no-timestamp`` replays are accepted only as labelled
    ``unverified_replay_no_receipt`` (callers must condition on it, never
    mint unconditioned ``qualified``). The payload origin is bound to the
    game day (ET) and, when ``tips`` are supplied, to ``tip - 30min`` exactly.
    Candidate players must be a subset of the sealed baseline players (the
    #170 `_adjust` construction). Any malformation is recorded per game as
    ``sealed_malformed`` in ``missing`` — never raised out of the run.
    """
    minutes: dict[tuple[str, str], dict[int, float]] = {}
    provenance: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for game in games:
        found: Path | None = None
        found_root: Path | None = None
        for root in sealed_roots:
            candidate = root / _iso_day(day) / game.game_id / "forecast.json"
            if candidate.is_file():
                found = candidate
                found_root = root
                break
        if found is None or found_root is None:
            missing.append({"game_id": game.game_id, "reason": "no_sealed_forecast"})
            continue
        try:
            payload: dict[str, Any] = dict(read_json(found))
            record, stamps = _parse_sealed_payload(payload, found)
            if record["game_id"] != game.game_id:
                raise ValueError(f"{found}: sealed game_id {record['game_id']!r} != {game.game_id}")
            origin_et_day = stamps["origin"].astimezone(ZoneInfo("America/New_York")).date()
            if origin_et_day != game.day:
                raise ValueError(
                    f"{found}: sealed origin ET date {origin_et_day} != game day {game.day}"
                )
            if tips is not None and game.game_id in tips:
                expected_origin = tips[game.game_id] - timedelta(minutes=30)
                if stamps["origin"] != expected_origin:
                    raise ValueError(
                        f"{found}: sealed origin {stamps['origin'].isoformat()} != "
                        f"scheduled tip-30min {expected_origin.isoformat()}"
                    )
            record["funnel_pin_status"] = _funnel_pin_status(
                found_root, day, game.game_id, str(record["payload_sha256"])
            )
            status, tsa_id, signed_at = _seal_verification_status(
                found.parent, str(record["payload_sha256"]), stamps["frozen_at"]
            )
            record["verification_status"] = status
            record["receipt_tsa_id"] = tsa_id
            record["receipt_signed_at"] = signed_at
            teams = payload.get("teams")
            if not isinstance(teams, Mapping):
                raise ValueError(f"{found}: sealed forecast lacks teams")
            assert game.home is not None and game.away is not None
            game_slots: dict[tuple[str, str], dict[int, float]] = {}
            for team in (game.home, game.away):
                entry = teams.get(team)
                if not isinstance(entry, Mapping):
                    raise ValueError(f"{found}: sealed forecast lacks team {team}")
                cand_raw = entry.get("candidate")
                if not isinstance(cand_raw, Mapping) or not cand_raw:
                    continue
                cand_slot = _minutes_slot(cand_raw, found, team, "candidate")
                baseline_slot = _minutes_slot(entry.get("baseline"), found, team, "baseline")
                if not set(cand_slot) <= set(baseline_slot):
                    raise ValueError(
                        f"{found}: sealed candidate players outside baseline for {team}"
                    )
                game_slots[game.game_id, team] = cand_slot
                record[f"coverage_{team}"] = entry.get("coverage")
                record[f"minutes_total_{team}"] = float(sum(cand_slot.values()))
            if len(game_slots) != 2:
                missing.append({"game_id": game.game_id, "reason": "empty_sealed_candidate"})
                continue
            minutes.update(game_slots)
        except Exception as exc:  # per-game fail-closed, run continues (B3)
            missing.append(
                {
                    "game_id": game.game_id,
                    "reason": "sealed_malformed",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        record["path"] = str(found)
        provenance.append(record)
    return SealedMinutes(minutes, tuple(provenance), tuple(missing))


def _minutes_digest(minutes: Mapping[tuple[str, str], Mapping[int, float]]) -> str:
    rows = [
        [game_id, team, int(player), float(value)]
        for (game_id, team), slot in sorted(minutes.items())
        for player, value in sorted(slot.items())
    ]
    return records_digest(rows)


def _preprocessing_digest(arm: str, adapter: RatingAdapter, games: Sequence[Game]) -> str:
    rows: list[Any] = []
    for season_day in sorted({(g.season, g.day) for g in games}):
        snap = checked_snapshot(adapter, *season_day)
        rows.append(
            [
                arm,
                season_day[0],
                season_day[1].isoformat(),
                snap.config_hash,
                snap.as_of_date.isoformat(),
                snap.clock_type,
                [float(x) for x in snap.cold],
                snap.game_cold,
                snap.model_id,
            ]
        )
    return records_digest(rows)


def matched_minutes_assessment(
    arm: str,
    adapter: RatingAdapter,
    games: Sequence[Game],
    pace: float,
    head: Mapping[str, float],
    projected_minutes: Mapping[tuple[str, str], Mapping[int, float]],
    sealed: SealedMinutes,
) -> dict[str, Any]:
    """Supplied-vector variant for one arm on the sealed-vector game subset.

    Baseline control = projected minutes through the same supplied path;
    variant = sealed candidate minutes. Both are routed through the frozen
    head via #638's ``apply_frozen_heads`` and their consumed-parameter
    digests compared (heads + snapshot preprocessing verified; no ensemble
    weights apply to per-arm lean forecasts, labelled ``not_checked``).
    """
    subset = tuple(
        game
        for game in games
        if (game.game_id, game.home or "") in sealed.minutes
        and (game.game_id, game.away or "") in sealed.minutes
    )
    if not subset:
        return {"status": "unavailable", "games": [], "reason": "no_sealed_subset"}
    sealed_subset = {
        key: sealed.minutes[key]
        for game in subset
        for key in ((game.game_id, game.home or ""), (game.game_id, game.away or ""))
    }
    projected_subset = {key: dict(projected_minutes[key]) for key in sealed_subset}
    baseline_raw, _ = supplied_game_raw(subset, adapter, pace, projected_subset)
    variant_raw, _ = supplied_game_raw(subset, adapter, pace, sealed_subset)

    def _applied(raws: NDArray[np.float64]) -> dict[str, Any]:
        applied = apply_frozen_heads({arm: [float(x) for x in raws.tolist()]}, heads={arm: head})
        digests = dict(applied["consumed_digests"])
        digests["preprocessing_sha256"] = _preprocessing_digest(arm, adapter, subset)
        applied["consumed_digests"] = digests
        return applied

    baseline_applied = _applied(baseline_raw)
    variant_applied = _applied(variant_raw)
    consumed = compare_consumed_digests(
        baseline_applied["consumed_digests"],
        variant_applied["consumed_digests"],
        heads_applicable=True,
        weights_applicable=False,
        members_applicable=False,
        preprocessing_applicable=True,
        not_applicable_reason="lean per-arm qualification applies no ensemble weights/members",
    )
    return {
        "status": "computed",
        "games": [game.game_id for game in subset],
        "sealed_minutes_digest": _minutes_digest(sealed_subset),
        "projected_minutes_digest": _minutes_digest(projected_subset),
        "baseline_raw_margin": [float(x) for x in baseline_raw.tolist()],
        "variant_raw_margin": [float(x) for x in variant_raw.tolist()],
        "raw_margin_change": [
            float(v - b) for v, b in zip(variant_raw.tolist(), baseline_raw.tolist(), strict=True)
        ],
        "baseline_calibrated_margin": baseline_applied["calibrated_margin"][arm],
        "variant_calibrated_margin": variant_applied["calibrated_margin"][arm],
        "consumed_parameters": consumed,
        "sealed_provenance": [
            record
            for record in sealed.provenance
            if record["game_id"] in {g.game_id for g in subset}
        ],
        "sealed_verification": {
            str(record["game_id"]): record.get("verification_status")
            for record in sealed.provenance
            if record["game_id"] in {g.game_id for g in subset}
        },
    }


# --- per-arm-date qualification ---------------------------------------------------------------------


def _blocker_reason(message: str) -> str:
    lowered = message.lower()
    if "unknown lean identity" in lowered or "config identity drift" in lowered:
        return "blocked_identity_unknown_digest"
    if "config_hash" in lowered and "drift" in lowered:
        return "blocked_identity_unknown_digest"
    # File-pin / count mismatches are identity-integrity failures, not
    # forecast failures (review NB3).
    if "sha256" in lowered or "manifest pin" in lowered or "players=" in lowered:
        return "blocked_identity_unknown_digest"
    if "missing" in lowered or "no such file" in lowered or "not found" in lowered:
        return "blocked_missing_producer"
    if "clock" in lowered or "snapshot" in lowered or "future" in lowered:
        return "blocked_snapshot_clock"
    return "blocked_forecast"


def _status_for(blocker: str | None, conditions: Sequence[str]) -> str:
    if blocker is not None:
        return blocker
    return "conditionally_ready" if conditions else "qualified"


def _provenance_conditions(arm: str, provenance: Sequence[Mapping[str, Any]]) -> list[str]:
    conditions: list[str] = []
    tree_state_recorded = False
    for entry in provenance:
        if entry.get("working_tree_clean") is not None:
            tree_state_recorded = True
        if entry.get("working_tree_clean") is False:
            conditions.append("producer_working_tree_not_clean")
        if entry.get("mode") == "retrospective":
            conditions.append("producer_retrospective_origin")
        receipt_class = entry.get("producer_receipt_class")
        if isinstance(receipt_class, str) and "reconstruction" in receipt_class:
            conditions.append("producer_reconstruction_from_later_bulk_capture")
        git = entry.get("git")
        if not isinstance(git, Mapping):
            # #697: producer may record tree state under producer_tree_state.
            alt = entry.get("producer_tree_state")
            git = alt if isinstance(alt, Mapping) else None
        basis = entry.get("runtime_archive_provenance")
        archive_ok = (
            isinstance(basis, Mapping)
            and basis.get("source") == "runtime-archive"
            and basis.get("registered_darko_module_sha256") == DARKO_MODULE_SHA256
            and basis.get("darko_module_sha256") == DARKO_MODULE_SHA256
        )
        if isinstance(git, Mapping):
            clean = git.get("clean")
            # Require a genuine bool clean flag (review NB2): a forged or
            # empty git mapping is absent evidence, not recorded cleanliness.
            if clean is True or clean is False:
                tree_state_recorded = True
                if git.get("source") == "runtime-archive":
                    # EPM #697 archive shape: clean=true is clean by
                    # construction (git archive of a commit); clean=false
                    # still flags below.
                    if clean is True and git.get("commit"):
                        pass
                    elif clean is False:
                        conditions.append("producer_working_tree_not_clean")
                    else:
                        tree_state_recorded = False
                elif clean is False and not archive_ok:
                    conditions.append("producer_working_tree_not_clean")
                # clean=false with a qualifying runtime-archive basis (darko,
                # recorded explicitly in provenance) is provenance-ok; a
                # dirty real git tree has no basis and still flags.
            elif archive_ok:
                tree_state_recorded = True
        if entry.get("scored_rows") == 0:
            conditions.append("producer_zero_scored_rows")
        staleness = entry.get("staleness_days")
        if isinstance(staleness, int) and staleness > 1:
            conditions.append("producer_feed_stale")
    if provenance and not tree_state_recorded:
        # Absent tree-state evidence is a condition, never silently clean
        # (review B4; pre-#697 producers recorded no git state).
        conditions.append("producer_provenance_absent")
    return sorted(set(conditions))


def forecast_arm(
    adapter: RatingAdapter,
    games: Sequence[Game],
    index: BoxIndex,
    pace: float,
    head: Mapping[str, float],
) -> dict[str, Any]:
    """Projected-view forecast for one arm, mirroring the #541/#638 attempt body."""
    snapshot = checked_snapshot(adapter, games[0].season, games[0].day) if games else None
    raw, cold_share = game_raw(games, index, adapter, pace, view="projected")
    margin, prob = calibrate(raw, head)
    rated_ids = {int(p) for p in snapshot.player_id.tolist()} if snapshot is not None else set()
    minutes = common_projected_minutes(index, games)
    total_minutes = 0.0
    rated_minutes = 0.0
    player_slots = 0
    for team_minutes in minutes.values():
        for player, value in team_minutes.items():
            player_slots += 1
            total_minutes += float(value)
            if player in rated_ids:
                rated_minutes += float(value)
    return {
        "raw_margin": [float(x) for x in raw.tolist()],
        "calibrated_margin": [float(x) for x in margin.tolist()],
        "home_win_prob": [float(x) for x in prob.tolist()],
        "cold_share_by_team_game": [float(x) for x in cold_share],
        "cold_share_mean": float(np.mean(cold_share)) if cold_share else 0.0,
        "minutes_coverage_rated_share": rated_minutes / total_minutes if total_minutes > 0 else 0.0,
        "minutes_players": player_slots,
        "snapshot_as_of_date": snapshot.as_of_date.isoformat() if snapshot else None,
        "freshness_lag_days": (games[0].day - snapshot.as_of_date).days if snapshot else None,
        "players_in_snapshot": len(snapshot.player_id) if snapshot else 0,
        "cold_prior_applied": [float(x) for x in snapshot.cold] if snapshot else None,
        "game_cold_applied": snapshot.game_cold if snapshot else None,
    }


def _proof_gate(
    proof: Mapping[str, Any] | None, arm: str
) -> tuple[str | None, list[str], dict[str, Any] | None]:
    """Gate readiness on the per-date minutes-variant perturbation proof (B2).

    A missing/raised proof or a per-arm supplied-vs-``game_raw`` mismatch
    cannot leave an arm qualified: mismatch blocks (``blocked_forecast``),
    other proof failures downgrade with recorded conditions.
    """
    if proof is None or proof.get("status") == "error":
        return None, ["minutes_variant_proof_unavailable"], None
    per_arm = proof.get("per_arm")
    entry = per_arm.get(arm) if isinstance(per_arm, Mapping) else None
    if not isinstance(entry, Mapping):
        return None, ["minutes_variant_proof_unavailable"], None
    conditions: list[str] = []
    diff = entry.get("baseline_max_abs_diff_vs_game_raw")
    if diff is not None and float(diff) > 1e-9:
        return "blocked_forecast", conditions, dict(entry)
    if not entry.get("perturbed_changed"):
        conditions.append("minutes_variant_proof_not_changed")
    if not entry.get("perturbed_deterministic_rerun"):
        conditions.append("minutes_variant_proof_nondeterministic")
    if proof.get("consumed_parameters_verified_identical") is False:
        conditions.append("minutes_variant_consumed_mismatch")
    return None, conditions, dict(entry)


def qualify_arm_date(
    *,
    arm: str,
    day: date,
    games: Sequence[Game],
    index: BoxIndex,
    pace: float,
    heads: Mapping[str, Mapping[str, float]],
    roots: Mapping[str, Path],
    projected_minutes: Mapping[tuple[str, str], Mapping[int, float]],
    sealed: SealedMinutes,
    adapter_and_provenance: tuple[DailyRatings, list[dict[str, Any]]] | Exception,
    minutes_proof: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """One arm-date readiness record: adapter, forecast, replay, matched variant."""
    started = time.perf_counter()
    identity = lean_identity(arm)
    record: dict[str, Any] = {
        "arm": arm,
        "date": _iso_day(day),
        "identity": identity.record(),
        "games": [game.game_id for game in games],
        "producer_files": [],
        "provenance": [],
        "snapshot": None,
        "projected": None,
        "matched_minutes": None,
        "replay": None,
        "minutes_variant_proof": None,
        "error": None,
    }
    blocker: str | None = None
    conditions: list[str] = []
    adapter: DailyRatings | None = None
    if isinstance(adapter_and_provenance, Exception):
        message = f"{type(adapter_and_provenance).__name__}: {adapter_and_provenance}"
        blocker = _blocker_reason(message)
        record["error"] = message
    else:
        adapter, provenance = adapter_and_provenance
        record["provenance"] = provenance
        record["producer_files"] = [
            {
                key: entry[key]
                for key in ("ratings_parquet", "ratings_sha256", "heads_parquet", "heads_sha256")
                if key in entry
            }
            for entry in provenance
        ]
        conditions.extend(_provenance_conditions(arm, provenance))
        head = heads.get(arm)
        if head is None:
            blocker = "blocked_missing_head"
            record["error"] = f"{arm}: missing frozen projected head"
        elif not games:
            blocker = "blocked_no_games_on_day"
            record["error"] = f"{arm}: no games on {_iso_day(day)}"
        else:
            try:
                record["projected"] = forecast_arm(adapter, games, index, pace, head)
                snapshot = checked_snapshot(adapter, SEASON, day)
                record["snapshot"] = {
                    "as_of_date": snapshot.as_of_date.isoformat(),
                    "season": snapshot.season,
                    "clock_type": snapshot.clock_type,
                    "players": len(snapshot.player_id),
                    "cold": [float(x) for x in snapshot.cold],
                    "game_cold": snapshot.game_cold,
                }
            except Exception as exc:  # recorded, never raised
                message = f"{type(exc).__name__}: {exc}"
                blocker = _blocker_reason(message)
                record["error"] = message
                record["projected"] = None
        if blocker is None and adapter is not None and head is not None and games:
            assert record["projected"] is not None
            writer_raw = [float(x) for x in record["projected"]["raw_margin"]]
            try:
                derived = replay_raw_margins(arm, roots, day, games, pace, projected_minutes)
                max_diff = (
                    max((abs(a - b) for a, b in zip(derived, writer_raw, strict=True)), default=0.0)
                    if len(derived) == len(writer_raw)
                    else None
                )
                exact = derived == writer_raw
                record["replay"] = {
                    "status": "pass" if exact else "fail",
                    "exact": exact,
                    "max_abs_diff": max_diff,
                    "derived_raw_margin": derived,
                }
                if not exact:
                    blocker = "blocked_replay_mismatch"
                    record["error"] = (
                        f"{arm}: independent replay disagrees (max_abs_diff={max_diff})"
                    )
            except Exception as exc:
                message = f"{type(exc).__name__}: {exc}"
                blocker = "blocked_replay_mismatch"
                record["error"] = message
                record["replay"] = {"status": "error", "exact": False, "error": message}
        if blocker is None and adapter is not None and games:
            proof_blocker, proof_conditions, proof_entry = _proof_gate(minutes_proof, arm)
            record["minutes_variant_proof"] = proof_entry
            conditions.extend(proof_conditions)
            if proof_blocker is not None:
                blocker = proof_blocker
                record["error"] = (
                    f"{arm}: minutes-variant proof supplied baseline diverged from "
                    "game_raw (blocked_forecast)"
                )
        if blocker is None and adapter is not None and head is not None and games:
            try:
                matched = matched_minutes_assessment(
                    arm, adapter, games, pace, head, projected_minutes, sealed
                )
            except Exception as exc:
                matched = {
                    "status": "error",
                    "games": [],
                    "reason": f"{type(exc).__name__}: {exc}",
                }
                conditions.append("matched_minutes_assessment_error")
            record["matched_minutes"] = matched
            covered = len(matched.get("games", []))
            if covered == 0:
                conditions.append("no_sealed_minutes_vector")
            elif covered < len(games):
                conditions.append("sealed_minutes_partial_coverage")
            if any(entry.get("reason") == "sealed_malformed" for entry in sealed.missing):
                conditions.append("sealed_vector_malformed")
            verification = matched.get("sealed_verification") or {}
            if any(status != "verified_receipt" for status in verification.values()):
                # Unsigned/replay vectors never mint unconditioned qualified (B1).
                conditions.append("sealed_minutes_unverified_receipt")
    record["reason_codes"] = ([blocker] if blocker else []) + sorted(set(conditions))
    record["conditions"] = sorted(set(conditions))
    record["blocker"] = blocker
    record["status"] = _status_for(blocker, record["conditions"])
    record["wall_seconds"] = time.perf_counter() - started
    record["process_peak_rss_mib_at_attempt"] = peak_rss_mib()
    return record


# --- orchestration ---------------------------------------------------------------------------------


def run_qualification(
    *,
    roots: Mapping[str, Path],
    crosswalk_dir: Path,
    raw_root: Path,
    schedule_path: Path,
    schedule_pin_path: Path | None,
    sealed_roots: Sequence[Path],
    dates: Sequence[date],
    index: BoxIndex | None = None,
    games_by_date: Mapping[date, Sequence[Game]] | None = None,
    runtime_root: Path | None = None,
) -> dict[str, Any]:
    """Qualify the lean set for each date; returns the (unsealed) evidence payload."""
    started = time.perf_counter()
    freeze, report, freeze_sha256, report_sha256 = verified_frozen_inputs()
    del freeze
    all_heads, _intercepts = frozen_heads_intercepts(report)
    heads = {arm: all_heads[arm] for arm in LEAN_ARMS}
    pace = EXPECTED_PACE
    index_counts: dict[str, Any]
    if index is None:
        index, index_counts = build_box_index(raw_root, crosswalk_dir)
    else:
        index_counts = {"appearances_loaded": "injected"}
    per_date: dict[str, Any] = {}
    arm_records: dict[str, list[dict[str, Any]]] = {arm: [] for arm in LEAN_ARMS}
    for day in dates:
        day_started = time.perf_counter()
        tips: dict[str, datetime] | None = None
        if games_by_date is not None:
            games = tuple(games_by_date.get(day, ()))
        else:
            games = load_schedule_games(schedule_path, day, pin_path=schedule_pin_path)
            try:
                tips = load_schedule_tips(schedule_path, day)
            except Exception:
                tips = None  # origin ET-date binding still applies
        projected_minutes: dict[tuple[str, str], Mapping[int, float]] = {}
        minutes_error: str | None = None
        if games:
            try:
                projected_minutes = {
                    key: dict(value)
                    for key, value in common_projected_minutes(index, games).items()
                }
            except Exception as exc:  # per-arm forecast attempts record the failure
                minutes_error = f"{type(exc).__name__}: {exc}"
        sealed = (
            load_sealed_minutes(sealed_roots, day, games, tips=tips)
            if games
            else SealedMinutes({}, (), ())
        )
        adapters: dict[str, DailyRatings] = {}
        adapter_inputs: dict[str, tuple[DailyRatings, list[dict[str, Any]]] | Exception] = {}
        for arm in LEAN_ARMS:
            try:
                loaded = lean_adapter_for_date(arm, roots, day, runtime_root=runtime_root)
            except Exception as exc:  # recorded per arm below
                adapter_inputs[arm] = exc
            else:
                adapter_inputs[arm] = loaded
                adapters[arm] = loaded[0]
        proof: dict[str, Any] | None = None
        if games and adapters and minutes_error is None:
            try:
                assessment = minutes_variant_assessment(
                    adapters,
                    list(games),
                    index,
                    pace,
                    heads={arm: heads[arm] for arm in adapters},
                )
                proof = {
                    "game_id": assessment["game_id"],
                    "team": assessment["team"],
                    "donor": assessment["donor"],
                    "recipient": assessment["recipient"],
                    "amount": assessment["amount"],
                    "supplied_reproduces_game_raw_all_arms": assessment[
                        "supplied_reproduces_game_raw_all_arms"
                    ],
                    "all_arms_changed_under_perturbation": assessment[
                        "all_arms_changed_under_perturbation"
                    ],
                    "deterministic_rerun_all_arms": assessment["deterministic_rerun_all_arms"],
                    "consumed_parameters_verified_identical": assessment["consumed_parameters"][
                        "consumed_parameters_verified_identical"
                    ],
                    "per_arm": {
                        arm: {
                            "baseline_max_abs_diff_vs_game_raw": entry[
                                "baseline_max_abs_diff_vs_game_raw"
                            ],
                            "perturbed_changed": entry["perturbed_changed"],
                            "perturbed_deterministic_rerun": entry["perturbed_deterministic_rerun"],
                            "perturbed_raw_change": entry["perturbed_raw_change"],
                        }
                        for arm, entry in assessment["per_arm"].items()
                    },
                }
            except Exception as exc:
                proof = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        day_records: dict[str, Any] = {}
        for arm in LEAN_ARMS:
            input_for_arm = adapter_inputs[arm]
            if isinstance(input_for_arm, Exception) or minutes_error is None:
                effective: tuple[DailyRatings, list[dict[str, Any]]] | Exception = input_for_arm
            else:  # projected-minutes failure surfaces inside each arm attempt
                projected_minutes = {}
                effective = input_for_arm
            arm_record = qualify_arm_date(
                arm=arm,
                day=day,
                games=games,
                index=index,
                pace=pace,
                heads=heads,
                roots=roots,
                projected_minutes=projected_minutes,
                sealed=sealed,
                adapter_and_provenance=effective,
                minutes_proof=proof,
            )
            if minutes_error is not None and arm_record["blocker"] is None:
                arm_record["status"] = "blocked_forecast"
                arm_record["blocker"] = "blocked_forecast"
                arm_record["error"] = f"projected minutes failed: {minutes_error}"
                arm_record["reason_codes"] = ["blocked_forecast"] + arm_record["conditions"]
            day_records[arm] = arm_record
            arm_records[arm].append(arm_record)
        per_date[_iso_day(day)] = {
            "date": _iso_day(day),
            "season": SEASON,
            "games": [game.game_id for game in games],
            "projected_minutes_digest": _minutes_digest(projected_minutes)
            if projected_minutes
            else None,
            "projected_minutes_error": minutes_error,
            "sealed_minutes": {
                "covered_games": sorted({key[0] for key in sealed.minutes}),
                "missing": [dict(entry) for entry in sealed.missing],
                "provenance": [dict(entry) for entry in sealed.provenance],
            },
            "minutes_variant_proof": proof,
            "arms": day_records,
            "wall_seconds": time.perf_counter() - day_started,
        }
    arm_summary: dict[str, Any] = {}
    for arm, records in arm_records.items():
        statuses = [record["status"] for record in records]
        blocked = [record for record in records if record["blocker"]]
        if blocked:
            summary_status = str(blocked[0]["blocker"])
        elif any(status == "conditionally_ready" for status in statuses):
            summary_status = "conditionally_ready"
        else:
            summary_status = "qualified"
        arm_summary[arm] = {
            "arm": arm,
            "status": summary_status,
            "per_date_status": {record["date"]: record["status"] for record in records},
            "reason_codes": sorted({code for record in records for code in record["reason_codes"]}),
            "identity": LEAN_IDENTITIES[arm].record(),
        }
    total_wall = time.perf_counter() - started
    total_rss = peak_rss_mib()
    payload: dict[str, Any] = {
        "version": VERSION,
        "issue": ISSUE,
        "evidence_class": EVIDENCE_CLASS,
        "lean_identities": {arm: LEAN_IDENTITIES[arm].record() for arm in LEAN_ARMS},
        "frozen_inputs": {
            "freeze_sha256": freeze_sha256,
            "report_sha256": report_sha256,
            "pace": pace,
            "heads_source": "m11-final-benchmark.json projected heads (verified pin)",
        },
        "inputs": {
            "roots": {arm: str(path) for arm, path in roots.items()},
            "crosswalk_dir": str(crosswalk_dir),
            "index_counts": index_counts,
            "schedule_path": str(schedule_path),
            "schedule_pin_path": str(schedule_pin_path) if schedule_pin_path else None,
            "schedule_sha256": sha256_file(schedule_path) if schedule_path.is_file() else None,
            "qualifier_runtime_root": str(
                runtime_root if runtime_root is not None else _qualifier_runtime_root()
            ),
            "qualifier_runtime_revision": _runtime_revision(runtime_root),
            "sealed_roots": [str(path) for path in sealed_roots],
            "dates": [_iso_day(day) for day in dates],
        },
        "dates": per_date,
        "arm_summary": arm_summary,
        "budgets": {
            "wall_seconds_budget": BUDGET_SECONDS,
            "rss_mib_budget": BUDGET_RSS_MIB,
            "measured_wall_seconds": total_wall,
            "measured_peak_rss_mib": total_rss,
            "within_wall_budget": total_wall <= BUDGET_SECONDS,
            "within_rss_budget": total_rss <= BUDGET_RSS_MIB,
        },
    }
    return payload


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


# --- CLI ------------------------------------------------------------------------------------------------


def _parse_dates(raw: str) -> list[date]:
    days = [date.fromisoformat(part.strip()) for part in raw.split(",") if part.strip()]
    if not days:
        raise ValueError("--dates needs at least one YYYY-MM-DD date")
    return days


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    qualify = subparsers.add_parser(
        "qualify", help="Qualify the lean set for the given dates and seal evidence JSON"
    )
    qualify.add_argument("--data-root", type=Path, required=True, help="ROOT data/ directory")
    qualify.add_argument("--ei-root", type=Path, default=None)
    qualify.add_argument("--darko-root", type=Path, default=None)
    qualify.add_argument("--epm-root", type=Path, default=None)
    qualify.add_argument(
        "--crosswalk-dir",
        type=Path,
        required=True,
        help="#675 live-feed crosswalk dir (2026 box logs for the minutes index)",
    )
    qualify.add_argument(
        "--schedule", type=Path, required=True, help="Pinned schedule denominator parquet"
    )
    qualify.add_argument("--schedule-pin", type=Path, default=None, help="pin.json for --schedule")
    qualify.add_argument(
        "--sealed-root",
        type=Path,
        action="append",
        default=[],
        help="#678 sealer output root (repeatable)",
    )
    qualify.add_argument("--dates", required=True, help="Comma-separated YYYY-MM-DD origins")
    qualify.add_argument("--output", type=Path, required=True, help="Evidence JSON (outside repo)")
    verify = subparsers.add_parser("verify", help="Verify a sealed evidence JSON")
    verify.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "verify":
        payload = read_evidence(args.evidence)
        print(
            json.dumps(
                {
                    "evidence_sha256": payload["evidence_sha256"],
                    "arm_summary": {
                        arm: row["status"] for arm, row in payload["arm_summary"].items()
                    },
                    "budgets": payload["budgets"],
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    processed = args.data_root / "processed" / "2026-27"
    roots = {
        "ei_daily": args.ei_root or processed / "ei-live-v1",
        "darko_dpm": args.darko_root or processed / "darko-live-v1",
        "epm_v2": args.epm_root or processed / "epm-v2-live-v4",
    }
    schedule_pin = args.schedule_pin
    if schedule_pin is None and (args.schedule.parent / "pin.json").is_file():
        # NB4: prefer the denominator pin beside the schedule when present.
        schedule_pin = args.schedule.parent / "pin.json"
    payload = run_qualification(
        roots=roots,
        crosswalk_dir=args.crosswalk_dir,
        raw_root=args.data_root / "raw",
        schedule_path=args.schedule,
        schedule_pin_path=schedule_pin,
        sealed_roots=list(args.sealed_root),
        dates=_parse_dates(args.dates),
    )
    written = write_evidence(payload, args.output)
    print(
        json.dumps(
            {
                "output": str(written),
                "evidence_sha256": seal_evidence(payload)["evidence_sha256"],
                "arm_summary": {arm: row["status"] for arm, row in payload["arm_summary"].items()},
                "budgets": payload["budgets"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
