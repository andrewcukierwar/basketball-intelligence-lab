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


def test_a_bad_capture_is_reported_and_stops_no_other(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    (capture(runs, "nightly-1", pbp=b"PAR1") / "pbp.parquet").write_bytes(b"other")
    (capture(runs, "nightly-2", pbp=b"PAR1") / "pbp.parquet").unlink()
    digest = hashlib.sha256(b"PAR1").hexdigest()
    bad: list[Any] = [[], {}, {"../x": {"sha256": digest}}, {"pbp": digest}, {"pbp": {}}]
    for n, receipt in enumerate(bad, 3):
        (capture(runs, f"nightly-{n}", pbp=b"PAR1") / "capture.json").write_text(
            json.dumps(receipt)
        )
    capture(runs, "nightly-9", pbp=b"PAR1 good")
    done = pit.archive(runs, store)
    assert done["archived"] == ["nightly-9"] and len(done["failed"]) == 7
    assert [p.stem for p in (store / "captures").rglob("*.json")] == ["nightly-9"]


def test_a_damaged_or_lost_file_is_restored_while_the_runner_has_it(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    first = capture(runs, "nightly-1", pbp=b"PAR1")
    pit.archive(runs, store)
    [kept] = (store / "objects").rglob("*.parquet")
    assert kept.stat().st_mode & 0o222 == 0

    def damage() -> None:
        kept.chmod(0o644)
        kept.write_bytes(b"rot")

    for harm in (damage, kept.unlink):
        harm()
        done = pit.archive(runs, store)
        assert done == {"archived": ["nightly-1"], "bytes_added": 4, "failed": []}
        assert kept.read_bytes() == b"PAR1"
    # Once the runner has pruned its copy, only a report is possible, every time.
    for path in first.iterdir():
        path.unlink()
    for harm in (damage, kept.unlink):
        harm()
        assert pit.archive(runs, store)["failed"] == ["nightly-1 has lost pbp"]


def test_a_new_capture_never_relies_on_a_damaged_file(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    capture(runs, "nightly-1", pbp=b"PAR1")
    pit.archive(runs, store)
    [kept] = (store / "objects").rglob("*.parquet")
    kept.chmod(0o644)
    kept.write_bytes(b"rot")
    (runs / "2026-12-24/nightly-1/capture/capture.json").unlink()
    capture(runs, "nightly-2", pbp=b"PAR1")
    assert pit.archive(runs, store)["failed"] == [] and kept.read_bytes() == b"PAR1"


def test_one_unreadable_or_misplaced_file_stops_no_other(tmp_path: Path) -> None:
    runs, store = tmp_path / "runs", tmp_path / "store"
    capture(runs, "nightly-1", pbp=b"PAR1 one", bio=b"PAR1 bio")
    pit.archive(runs, store)
    one, bio = (
        pit._object(store, hashlib.sha256(b).hexdigest()) for b in (b"PAR1 one", b"PAR1 bio")
    )
    one.chmod(0)
    (store / "objects/zz").mkdir()
    bio.rename(store / "objects/zz" / bio.name)
    capture(runs, "nightly-2", pbp=b"PAR1 two")
    done = pit.archive(runs, store)
    assert done["archived"] == ["nightly-1", "nightly-2"] and not done["failed"]
    assert one.read_bytes() == b"PAR1 one" and bio.read_bytes() == b"PAR1 bio"


def test_unreadable_runs_dir_raises_permission_error(tmp_path: Path) -> None:
    import os

    import pytest

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root bypasses chmod 000")
    runs, store = tmp_path / "runs", tmp_path / "store"
    capture(runs, "nightly-1", pbp=b"PAR1")
    runs.chmod(0)
    try:
        with pytest.raises(PermissionError):
            pit.archive(runs, store)
    finally:
        runs.chmod(0o755)
