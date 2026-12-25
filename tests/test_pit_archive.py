"""The point-in-time archive of the live runner's downloads (#931)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).parents[1] / "scripts/pit_archive.py"
spec = importlib.util.spec_from_file_location("pit_archive", SCRIPT)
assert spec is not None and spec.loader is not None
pit: Any = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pit)


def capture(runs: Path, run: str, **files: bytes) -> Path:
    folder = runs / "2026-12-24" / run / "capture"
    folder.mkdir(parents=True)
    for name, body in files.items():
        (folder / f"{name}.parquet").write_bytes(body)
    receipts = {n: {"sha256": hashlib.sha256(b).hexdigest()} for n, b in files.items()}
    (folder / "capture.json").write_text(json.dumps(receipts))
    return folder


def test_each_content_is_kept_once_and_outlives_the_run(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    first = capture(runs, "nightly-1", pbp=b"PAR1 one", bio=b"PAR1 same")
    capture(runs, "nightly-2", pbp=b"PAR1 two", bio=b"PAR1 same")
    done = pit.archive(runs, store)
    assert done["archived"] == ["nightly-1", "nightly-2"] and not done["failed"]
    assert len(list((store / "objects").rglob("*.parquet"))) == 3
    assert not list(store.rglob(".new-*"))
    raw = (first / "capture.json").read_bytes()
    assert (store / "captures/2026-12-24/nightly-1.json").read_bytes() == raw
    # The runner prunes its copy; the archive keeps it, and a second pass adds nothing.
    for path in first.iterdir():
        path.unlink()
    assert pit.archive(runs, store) == {"archived": [], "bytes_added": 0, "failed": []}


def test_a_changed_or_missing_file_is_reported_and_never_listed(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    (capture(runs, "nightly-1", pbp=b"PAR1") / "pbp.parquet").write_bytes(b"other")
    (capture(runs, "nightly-2", pbp=b"PAR1") / "pbp.parquet").unlink()
    capture(runs, "nightly-3", pbp=b"PAR1 good")
    done = pit.archive(runs, store)
    assert done["archived"] == ["nightly-3"] and len(done["failed"]) == 2
    assert [p.stem for p in (store / "captures").rglob("*.json")] == ["nightly-3"]


def test_a_receipt_cannot_name_a_path_outside_its_folder(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    folder = capture(runs, "nightly-1", pbp=b"PAR1")
    digest = hashlib.sha256(b"PAR1").hexdigest()
    (folder / "capture.json").write_text(json.dumps({"../x": {"sha256": digest}}))
    assert len(pit.archive(runs, store)["failed"]) == 1
