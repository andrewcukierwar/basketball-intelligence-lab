"""Keep every file the live runner downloaded, before its 7-day pruning removes them (#931).

SportsDataverse overwrites its season files, so an earlier version exists nowhere once the runner
has pruned its own copy. This copies each finished capture (``runs/<day>/<run>/capture``) into a
store that never changes a file: ``objects/<sha256[:2]>/<sha256>.parquet``, once per content, and
``captures/<day>/<run>.json``, the capture's receipts (address, digest, retrieval time). It asks no
host for anything, and reads the runner's folders only.

What the runner itself discards is not kept: when upstream is not ready yet, it deletes that
download at once and tries again later. Each run also checks every file in the store.

    python3 -I scripts/pit_archive.py --runs LIVE/runs --store STORE
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

SHA256 = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[a-z0-9_]+")


def digest(path: Path) -> str:
    found = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            found.update(block)
    return found.hexdigest()


def _place(target: Path, body: bytes) -> None:
    """Write ``body`` as ``target`` in one step. An existing file is never replaced."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".new-")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(temporary, 0o444)
        os.link(temporary, target)
    finally:
        os.unlink(temporary)


def archive_one(capture: Path, store: Path) -> int:
    """Archive one capture folder. Returns the bytes added."""
    raw = (capture / "capture.json").read_bytes()
    receipts = json.loads(raw)
    if not isinstance(receipts, dict) or not receipts:
        raise ValueError("the receipt names no files")
    if {f"{name}.parquet" for name in receipts} != {p.name for p in capture.glob("*.parquet")}:
        raise ValueError("the receipt does not name the files that are there")
    added = 0
    for name, receipt in sorted(receipts.items()):
        want = str(receipt["sha256"])
        if not SHA256.fullmatch(want) or not NAME.fullmatch(name):
            raise ValueError(f"malformed receipt for {name!r}")
        target = store / "objects" / want[:2] / f"{want}.parquet"
        if target.exists():
            continue
        body = (capture / f"{name}.parquet").read_bytes()
        if hashlib.sha256(body).hexdigest() != want:
            raise ValueError(f"{name} is not what was downloaded")
        _place(target, body)
        added += len(body)
    # Last, so a listed capture always has all of its files.
    _place(store / "captures" / capture.parent.parent.name / f"{capture.parent.name}.json", raw)
    return added


def archive(runs: Path, store: Path) -> dict[str, Any]:
    """Archive every finished capture that the store does not list yet."""
    new, added, failed = [], 0, []
    for receipt in sorted(runs.glob("*/*/capture/capture.json")):
        run = receipt.parent.parent
        if (store / "captures" / run.parent.name / f"{run.name}.json").exists():
            continue
        try:
            added += archive_one(receipt.parent, store)
            new.append(run.name)
        except (OSError, ValueError, KeyError, TypeError) as error:
            # The runner may be pruning it, and one bad folder must not stop the others.
            failed.append(f"{run.name}: {error}")
    failed += [f"damaged: {p.name}" for p in damaged(store)]
    return {"archived": new, "bytes_added": added, "failed": failed}


def damaged(store: Path) -> list[Path]:
    """Stored files whose content no longer matches their name."""
    return [p for p in sorted((store / "objects").glob("*/*.parquet")) if digest(p) != p.stem]


def main() -> int:
    cli = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    cli.add_argument("--runs", type=Path, required=True)
    cli.add_argument("--store", type=Path, required=True)
    args = cli.parse_args()
    if not args.runs.is_dir():
        raise SystemExit(f"no such folder: {args.runs}")
    result = archive(args.runs, args.store)
    print(json.dumps(result))
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
