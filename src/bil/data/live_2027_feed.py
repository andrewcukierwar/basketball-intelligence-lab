"""Daily 2026-27 live feed rebuild (#675, parent #668).

Wraps the existing #303/#304 builders in one fail-closed pipeline:

1. ``build_espn_box_crosswalk`` from a ``postgame_github`` capture manifest
   (the latest capture in the store by default);
2. assert the crosswalk identity contract (see :func:`assert_crosswalk_exact`)
   before any reconciled row is built;
3. ``build_reconciled_2027_silver`` against that crosswalk;
4. load check through ``load_reconciled_2027_season_load``.

Outputs land in a NEW date-stamped directory created exclusively
(``<output-root>/<capture-date>/`` by default, containing ``crosswalk/``,
``reconciled/`` and a ``receipt.json``). An existing output directory is
refused, never overwritten. The receipt records the input manifest SHA-256,
every output file SHA-256 (re-hashed), game counts, the maximum reconciled
game date and the quarantine count.

Both builders and the season loader are imported, not copied: this module
adds orchestration, the crosswalk assertion and provenance only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data.espn_box_crosswalk import build_espn_box_crosswalk
from bil.data.live_2027_reconciled import (
    build_reconciled_2027_silver,
    load_reconciled_2027_season_load,
)
from bil.data.live_2027_silver import latest_postgame_github_manifest
from bil.data.live_silver_bridge import _write_json_atomic
from bil.data.pilot_sources import sha256_file

VERSION = "live-2027-feed-issue-675-v1"
REPO_ROOT = Path(__file__).resolve().parents[3]
RECEIPT_NAME = "receipt.json"
# Documented admitted player-crosswalk statuses: only ``exact`` admits a
# player into the canonical logs. Any other status fails the rebuild closed.
ADMITTED_PLAYER_STATUSES: frozenset[str] = frozenset({"exact"})

_CAPTURE_DIR_RE = re.compile(r"^(\d{4})(\d{2})(\d{2})T\d{6}Z$")
_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


class LiveFeedError(RuntimeError):
    """The live feed rebuild cannot proceed or failed verification."""


def capture_date_stamp(manifest_path: Path, manifest: Mapping[str, Any]) -> str:
    """Date stamp (``YYYY-MM-DD``) for a capture manifest.

    Prefers the manifest's ``captured_utc`` date; falls back to the capture
    directory name (``YYYYMMDDTHHMMSSZ``). Anything else fails closed.
    """
    captured = manifest.get("captured_utc")
    if isinstance(captured, str):
        match = _DATE_PREFIX_RE.match(captured)
        if match:
            return date.fromisoformat(match.group(1)).isoformat()
    match = _CAPTURE_DIR_RE.match(manifest_path.parent.name)
    if match:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
    raise LiveFeedError(
        f"cannot derive a capture date stamp from manifest {manifest_path} "
        f"(captured_utc={captured!r})"
    )


def assert_crosswalk_exact(
    player_statuses: Sequence[str],
    game_rows: Sequence[tuple[str, bool]],
) -> dict[str, Any]:
    """Assert the #675 crosswalk identity contract; return status counts.

    Contract (documented admitted statuses):

    - ``player_crosswalk.parquet``: EVERY row must have
      ``match_status == "exact"`` (the only admitted player status).
    - ``game_crosswalk.parquet``: every *admitted* game row
      (``admitted == true``) must have ``match_status == "exact"``.
      Non-admitted game rows never enter the canonical logs or the
      reconciled silver; they are counted in the receipt, not admitted.

    Any violation raises :class:`LiveFeedError` before the reconciled
    silver is built.
    """
    if not player_statuses:
        raise LiveFeedError("player_crosswalk.parquet has no rows (empty crosswalk)")
    player_counts: Counter[str] = Counter(player_statuses)
    bad_players = {
        status: count
        for status, count in sorted(player_counts.items())
        if status not in ADMITTED_PLAYER_STATUSES
    }
    if bad_players:
        raise LiveFeedError(
            f"player_crosswalk.parquet has non-admitted match_status rows: {bad_players}"
        )
    admitted_counts: Counter[str] = Counter()
    non_admitted_counts: Counter[str] = Counter()
    for status, admitted in game_rows:
        (admitted_counts if admitted else non_admitted_counts)[status] += 1
    bad_games = {
        status: count for status, count in sorted(admitted_counts.items()) if status != "exact"
    }
    if bad_games:
        raise LiveFeedError(
            f"game_crosswalk.parquet has admitted rows with non-exact match_status: {bad_games}"
        )
    return {
        "player_status_counts": dict(sorted(player_counts.items())),
        "admitted_game_status_counts": dict(sorted(admitted_counts.items())),
        "non_admitted_game_status_counts": dict(sorted(non_admitted_counts.items())),
        "non_admitted_game_rows": int(sum(non_admitted_counts.values())),
    }


def _ensure_output_allowed(output_dir: Path) -> Path:
    """Resolve ``output_dir`` and refuse in-repo paths outside ``data/``."""
    resolved = output_dir.resolve()
    try:
        relative = resolved.relative_to(REPO_ROOT)
    except ValueError:
        return resolved
    if relative.parts and relative.parts[0] == "data":
        return resolved
    raise LiveFeedError(
        f"refusing output path inside the code tree outside data/: {resolved} "
        f"(repo root {REPO_ROOT}); pass a data/ path or an external directory"
    )


def _read_crosswalk_statuses(crosswalk_dir: Path) -> tuple[list[str], list[tuple[str, bool]]]:
    player_path = crosswalk_dir / "player_crosswalk.parquet"
    game_path = crosswalk_dir / "game_crosswalk.parquet"
    for path in (player_path, game_path):
        if not path.is_file():
            raise LiveFeedError(f"missing crosswalk output: {path}")
    with duckdb.connect() as conn:
        player_rows = conn.execute(
            "SELECT match_status FROM read_parquet(?)", [str(player_path)]
        ).fetchall()
        game_rows = conn.execute(
            "SELECT match_status, admitted FROM read_parquet(?)", [str(game_path)]
        ).fetchall()
    player_statuses = [str(row[0]) for row in player_rows]
    games = [(str(row[0]), bool(row[1])) for row in game_rows]
    return player_statuses, games


def _collect_output_hashes(
    crosswalk_dir: Path,
    crosswalk_manifest: Mapping[str, Any],
    reconciled_dir: Path,
    reconciled_manifest: Mapping[str, Any],
) -> dict[str, Any]:
    """Re-hash every manifest-listed output file; fail closed on mismatch."""
    collected: dict[str, Any] = {}
    for label, directory, manifest in (
        ("crosswalk", crosswalk_dir, crosswalk_manifest),
        ("reconciled", reconciled_dir, reconciled_manifest),
    ):
        outputs = manifest.get("outputs")
        if not isinstance(outputs, Mapping) or not outputs:
            raise LiveFeedError(f"{label} manifest lists no outputs")
        for name, record in sorted(outputs.items()):
            path = directory / str(name)
            if not path.is_file():
                raise LiveFeedError(f"manifest-listed output is missing: {path}")
            actual = sha256_file(path)
            expected = record.get("sha256") if isinstance(record, Mapping) else None
            if not isinstance(expected, str) or not expected:
                raise LiveFeedError(f"manifest lists no sha256 for {label}/{name}")
            if actual != expected:
                raise LiveFeedError(
                    f"output SHA-256 mismatch for {path}: {actual} != manifest {expected}"
                )
            entry: dict[str, Any] = {"sha256": actual}
            if isinstance(record, Mapping) and record.get("rows") is not None:
                entry["rows"] = int(record["rows"])
            collected[f"{label}/{name}"] = entry
    return collected


def build_live_feed(
    store: Path,
    output_dir: Path,
    *,
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Rebuild the 2026-27 live feed into a NEW ``output_dir``; return the receipt.

    ``output_dir`` must not already exist (exclusive-create). On failure the
    partially built directory is left in place without a ``receipt.json`` —
    its absence is the fail-closed signal; remove it manually before retry.
    """
    mpath = (manifest_path or latest_postgame_github_manifest(store)).resolve()
    if not mpath.is_file():
        raise LiveFeedError(f"capture manifest not found: {mpath}")
    capture_manifest: dict[str, Any] = json.loads(mpath.read_text(encoding="utf-8"))
    stamp = capture_date_stamp(mpath, capture_manifest)

    out = _ensure_output_allowed(output_dir)
    if out.exists():
        raise LiveFeedError(f"output directory already exists (refusing overwrite): {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=False, exist_ok=False)
    crosswalk_dir = out / "crosswalk"
    reconciled_dir = out / "reconciled"

    crosswalk_manifest = build_espn_box_crosswalk(store, crosswalk_dir, manifest_path=mpath)
    player_statuses, game_rows = _read_crosswalk_statuses(crosswalk_dir)
    # The parquet is authoritative; the manifest counts must agree with it.
    manifest_player_counts = (crosswalk_manifest.get("player_reconciliation") or {}).get(
        "status_counts"
    ) or {}
    parquet_player_counts = dict(sorted(Counter(player_statuses).items()))
    if dict(manifest_player_counts) != parquet_player_counts:
        raise LiveFeedError(
            "crosswalk manifest player status counts disagree with "
            f"player_crosswalk.parquet: {dict(manifest_player_counts)} != {parquet_player_counts}"
        )
    # NB5 (#675 r1): game reconciliation counts get the same cross-check.
    manifest_game_counts = (crosswalk_manifest.get("game_reconciliation") or {}).get(
        "status_counts"
    )
    parquet_game_counts = dict(sorted(Counter(status for status, _ in game_rows).items()))
    if (
        not isinstance(manifest_game_counts, Mapping)
        or dict(manifest_game_counts) != parquet_game_counts
    ):
        raise LiveFeedError(
            "crosswalk manifest game status counts disagree with "
            f"game_crosswalk.parquet: {manifest_game_counts} != {parquet_game_counts}"
        )
    crosswalk_assert = assert_crosswalk_exact(player_statuses, game_rows)

    reconciled_manifest = build_reconciled_2027_silver(
        store, crosswalk_dir, reconciled_dir, manifest_path=mpath
    )
    load = load_reconciled_2027_season_load(reconciled_dir)
    game_ids = load.data["game_id"].astype(str)
    accepted_games = int(np.unique(game_ids).size)
    max_game_date = load.data["game_date"].astype("datetime64[D]").max().astype("datetime64[D]")
    max_game_date_str = str(max_game_date)[:10]

    reconciliation = reconciled_manifest["reconciliation"]
    receipt: dict[str, Any] = {
        "version": VERSION,
        "issue": "#675",
        "parent_issue": "#668",
        "built_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "capture_date_stamp": stamp,
        "capture_manifest": str(mpath),
        "capture_manifest_sha256": sha256_file(mpath),
        "crosswalk_dir": str(crosswalk_dir),
        "reconciled_dir": str(reconciled_dir),
        "crosswalk_assert": crosswalk_assert,
        "game_counts": {
            "player_crosswalk_rows": len(player_statuses),
            "game_crosswalk_rows": len(game_rows),
            "admitted_games": int(
                (crosswalk_manifest.get("game_reconciliation") or {}).get("admitted_games", 0)
            ),
            "feed_games": int(reconciliation["feed_games"]),
            "accepted_games": int(reconciliation["accepted_games"]),
            "quarantined_games": int(reconciliation["quarantined_games"]),
            "reconciled_rows": int(load.data["model_points"].size),
        },
        "max_game_date": max_game_date_str,
        "max_game_date_crosswalk": (crosswalk_manifest.get("clocks") or {}).get("max_game_date"),
        "min_game_date_crosswalk": (crosswalk_manifest.get("clocks") or {}).get("min_game_date"),
        "season_load_check": {
            "season": load.season,
            "games": accepted_games,
            "rows": int(load.data["model_points"].size),
            "max_game_date": max_game_date_str,
        },
        "outputs": _collect_output_hashes(
            crosswalk_dir, crosswalk_manifest, reconciled_dir, reconciled_manifest
        ),
    }
    _write_json_atomic(out / RECEIPT_NAME, receipt)
    return receipt


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Daily 2026-27 live feed rebuild (#675)")
    subparsers = parser.add_subparsers(dest="command", required=True)
    rebuild = subparsers.add_parser(
        "rebuild", help="Rebuild crosswalk + reconciled silver from a postgame_github capture"
    )
    rebuild.add_argument(
        "--store",
        type=Path,
        default=REPO_ROOT / "data" / "raw" / "local-captures",
        help="local_capture store holding captures/postgame_github",
    )
    rebuild.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="Explicit postgame_github manifest.json (defaults to latest in store)",
    )
    rebuild.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="New output directory (exclusive-create)",
    )
    rebuild.add_argument(
        "--output-root",
        type=Path,
        default=REPO_ROOT / "data" / "processed" / "2026-27" / "live-feed-v1",
        help="Root under which <capture-date>/ is created when --output-dir is omitted",
    )
    args = parser.parse_args(argv)
    if args.command == "rebuild":
        if args.output_dir is not None:
            output_dir = args.output_dir
        else:
            mpath = args.manifest or latest_postgame_github_manifest(args.store)
            manifest = json.loads(Path(mpath).read_text(encoding="utf-8"))
            output_dir = args.output_root / capture_date_stamp(Path(mpath), manifest)
        receipt = build_live_feed(args.store, output_dir, manifest_path=args.manifest)
        print(
            json.dumps(
                {
                    "version": receipt["version"],
                    "capture_date_stamp": receipt["capture_date_stamp"],
                    "capture_manifest_sha256": receipt["capture_manifest_sha256"],
                    "game_counts": receipt["game_counts"],
                    "max_game_date": receipt["max_game_date"],
                    "receipt": str(output_dir.resolve() / RECEIPT_NAME),
                },
                indent=2,
            )
        )
        return 0
    parser.error(f"unknown command {args.command!r}")  # pragma: no cover
    return 2  # pragma: no cover


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
