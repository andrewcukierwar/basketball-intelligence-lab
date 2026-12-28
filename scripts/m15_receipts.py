"""Read-only APEX T-0 file and timestamp audit. Never signs or selects forecasts."""

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from bil.evaluation.rfc3161_receipts import verify_receipt
from bil.live.tipoff import FRESH
from bil.models.apex.config import APEX_VERSION


def instant(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.utcoffset() is None:
        raise ValueError("timezone required")
    return dt


def inspect(path: Path, tips: dict[str, datetime]) -> str:
    raw = path.read_bytes()
    doc = json.loads(raw)
    gid = doc["game_id"]
    if gid not in tips:
        return "unexpected_game"
    if path.stem != f"{gid}-t0-{hashlib.sha256(raw).hexdigest()[:12]}":
        return "filename_mismatch"
    if doc["version"] != APEX_VERSION or doc["clock"] != "T-0_confirmed_lineups":
        return "wrong_clock_or_version"
    obs, made, tip = (instant(doc[k]) for k in ("observed_utc", "made_utc", "tip_utc"))
    if tip != tips[gid]:
        return "tip_mismatch"
    if not timedelta(0) <= made - obs <= FRESH or made >= tip:
        return "invalid_clock"
    signed, _ = verify_receipt(path.with_suffix(".tsr"), path)
    if path.read_bytes() != raw:
        return "changed_during_verification"
    if not made <= signed < tip:
        return "invalid_signature_time"
    return "timestamp_verified"


def audit(folder: Path, tips: dict[str, datetime]) -> dict[str, str]:
    # Group every public sidecar, including orphans. Ignore private staging directories.
    if folder.exists() and not folder.is_dir():
        raise NotADirectoryError(folder)
    stems = sorted({p.stem for p in folder.glob("*") if p.suffix in {".json", ".tsq", ".tsr"}})
    results: dict[str, str] = {}
    seen: set[str] = set()
    for stem in stems:
        gid = stem.partition("-t0-")[0]
        path = folder / (stem + ".json")
        try:
            files = [folder / (stem + s) for s in (".json", ".tsq", ".tsr")]
            if any(p.is_symlink() or not p.is_file() or not p.stat().st_size for p in files):
                status = "incomplete"
            else:
                status = inspect(path, tips)
        except (
            KeyError,
            TypeError,
            ValueError,
            OSError,
            OverflowError,
            subprocess.TimeoutExpired,
        ) as exc:
            status = f"invalid_{type(exc).__name__}"
        results[stem] = status
        if status == "timestamp_verified":
            seen.add(gid)
    for gid in sorted(tips.keys() - seen):
        results[f"game/{gid}"] = "no_verified_timestamp"
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("slate", type=Path, help="Independent JSON array of game_id and tip_utc")
    args = parser.parse_args()
    slate = json.loads(args.slate.read_text())
    if not isinstance(slate, list):
        raise ValueError("expected an array")
    tips: dict[str, datetime] = {}
    for row in slate:
        gid = row["game_id"]
        if not isinstance(gid, str) or not gid.isdigit() or gid in tips:
            raise ValueError("invalid or duplicate game")
        tips[gid] = instant(row["tip_utc"])
    results = audit(args.folder, tips)
    print(json.dumps({"expected_games": len(tips), "results": results}, sort_keys=True, indent=2))
    return int(any(status != "timestamp_verified" for status in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
