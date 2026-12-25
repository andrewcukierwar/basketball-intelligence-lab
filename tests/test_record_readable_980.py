"""The approved local gate does not backfill, retry successes or touch expired data."""

import json
import runpy
from datetime import date
from pathlib import Path

import pytest


def test_only_new_complete_current_refreshes(tmp_path, monkeypatch):
    tick = runpy.run_path(str(Path(__file__).parents[1] / "scripts/record_readable_980.py"))["tick"]
    marker = tmp_path / "last"
    out = tmp_path / "records"
    day = date(2027, 4, 11)
    args = tmp_path, tmp_path, out, marker
    assert tick(*args, date(2027, 4, 12)) == "expired"
    with pytest.raises(FileNotFoundError):
        tick(*args, day)
    out.mkdir()
    latest = {
        "day": str(day),
        "manifest_sha256": "sha",
        "folder": "exports/2027-04-11/20270411T160805Z-refresh",
    }
    (tmp_path / "latest.json").write_text(json.dumps(latest))
    assert tick(*args, date(2027, 4, 10)) == "no current slate"
    assert tick(*args, day) == "waiting for matching v2"
    archive = tmp_path / "recorded" / str(day) / "refresh-20270411T160805Z.json"
    archive.parent.mkdir(parents=True)
    archive.touch()
    monkeypatch.setitem(tick.__globals__, "capture", lambda *a: a[-2:])
    assert tick(*args, day) == (archive.stem, "sha")
    marker.write_text("sha")
    assert tick(*args, day) == "already processed"


def test_expiry_retires_only_own_service(monkeypatch):
    import os
    import subprocess
    import sys

    gate = runpy.run_path(str(Path(__file__).parents[1] / "scripts/record_readable_980.py"))
    main = gate["main"]
    label = gate["LABEL"]
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, check: calls.append(args))
    monkeypatch.setitem(main.__globals__, "tick", lambda *_: "expired")
    monkeypatch.setattr(sys, "argv", ["gate", "root", "lab", "out", "state", "--end", "2027-04-11"])
    monkeypatch.setenv("XPC_SERVICE_NAME", "not-this-agent")
    main()
    assert not calls
    monkeypatch.setenv("XPC_SERVICE_NAME", label)
    main()
    assert calls == [
        ["/bin/launchctl", action, f"gui/{os.getuid()}/{label}"]
        for action in ("disable", "bootout")
    ]
    sys.argv[-1] = "2027-04-12"
    with pytest.raises(ValueError):
        main()
