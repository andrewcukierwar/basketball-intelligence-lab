"""Lean live 2026–27 producer for the frozen EPM v2 arm (#677, parent #668).

This is the live *comparison control* only: EPM v2 outputs are never targets for
BIL models. The module is additive — it imports the frozen EPM v2 path
(``v2_outer``/``v2_run``/``v2_stage3`` freeze ``epm-freeze-v3.json``) and never
modifies it. ``LiveUniverse`` subclasses ``SeasonUniverse`` without calling its
development-only constructor: history views, design, priors and the prediction
path are otherwise the frozen ones, with the scored season generalized by an
explicit ``season`` parameter:

- season 2025 replays the frozen outer universe (silver view scored season) and
  is used only for the parity check against the frozen M11 export;
- season 2026 adds the silver 2025 season as history (points via the frozen
  ``silver_points`` join) and scores the reconciled 2026–27 rows from
  ``load_reconciled_2027_season_load``, with silver-view-equivalent checks
  (unit weight, five-a-side, possession-key uniqueness, in-season dates) and
  the same final #35 SPM prior. Box priors shift one season, as in
  ``outer_priors``: previous = 2025 silver logs, current = the 2026 ESPN
  crosswalk logs.

Live standings carry a STABLE method digest as the canonical ``config_hash``
(never a frozen arm hash, identical across origins/rebuilds of the same
method) in canonical M11 parquet (``model_id='epm_v2'``, ``clock_type='pregame'``,
``fit_through = as_of_date - 1 day``) plus per-origin ``heads.parquet`` and
``manifest.json`` recording per-origin ``input_digest`` feed SHAs. Origins
are explicit scheduled game days (validated against the pinned schedule
denominator, fail-closed), fit on rows strictly before the origin whether
or not the feed has reached it; the outcome clock reveals a day only after
that day's ratings are written.

Run (heavy: hold a resource slot, 2 threads, scratch on the data volume)::

    OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2 \
    python -m bil.models.epm.v2_live_2027 --data <data> --season 2026 \
      --origin 2026-11-15 --origin 2026-11-30 \
      --output-root <data>/processed/2026-27/epm-v2-live-v4
"""

from __future__ import annotations

import argparse
import gc
import json
import shutil
import subprocess
from dataclasses import replace
from datetime import date, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.live_2027_reconciled import load_reconciled_2027_season_load
from bil.data.pilot_sources import sha256_file, write_json
from bil.evaluation.m11_inputs import verify_silver_logs
from bil.evaluation.rfc3161_receipts import ReceiptError, verify_receipt
from bil.features.box_build import load_appearances
from bil.models.ei_2025_silver_replay import SILVER_2025_PIN
from bil.models.epm.v2_inputs import SeasonUniverse, _model_path
from bil.models.epm.v2_outer import (
    CANDIDATE,
    FREEZE_SHA256,
    GAMMA,
    SILVER,
    SILVER_END,
    _table,
    calendar,
    check_freeze,
    config_hashes,
    outer_priors,
    silver_points,
    silver_view,
    write_heads,
    write_ratings,
)
from bil.models.epm.v2_run import OriginForecast
from bil.models.epm.v2_stage3 import proxy_origin
from bil.models.expected_impact import FINAL_SPM_FIT, SPM_MANIFEST, SPM_RUN, spm_fit
from bil.models.impact_shrinkage import MIN_PEERS_PER_ROLE, PEER_EXPOSURE_LIMIT
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history_inputs import HistorySource, _earlier_points, _subset
from bil.models.rapm.multiseason import REPO_ROOT, SeasonLoad, assemble, build_matrix
from bil.models.spm_build import checked_file, read_json

FloatArray = NDArray[np.float64]

VERSION = "epm-v2-live-2027-v2"
LIVE_MODEL = "epm_v2"  # canonical model_id shared with the frozen arm; identity is the config hash
LIVE_SEASON = 2026
PARITY_SEASON = SILVER
LIVE_MAX_RSS_MIB = 4096.0
RECONCILED_REL = Path("processed/2026-27/issue-304-silver-reconciled-v1")
BOX_REL = Path("processed/2026-27/issue-303-espn-box-crosswalk-v1")
FROZEN_2025_REL = Path("processed/epm_v2/outer-v1/2025")
SCHEDULE_REL = Path("processed/2026-27/schedule-denominator-v1/2026-12-14/schedule.parquet")
ALLOWED_REPO_OUTPUT_RELS = (
    Path("data/processed/2026-27/epm-v2-live-v1"),
    Path("data/processed/2026-27/epm-v2-live-v2"),
    Path("data/processed/2026-27/epm-v2-live-v3"),
    Path("data/processed/2026-27/epm-v2-live-v4"),
)
RECONCILED_ROWS_NAME = "model_row_2026_27_reconciled.parquet"


# --- identity -----------------------------------------------------------------------------------


def _module_sha256() -> str:
    """SHA-256 of this module's own source (a silent code edit changes identity)."""
    return sha256_file(Path(__file__))


def producer_tree_state(root: Path | None = None) -> dict[str, Any]:
    """Producer tree state recorded in every manifest (#697, ADR-0081).

    ``{"commit", "clean", "source"}``:

    - ``source="git"`` when ``.git`` exists at the runtime root: commit is
      ``git rev-parse HEAD`` and clean is an empty ``git status --porcelain``.
    - ``source="runtime-archive"`` when there is no ``.git`` but a
      ``REVISION`` file sits at the runtime root (the #679 launchd installer
      writes the archived commit there): commit is the REVISION text and
      clean is true, because a git archive of a commit is by construction
      clean.
    - otherwise ``source="absent"``, ``commit=None``, ``clean=False``.
    """
    base = REPO_ROOT if root is None else root
    if (base / ".git").exists():

        def _run(args: list[str]) -> str | None:
            try:
                out = subprocess.run(
                    ["git", "-C", str(base), *args],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            except OSError:
                return None
            return out.stdout.strip() if out.returncode == 0 else None

        status = _run(["status", "--porcelain"])
        return {
            "commit": _run(["rev-parse", "HEAD"]),
            "clean": status == "" if status is not None else False,
            "source": "git",
        }
    revision_path = base / "REVISION"
    if revision_path.is_file():
        text = revision_path.read_text(encoding="utf-8").strip()
        commit = text.splitlines()[0].strip() if text else ""
        if commit:
            return {"commit": commit, "clean": True, "source": "runtime-archive"}
    return {"commit": None, "clean": False, "source": "absent"}


def method_payload(
    *,
    season: int,
    spm_fit_sha256: str,
    frozen_configuration_sha256: str,
    module_sha256: str | None = None,
    version: str = VERSION,
    offense_ridge: float = CANDIDATE.offense_ridge,
    defense_ridge: float = CANDIDATE.defense_ridge,
    half_life_days: float = 365.0,
    window_days: tuple[int, int] = (1, 1825),
) -> dict[str, Any]:
    """The frozen-method definition hashed into the stable lean-live identity.

    Method only (EI-precedent split): version, module code SHA, season,
    arm/window/ridges/decay, SPM pin, frozen configuration SHA, freeze pin and
    the cold-head definition. Per-origin feed inputs (reconciled/box rows,
    including any rows after the origin) are deliberately excluded — they are
    recorded per origin as ``input_digest``, never hashed into ``config_hash``.
    """
    return {
        "version": version,
        "module_sha256": module_sha256 if module_sha256 is not None else _module_sha256(),
        "season": season,
        "model": LIVE_MODEL,
        "arm": CANDIDATE.name,
        "prior": "raw",
        "spm_fit_sha256": spm_fit_sha256,
        "window": CANDIDATE.window,
        "window_days": list(window_days),
        "half_life_days": half_life_days,
        "offense_ridge": offense_ridge,
        "defense_ridge": defense_ridge,
        "context": "W2 window context-only fit, held fixed (#215)",
        "intercept": "unpenalized residual intercept",
        "cold": {
            "rule": "proxy_origin peer replacement (#218) within the arm fit support",
            "min_peers_per_role": MIN_PEERS_PER_ROLE,
            "peer_exposure_limit": PEER_EXPOSURE_LIMIT,
            "unsupported": "SPM cold pair",
        },
        "heads": "native level/gamma/cold pair per origin in heads.parquet",
        "freeze_sha256": FREEZE_SHA256,
        "frozen_configuration_sha256": frozen_configuration_sha256,
    }


def method_digest(
    *,
    season: int,
    spm_fit_sha256: str,
    frozen_configuration_sha256: str,
    frozen_v1_replay_sha256: str,
    **method: Any,
) -> str:
    """Stable lean-live method identity, written as the canonical ``config_hash``.

    Identical for every origin/rebuild of the same method, so the #680 ADR can
    register one `epm_v2` lean-control identity. Refuses to ever equal a frozen
    ten-arm hash: aliasing a frozen pin would falsely claim ten-arm equivalence
    for a producer that did not exist at freeze time.
    """
    payload = method_payload(
        season=season,
        spm_fit_sha256=spm_fit_sha256,
        frozen_configuration_sha256=frozen_configuration_sha256,
        **method,
    )
    digest = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    if digest in {frozen_configuration_sha256, frozen_v1_replay_sha256}:
        raise ValueError("live method digest collides with a frozen arm hash; refusing")
    return digest


def build_input_digest(
    *,
    live_receipt: dict[str, Any],
    silver_receipt: dict[str, Any] | None,
    raw_receipt: dict[str, Any],
    reconciled_dir: Path,
    box_dir: Path,
) -> tuple[dict[str, Any], str]:
    """Per-origin input identity (feed/box/SPM SHAs); never part of ``config_hash``."""
    box = raw_receipt.get("box", {})
    silver = silver_receipt or {}
    core: dict[str, Any] = {
        "reconciled_manifest_sha256": live_receipt.get("manifest_sha256"),
        "reconciled_model_row_sha256": live_receipt.get("model_row_sha256"),
        "silver_row_manifest_sha256": silver.get("row_manifest_sha256"),
        "silver_pilot_manifest_sha256": silver.get("pilot_manifest_sha256"),
        "box_current_player_game_logs_sha256": box.get(str(LIVE_SEASON), {}).get(
            "player_game_logs.parquet"
        ),
        "box_previous_logs": box.get(str(SILVER), {}).get("logs"),
        "spm_fit_sha256": raw_receipt.get("spm_fit_sha256"),
        "spm_manifest_sha256": raw_receipt.get("spm_manifest_sha256"),
        "reconciled_dir": str(reconciled_dir),
        "box_dir": str(box_dir),
    }
    combined = sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()
    return core, combined


# --- scheduled origins (feed-independent) -------------------------------------------------------


def validate_scheduled_origins(origins: list[date], schedule_path: Path) -> dict[str, int]:
    """Fail closed unless every origin is a scheduled regular-season game day.

    The denominator check is mandatory (#697, review 677-r3): the sibling
    ``manifest.json`` and its ``sources.schedule.sha256`` field are required
    and must match the schedule file SHA-256; a sibling ``pin.json`` is
    required whose recorded ``files["schedule.parquet"]`` equals the same
    SHA-256; and the pin's RFC 3161 receipt (``pin.tsr`` over ``pin.json``)
    must verify offline through ``bil.evaluation.rfc3161_receipts``. No pin
    hash is hard-coded, so a future re-pin directory validates the same way.
    Regular season = ``left(game_id, 3) = '002'`` (1,230 games in the
    2026-12-14 pin), regardless of whether the feed has reached that date.
    """
    if not schedule_path.is_file():
        raise FileNotFoundError(schedule_path)
    parent = schedule_path.parent
    manifest_path = parent / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"schedule denominator manifest.json is required: {manifest_path}")
    manifest: dict[str, Any] = json.loads(manifest_path.read_text(encoding="utf-8"))
    sources = manifest.get("sources")
    schedule_entry = sources.get("schedule") if isinstance(sources, dict) else None
    expected = schedule_entry.get("sha256") if isinstance(schedule_entry, dict) else None
    if not isinstance(expected, str) or not expected:
        raise ValueError(
            f"{manifest_path}: schedule denominator manifest lacks sources.schedule.sha256"
        )
    actual = sha256_file(schedule_path)
    if actual != expected:
        raise ValueError(f"schedule denominator SHA-256 mismatch: {schedule_path}")
    pin_path = parent / "pin.json"
    if not pin_path.is_file():
        raise ValueError(f"schedule denominator pin.json is required: {pin_path}")
    pin: dict[str, Any] = json.loads(pin_path.read_text(encoding="utf-8"))
    files = pin.get("files")
    pinned = files.get(schedule_path.name) if isinstance(files, dict) else None
    if not isinstance(pinned, str) or not pinned:
        raise ValueError(
            f"{pin_path}: schedule denominator pin lacks files[{schedule_path.name!r}]"
        )
    if pinned != actual:
        raise ValueError(
            f"schedule denominator pin.json {schedule_path.name} sha256 {pinned} "
            f"!= parquet sha256 {actual}: {pin_path}"
        )
    manifest_pinned = files.get("manifest.json") if isinstance(files, dict) else None
    if isinstance(manifest_pinned, str) and manifest_pinned != sha256_file(manifest_path):
        raise ValueError(
            f"schedule denominator pin.json manifest.json sha256 {manifest_pinned} "
            f"!= manifest sha256 {sha256_file(manifest_path)}: {pin_path}"
        )
    tsr_path = parent / "pin.tsr"
    if not tsr_path.is_file():
        raise ValueError(f"schedule denominator pin RFC3161 receipt is required: {tsr_path}")
    try:
        verify_receipt(tsr_path, pin_path)
    except (ReceiptError, OSError) as error:
        raise ValueError(
            f"schedule denominator pin RFC3161 receipt verification failed: {error}"
        ) from error
    with duckdb.connect() as conn:
        rows = conn.execute(
            "SELECT CAST(game_date AS DATE), count(*) FROM read_parquet(?) "
            "WHERE left(game_id, 3) = '002' GROUP BY 1",
            [str(schedule_path)],
        ).fetchall()
    counts = {str(day): int(n) for day, n in rows}
    missing = [d.isoformat() for d in origins if d.isoformat() not in counts]
    if missing:
        raise ValueError(f"origins are not scheduled regular-season game days: {missing}")
    return {d.isoformat(): counts[d.isoformat()] for d in origins}


def feed_staleness(origin: date, feed_max_date: date | None) -> int | None:
    """Days from the feed's last game date to the origin (negative when inside the feed)."""
    if feed_max_date is None:
        return None
    return (origin - feed_max_date).days


def pop_due_origins(pending: list[date], day: date) -> list[date]:
    """Pop requested origins due at or before calendar ``day`` (feed order preserved)."""
    due = []
    while pending and pending[0] <= day:
        due.append(pending.pop(0))
    return due


# --- 2026 reconciled view (silver-view-equivalent checks) ---------------------------------------


def live_season_dates(load: SeasonLoad, season: int) -> NDArray[np.datetime64]:
    """``v2_outer.season_dates`` generalized by explicit season (never edits the frozen one)."""
    raw = load.data["game_date"]
    dates = np.asarray(raw, dtype="datetime64[D]")
    first = np.datetime64(date(season, 7, 1))
    stop = np.datetime64(date(season + 1, 7, 1))
    if (
        np.any(np.ma.getmaskarray(raw))
        or np.any(np.isnat(dates))
        or np.any(dates < first)
        or np.any(dates >= stop)
    ):
        raise ValueError(f"{load.pin.label} contains out-of-scope game dates")
    return dates


def check_reconciled_arrays(
    *,
    game_id: NDArray[Any],
    possession_seq: NDArray[Any],
    off_n: NDArray[Any],
    def_n: NDArray[Any],
    season_start_year: NDArray[Any],
    season: int = LIVE_SEASON,
    weight: NDArray[Any] | None = None,
) -> None:
    """Mirror ``silver_view`` checks on plain arrays (unit weight, 5v5, key uniqueness)."""
    if weight is not None:
        values = np.asarray(weight, dtype=np.float64)
        if values.shape != np.asarray(game_id).shape or not np.isfinite(values).all():
            raise ValueError("reconciled weights must be finite for every row")
        if np.any(values != 1.0):
            raise ValueError("model rows must have unit weight (ADR-0013)")
    if np.any(np.asarray(off_n) != 5) or np.any(np.asarray(def_n) != 5):
        raise ValueError("every model row needs five players on each side")
    if np.any(np.asarray(season_start_year) != season):
        raise ValueError(f"reconciled rows must all be season {season}")
    games = np.asarray(game_id).astype(str)
    seq = np.asarray(possession_seq, dtype=np.int64)
    if len(set(zip(games.tolist(), seq.tolist(), strict=True))) != games.size:
        raise ValueError("reconciled possession keys repeat")


def mask_reconciled_load(
    load: SeasonLoad,
    *,
    weight: NDArray[Any],
    stream_revision: NDArray[Any],
    game_revision: NDArray[Any],
    season: int = LIVE_SEASON,
) -> tuple[SeasonLoad, FloatArray, dict[str, Any]]:
    """Outcome-mask a reconciled load; return (view, private raw points, receipt).

    The loader selects no ``weight``/revision columns, so the caller supplies
    them aligned by (game_date, game_id, possession_seq). The masked view is
    what ``assemble`` sees; true points stay private until ``reveal``.
    """
    n = len(load.data["game_id"])
    for name, values in (
        ("weight", weight),
        ("stream_revision", stream_revision),
        ("game_revision", game_revision),
    ):
        if len(np.asarray(values)) != n:
            raise ValueError(
                f"{name} does not align with reconciled rows ({len(np.asarray(values))} != {n})"
            )
    check_reconciled_arrays(
        game_id=np.asarray(load.data["game_id"]),
        possession_seq=np.asarray(load.data["possession_seq"]),
        off_n=np.asarray(load.data["off_n"]),
        def_n=np.asarray(load.data["def_n"]),
        season_start_year=np.asarray(load.data["season_start_year"]),
        season=season,
        weight=weight,
    )
    private = np.asarray(load.data["model_points"], dtype=np.float64).copy()
    if not np.isfinite(private).all() or np.any(private < 0):
        raise ValueError("reconciled points must be finite and nonnegative")
    days = live_season_dates(load, season)
    data = dict(load.data)
    data["model_points"] = np.full(n, np.nan)
    data["stream_revision"] = np.asarray(stream_revision)
    data["game_revision"] = np.asarray(game_revision)
    games = np.asarray(load.data["game_id"]).astype(str)
    receipt = {
        "rows": int(n),
        "games": int(np.unique(games).size),
        "first_date": str(np.min(days)) if n else None,
        "last_date": str(np.max(days)) if n else None,
        "unit_weight_rows": int(n),
        "five_a_side": True,
        "duplicate_possession_keys": 0,
        "manifest_sha256": load.pin.row_manifest_sha256,
        "model_row_sha256": load.pin.pilot_manifest_sha256,
    }
    return replace(load, data=data), private, receipt


def reconciled_2026_view(reconciled_dir: Path) -> tuple[SeasonLoad, FloatArray, dict[str, Any]]:
    """2026–27 view from ``load_reconciled_2027_season_load`` with silver checks applied."""
    rows_path = reconciled_dir / RECONCILED_ROWS_NAME
    if not rows_path.is_file():
        raise FileNotFoundError(rows_path)
    load = load_reconciled_2027_season_load(reconciled_dir)
    with duckdb.connect() as conn:
        described = {
            row[0]
            for row in conn.execute(
                "DESCRIBE SELECT * FROM read_parquet(?)", [str(rows_path)]
            ).fetchall()
        }
        missing = {"weight", "stream_revision", "game_revision"} - described
        if missing:
            raise ValueError(f"reconciled rows miss silver-check columns: {sorted(missing)}")
        extra = conn.execute(
            "SELECT game_id, possession_seq, game_date, weight, stream_revision, game_revision "
            f"FROM read_parquet('{str(rows_path).replace(chr(39), chr(39) * 2)}') "
            "ORDER BY game_date, game_id, possession_seq"
        ).fetchnumpy()
    if not (
        np.array_equal(
            np.asarray(extra["game_id"]).astype(str), np.asarray(load.data["game_id"]).astype(str)
        )
        and np.array_equal(
            np.asarray(extra["possession_seq"], dtype=np.int64),
            np.asarray(load.data["possession_seq"], dtype=np.int64),
        )
        and np.array_equal(
            np.asarray(extra["game_date"], dtype="datetime64[D]"),
            np.asarray(load.data["game_date"], dtype="datetime64[D]"),
        )
    ):
        raise ValueError("reconciled weight/revision columns do not align with the loaded rows")
    return mask_reconciled_load(
        load,
        weight=np.asarray(extra["weight"]),
        stream_revision=np.asarray(extra["stream_revision"]),
        game_revision=np.asarray(extra["game_revision"]),
    )


def silver_history_points(data: Path, view: SeasonLoad) -> FloatArray:
    """Raw (per-possession) 2025 silver points for every row, via the frozen join."""
    roles = np.asarray(view.data["season_type"]).astype(str)
    out = np.full(roles.size, np.nan)
    for role in ("regular", "playoffs"):
        keep = roles == role
        if keep.any():
            out[keep] = (
                silver_points(data, _subset(view, keep), date(SILVER, 7, 1), SILVER_END, role)
                / 100.0
            )
    if not np.isfinite(out).all() or np.any(out < 0):
        raise ValueError("Silver history points must be finite and nonnegative")
    return out


def live_2026_priors(
    data: Path, registry: dict[str, Any], box_dir: Path
) -> tuple[Any, list[Any], list[Any], dict[str, Any]]:
    """Same final SPM as ``outer_priors`` 2025; box logs shifted one season (2025 prev, 2026 current)."""
    directory = data / "processed" / "spm" / SPM_RUN
    manifest = read_json(checked_file(directory / "manifest.json", SPM_MANIFEST))
    digest = manifest["outputs"][FINAL_SPM_FIT]
    if digest != registry["spm"]["2024"]:
        raise ValueError("the 2026-27 SPM must be the registered final #35 fit")
    model = spm_fit(read_json(checked_file(directory / FINAL_SPM_FIT, digest)))
    if model.origin_cutoff >= date(SILVER, 10, 1):
        raise ValueError("the SPM fit must precede the 2025-26 opening (same pin as outer_priors)")
    logs = verify_silver_logs(data)
    with duckdb.connect() as conn:
        previous, previous_profile = load_appearances(
            conn,
            data / "raw" / SILVER_2025_PIN.label / "issue-133-r3-v1",
            season_start_year=SILVER,
            before=SILVER_END,
        )
        current, current_profile = load_appearances(conn, box_dir, season_start_year=LIVE_SEASON)
    current_sha = sha256_file(box_dir / "player_game_logs.parquet")
    return (
        model,
        previous,
        current,
        {
            "spm_fit_sha256": digest,
            "spm_manifest_sha256": SPM_MANIFEST,
            "box": {
                str(SILVER): {"logs": logs, **previous_profile},
                str(LIVE_SEASON): {"player_game_logs.parquet": current_sha, **current_profile},
            },
            "box_dir": str(box_dir),
        },
    )


# --- universe -----------------------------------------------------------------------------------


def _check_memory_budget(stage: str) -> None:
    """Fail closed once the process peak exceeds the registered 4 GiB budget."""
    if _peak_memory_mib() > LIVE_MAX_RSS_MIB:
        raise RuntimeError(f"live memory budget (4 GiB) exhausted at {stage}")


class LiveUniverse(SeasonUniverse):
    """Frozen EPM v2 universe generalized by explicit season (2025 parity, 2026 live)."""

    _private_points: FloatArray | None
    silver_receipt: dict[str, Any] | None
    live_receipt: dict[str, Any] | None

    def __init__(  # noqa: D107
        self,
        data: Path,
        temp: Path,
        season: int,
        *,
        reconciled_dir: Path | None = None,
        box_dir: Path | None = None,
        skills_manifest: str | None = None,
    ):
        if skills_manifest is not None:
            raise ValueError("the live EPM v2 producer uses the raw prior only")
        if season not in (SILVER, LIVE_SEASON):
            raise ValueError("live universes are the 2025-26 parity season and 2026-27")
        self.data, self.season = data, season
        self.source = HistorySource(data, temp)
        self.opening = date(season, 10, 1)
        self._private_points = None
        self.silver_receipt = None
        self.live_receipt = None
        registered = min(season, SILVER - 1)
        views = [
            self.source._project(year, True) for year in self.source._years(registered, "primary")
        ]
        if season == SILVER:
            silver, self.silver_receipt = silver_view(data, temp)
            views.append(silver)
        else:
            if reconciled_dir is None or box_dir is None:
                raise ValueError("the 2026-27 live universe needs reconciled and box directories")
            silver, self.silver_receipt = silver_view(data, temp)
            views.append(silver)
            live_view, self._private_points, self.live_receipt = reconciled_2026_view(
                reconciled_dir
            )
            views.append(live_view)
        if views[-1].season != season or any(v.season > season for v in views):
            raise ValueError("the universe must end with its scored season")
        materialized = []
        for view in views:
            if view.season < season and view.season != SILVER:
                points: FloatArray = _earlier_points(_model_path(data, view), view, self.opening)
            elif season == LIVE_SEASON and view.season == SILVER:
                points = silver_history_points(data, view)
            elif view.season == season:
                points = np.full(len(view.data["game_id"]), np.nan)
            else:  # pragma: no cover - guarded by the season checks above
                raise ValueError(f"unexpected view season {view.season} for scored season {season}")
            materialized.append(replace(view, data={**view.data, "model_points": points}))
        self.view = views[-1]
        self.start = sum(len(v.data["game_id"]) for v in views[:-1])
        self.rows = assemble(materialized)
        _check_memory_budget("assemble")
        # assemble() copied every column; release history originals (and the
        # materialized scored copy; self.view keeps the original) before the
        # sparse design allocation (values unchanged, peak RSS lower).
        for stale in (*views[:-1], *materialized[:-1]):
            stale.data = {}
        materialized[-1].data = {}
        del materialized, views
        gc.collect()
        self.design = build_matrix(self.rows.offense, self.rows.defense)
        _check_memory_budget("build_matrix")
        self.days = live_season_dates(self.view, season)
        if np.any(self.days < np.datetime64(self.opening)):
            raise ValueError("season rows precede the registered opening")
        self.role = np.asarray(self.view.data["season_type"]).astype(str)
        self.revealed_through = None
        if season == SILVER:
            model, previous, current, receipt = outer_priors(data, self.source.registry, season)
        else:
            if box_dir is None:  # pragma: no cover - checked above
                raise ValueError("the 2026-27 live universe needs a box directory")
            model, previous, current, receipt = live_2026_priors(
                data, self.source.registry, box_dir
            )
        self.raw_fit, self.previous, self.current = model, previous, current
        self.raw_receipt = receipt
        self.skills = None

    def reveal(self, first: date, stop: date) -> NDArray[np.int64]:
        """Advance the outcome clock; 2026 points come only from the private masked copy."""
        if self.revealed_through is not None and first < self.revealed_through:
            raise ValueError("the outcome clock cannot move backwards")
        if first < self.opening:
            raise ValueError("pre-season outcomes are already in history")
        out = np.zeros(0, dtype=np.int64)
        for role in ("regular", "playoffs"):
            keep = (
                (self.days >= np.datetime64(first))
                & (self.days < np.datetime64(stop))
                & (self.role == role)
            )
            if not keep.any():
                continue
            target = np.flatnonzero(keep) + self.start
            if np.isfinite(self.rows.y[target]).any():
                raise ValueError("an outcome was already revealed")
            if self.season == SILVER:
                points = silver_points(self.data, _subset(self.view, keep), first, stop, role)
            else:
                if self._private_points is None:
                    raise ValueError("2026-27 private points were not loaded")
                raw = self._private_points[keep]
                if not np.isfinite(raw).all() or np.any(raw < 0):
                    raise ValueError("reconciled points must be finite and nonnegative")
                points = raw * 100.0
            self.rows.y[target] = points
            out = np.concatenate([out, target])
        self.revealed_through = stop
        return out


# --- output guard -------------------------------------------------------------------------------


def ensure_output_allowed(path: Path, *, repo: Path = REPO_ROOT) -> Path:
    """Refuse repo-internal outputs except the task-authorized live output tree."""
    resolved = path.expanduser().resolve()
    try:
        rel = resolved.relative_to(repo.resolve())
    except ValueError:
        return resolved
    for allowed_rel in ALLOWED_REPO_OUTPUT_RELS:
        allowed = allowed_rel.parts
        if rel.parts[: len(allowed)] == allowed:
            return resolved
    raise ValueError(
        f"refusing output inside the repo: {path} "
        f"(only {list(ALLOWED_REPO_OUTPUT_RELS)} are authorized in-repo)"
    )


# --- daily production ---------------------------------------------------------------------------


def fit_live_day(universe: LiveUniverse, day: date) -> tuple[OriginForecast, dict[str, Any]]:
    """Frozen ``proxy_origin`` fit at ``day`` plus its native-head row."""
    scored = universe.scored(day, day + timedelta(days=1))
    forecast = proxy_origin(universe, day, scored, [CANDIDATE])
    rating = forecast.ratings[CANDIDATE.name]
    assert rating.cold is not None
    # proxy_origin does not carry `prepared` back; the frozen export reads gamma
    # from the v1 fit's prepared context. Recomputing the context-only prepare
    # (no solver refit) yields the identical gamma deterministically.
    prepared = universe.prepared(universe.analysis([]), day, ["raw"])
    gamma = np.asarray(prepared["raw"].gamma, dtype=np.float64)
    if gamma.shape != (len(GAMMA),):
        raise ValueError("unexpected context width")
    head = {
        "model_id": LIVE_MODEL,
        "season": universe.season,
        "as_of_date": np.datetime64(day, "us"),
        "level": float(rating.intercept),
        **{g: float(x) for g, x in zip(GAMMA, gamma, strict=True)},
        "cold_o": float(rating.cold[0]),
        "cold_d": float(rating.cold[1]),
    }
    return forecast, head


def write_live_origin(
    output_root: Path,
    *,
    season: int,
    day: date,
    forecast: OriginForecast,
    head: dict[str, Any],
    config_hash: str,
    manifest_extra: dict[str, Any],
) -> Path:
    """Publish one origin directory (exclusive-create) with canonical parquet.

    The origin directory is claimed with an atomic ``mkdir`` before staging,
    so a concurrent empty placeholder is refused rather than replaced; on any
    failure the claimed directory (containing only our staged files) is
    removed. The manifest is published last as the commit marker.
    """
    rating = forecast.ratings[CANDIDATE.name]
    output_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    origin_dir = output_root / day.isoformat()
    origin_dir.mkdir(mode=0o700)
    try:
        with TemporaryDirectory(dir=output_root, prefix=".epm-live-") as temp:
            stage = Path(temp) / "out"
            stage.mkdir(mode=0o700)
            write_ratings(
                stage / "epm_v2.parquet",
                _table(LIVE_MODEL, config_hash, season, day, rating),
            )
            write_heads(stage / "heads.parquet", {k: np.asarray([head[k]]) for k in head})
            files = {
                name: sha256_file(stage / name) for name in ("epm_v2.parquet", "heads.parquet")
            }
            manifest = {
                "schema_version": 1,
                "version": VERSION,
                "model_id": LIVE_MODEL,
                "config_hash": config_hash,
                "season": season,
                "as_of_date": day.isoformat(),
                "fit_through": (day - timedelta(days=1)).isoformat(),
                "clock_type": "pregame",
                "players": int(rating.player_ids.size),
                "files": files,
                **manifest_extra,
            }
            write_json(stage / "manifest.json", manifest)
            for name in ("epm_v2.parquet", "heads.parquet", "manifest.json"):
                (stage / name).rename(origin_dir / name)
    except BaseException:
        shutil.rmtree(origin_dir, ignore_errors=True)
        raise
    return origin_dir


def run_live(
    data: Path,
    output_root: Path,
    *,
    season: int = LIVE_SEASON,
    origins: list[date],
    reconciled_dir: Path,
    box_dir: Path,
    schedule_path: Path,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Fit the requested scheduled origins on rows strictly before each origin.

    Origins are validated against the pinned schedule denominator and need
    not appear in the feed: every calendar day up to the origin is revealed
    in order, then the origin is fit (possibly with zero scored rows when
    the feed has not reached it yet).
    """
    if season != LIVE_SEASON:
        raise ValueError("run_live publishes the 2026-27 season only; use parity_2025 for 2025-26")
    if not origins:
        raise ValueError("at least one --origin is required")
    record = check_freeze(repo)
    frozen_hashes = config_hashes(record)
    requested = sorted(set(origins))
    scheduled = validate_scheduled_origins(requested, schedule_path)
    out_root = ensure_output_allowed(output_root, repo=repo)
    started = perf_counter()
    out_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    with TemporaryDirectory(dir=out_root.parent, prefix=".epm-live-scratch-") as temp:
        universe = LiveUniverse(
            data, Path(temp), season, reconciled_dir=reconciled_dir, box_dir=box_dir
        )
        if universe.live_receipt is None:  # pragma: no cover - set for 2026
            raise ValueError("live receipt missing")
        digest = method_digest(
            season=season,
            spm_fit_sha256=str(universe.raw_receipt["spm_fit_sha256"]),
            frozen_configuration_sha256=frozen_hashes["epm_v2"],
            frozen_v1_replay_sha256=frozen_hashes["epm_v1_replay"],
        )
        input_digest, input_digest_sha256 = build_input_digest(
            live_receipt=universe.live_receipt,
            silver_receipt=universe.silver_receipt,
            raw_receipt=universe.raw_receipt,
            reconciled_dir=reconciled_dir,
            box_dir=box_dir,
        )
        tree_state = producer_tree_state()
        feed_max_raw = universe.live_receipt.get("last_date")
        feed_max_date = date.fromisoformat(str(feed_max_raw)) if feed_max_raw else None
        pending = list(requested)
        for day in calendar(universe):
            for origin_day in pop_due_origins(pending, day):
                _check_memory_budget(f"before fit {origin_day}")
                t0 = perf_counter()
                forecast, head = fit_live_day(universe, origin_day)
                _check_memory_budget(f"after fit {origin_day}")
                extra = {
                    "arm": CANDIDATE.name,
                    "git": tree_state,
                    "producer_tree_state": tree_state,
                    "module_sha256": _module_sha256(),
                    "method_digest": digest,
                    "input_digest": input_digest,
                    "input_digest_sha256": input_digest_sha256,
                    "freeze_sha256": FREEZE_SHA256,
                    "frozen_configuration_sha256": frozen_hashes["epm_v2"],
                    "frozen_v1_replay_sha256": frozen_hashes["epm_v1_replay"],
                    "scored_rows": int(forecast.predictions.shape[0]),
                    "cold_proxy": forecast.audit["cold_proxy"],
                    "solver": [
                        {k: s.get(k) for k in ("label", "rows", "iterations", "stop")}
                        for s in forecast.solver
                    ],
                    "raw_prior": universe.raw_receipt,
                    "silver_2025": universe.silver_receipt,
                    "reconciled_2026": universe.live_receipt,
                    "reconciled_dir": str(reconciled_dir),
                    "box_dir": str(box_dir),
                    "schedule_path": str(schedule_path),
                    "scheduled_games": scheduled[origin_day.isoformat()],
                    "feed_max_date": feed_max_date.isoformat() if feed_max_date else None,
                    "staleness_days": feed_staleness(origin_day, feed_max_date),
                    "universe_rows": int(len(universe.rows.y)),
                    "season_rows": int(len(universe.days)),
                    "fit_seconds": perf_counter() - t0,
                    "peak_rss_mib": _peak_memory_mib(),
                    "clock": "pregame: rows strictly before as_of_date; fit_through=as_of-1d",
                }
                path = write_live_origin(
                    out_root,
                    season=season,
                    day=origin_day,
                    forecast=forecast,
                    head=head,
                    config_hash=digest,
                    manifest_extra=extra,
                )
                results.append(
                    {
                        "origin": origin_day.isoformat(),
                        "directory": str(path),
                        "manifest_sha256": sha256_file(path / "manifest.json"),
                        "epm_v2_parquet_sha256": sha256_file(path / "epm_v2.parquet"),
                        "heads_parquet_sha256": sha256_file(path / "heads.parquet"),
                        "input_digest_sha256": input_digest_sha256,
                        "players": int(forecast.ratings[CANDIDATE.name].player_ids.size),
                    }
                )
            if day > requested[-1]:
                break
            universe.reveal(day, day + timedelta(days=1))
        if pending:
            raise ValueError(f"requested origins past the season calendar: {pending}")
    return {
        "version": VERSION,
        "season": season,
        "config_hash": digest,
        "method_digest": digest,
        "git": tree_state,
        "producer_tree_state": tree_state,
        "module_sha256": _module_sha256(),
        "input_digest_sha256": input_digest_sha256,
        "schedule_path": str(schedule_path),
        "frozen_configuration_sha256": frozen_hashes["epm_v2"],
        "origins": [r["origin"] for r in results],
        "results": results,
        "seconds": perf_counter() - started,
        "peak_rss_mib": _peak_memory_mib(),
        "output_root": str(out_root),
    }


# --- parity -------------------------------------------------------------------------------------


def compare_rating_fields(
    fresh_ids: NDArray[Any],
    fresh_o: NDArray[Any],
    fresh_d: NDArray[Any],
    frozen_ids: NDArray[Any],
    frozen_o: NDArray[Any],
    frozen_d: NDArray[Any],
) -> dict[str, Any]:
    """Per-field max |Δ| on common players plus roster symmetric-difference counts."""
    fresh = {
        int(p): (float(o), float(d))
        for p, o, d in zip(fresh_ids.tolist(), fresh_o.tolist(), fresh_d.tolist(), strict=True)
    }
    frozen = {
        int(p): (float(o), float(d))
        for p, o, d in zip(frozen_ids.tolist(), frozen_o.tolist(), frozen_d.tolist(), strict=True)
    }
    common = sorted(set(fresh) & set(frozen))
    deltas = {
        "o_impact": max((abs(fresh[p][0] - frozen[p][0]) for p in common), default=0.0),
        "d_impact": max((abs(fresh[p][1] - frozen[p][1]) for p in common), default=0.0),
        "total_impact": max(
            (abs((fresh[p][0] + fresh[p][1]) - (frozen[p][0] + frozen[p][1])) for p in common),
            default=0.0,
        ),
    }
    return {
        "common_players": len(common),
        "fresh_only_players": len(set(fresh) - set(frozen)),
        "frozen_only_players": len(set(frozen) - set(fresh)),
        "max_abs_delta": deltas,
    }


def parity_2025(
    data: Path,
    temp: Path,
    frozen_dir: Path,
    origin: date,
    *,
    repo: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Replay one 2025–26 origin through the generalized live path vs the frozen export."""
    check_freeze(repo)
    started = perf_counter()
    universe = LiveUniverse(data, temp, PARITY_SEASON)
    for day in calendar(universe):
        if day >= origin:
            break
        universe.reveal(day, day + timedelta(days=1))
    forecast, head = fit_live_day(universe, origin)
    rating = forecast.ratings[CANDIDATE.name]
    ratings = rating.rating
    with duckdb.connect() as conn:
        frozen = conn.execute(
            "SELECT player_id, o_impact, d_impact, total_impact FROM read_parquet(?) "
            "WHERE season = ? AND as_of_date = ? ORDER BY player_id",
            [str(frozen_dir / "epm_v2.parquet"), PARITY_SEASON, origin],
        ).fetchall()
        heads = conn.execute(
            f"SELECT level, {', '.join(GAMMA)}, cold_o, cold_d FROM read_parquet(?) "
            "WHERE model_id = 'epm_v2' AND season = ? AND as_of_date = ?",
            [str(frozen_dir / "heads.parquet"), PARITY_SEASON, origin],
        ).fetchall()
    if not frozen or len(heads) != 1:
        raise ValueError(f"frozen export has no origin {origin}")
    comparison = compare_rating_fields(
        rating.player_ids,
        ratings[:, 0],
        ratings[:, 1],
        np.array([r[0] for r in frozen]),
        np.array([r[1] for r in frozen]),
        np.array([r[2] for r in frozen]),
    )
    level_f, *gamma_f, cold_o_f, cold_d_f = heads[0]
    gamma_delta = {
        g: abs(float(head[g]) - float(f)) for g, f in zip(GAMMA, gamma_f[: len(GAMMA)], strict=True)
    }
    head_deltas = {
        "level": abs(float(head["level"]) - float(level_f)),
        "cold_o": abs(float(head["cold_o"]) - float(cold_o_f)),
        "cold_d": abs(float(head["cold_d"]) - float(cold_d_f)),
        "gamma_max_abs_delta": max(gamma_delta.values(), default=0.0),
        "gamma": gamma_delta,
    }
    passed = (
        comparison["fresh_only_players"] == 0
        and comparison["frozen_only_players"] == 0
        and all(v == 0.0 for v in comparison["max_abs_delta"].values())
        and head_deltas["level"] == 0.0
        and head_deltas["cold_o"] == 0.0
        and head_deltas["cold_d"] == 0.0
        and head_deltas["gamma_max_abs_delta"] == 0.0
    )
    return {
        "season": PARITY_SEASON,
        "origin": origin.isoformat(),
        "scored_rows": int(forecast.predictions.shape[0]),
        "comparison": comparison,
        "heads": head_deltas,
        "passed": passed,
        "seconds": perf_counter() - started,
        "peak_rss_mib": _peak_memory_mib(),
        "freeze_sha256": FREEZE_SHA256,
    }


# --- CLI ----------------------------------------------------------------------------------------


def _date_arg(text: str) -> date:
    return date.fromisoformat(text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=None, help="data root (default: <repo>/data)")
    parser.add_argument("--mode", choices=("live", "parity"), default="live")
    parser.add_argument(
        "--season", type=int, default=LIVE_SEASON, choices=(PARITY_SEASON, LIVE_SEASON)
    )
    parser.add_argument("--reconciled-dir", type=Path, default=None)
    parser.add_argument("--box-dir", type=Path, default=None)
    parser.add_argument("--schedule", type=Path, default=None)
    parser.add_argument("--origin", type=_date_arg, action="append", default=[])
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument("--frozen-dir", type=Path, default=None)
    parser.add_argument(
        "--parity-output", type=Path, default=None, help="JSON file (exclusive-create)"
    )
    args = parser.parse_args()
    data: Path = args.data if args.data is not None else REPO_ROOT / "data"
    reconciled_dir: Path = (
        args.reconciled_dir if args.reconciled_dir is not None else data / RECONCILED_REL
    )
    box_dir: Path = args.box_dir if args.box_dir is not None else data / BOX_REL
    schedule_path: Path = args.schedule if args.schedule is not None else data / SCHEDULE_REL
    if args.mode == "live":
        if args.output_root is None:
            raise SystemExit("--output-root is required in live mode")
        result = run_live(
            data,
            args.output_root,
            season=args.season,
            origins=list(args.origin),
            reconciled_dir=reconciled_dir,
            box_dir=box_dir,
            schedule_path=schedule_path,
        )
        print(json.dumps(result, indent=2, sort_keys=True))
        return
    if args.season != PARITY_SEASON or len(args.origin) != 1:
        raise SystemExit("parity mode needs --season 2025 and exactly one --origin")
    frozen_dir: Path = args.frozen_dir if args.frozen_dir is not None else data / FROZEN_2025_REL
    scratch_parent = (
        ensure_output_allowed(args.parity_output.parent)
        if args.parity_output is not None
        else data.parent
    )
    scratch_parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=scratch_parent, prefix=".epm-live-parity-") as temp:
        result = parity_2025(data, Path(temp), frozen_dir, args.origin[0])
    if args.parity_output is not None:
        target = ensure_output_allowed(args.parity_output)
        if target.exists():
            raise FileExistsError(target)
        write_json(target, result)
    print(json.dumps(result, indent=2, sort_keys=True))
    if not result["passed"]:
        raise SystemExit("2025 parity replay differs from the frozen export")


if __name__ == "__main__":
    main()
