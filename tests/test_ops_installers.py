"""Dry runs of the #931 installers. Nothing is copied or loaded."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).parents[1] / "scripts"
PREFIX = "com.basketball-intelligence-lab."


def install(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPTS / args[0]), *args[1:]],
        capture_output=True, text=True, check=False, env={**os.environ, **env},
    )  # fmt: skip


@pytest.mark.parametrize("job", ["ops-watchdog", "pit-archive", "capture-movement"])
def test_jobs_render_without_installing(tmp_path: Path, job: str) -> None:
    render, support = tmp_path / "render", tmp_path / "support dir"
    args = (job, "--live", "/live", "--store", "/store", "--support-dir", str(support))
    done = install("install_ops_launchd.sh", *args, "--render-dir", str(render))
    assert done.returncode == 0, done.stderr
    assert "dry run" in done.stdout and not support.exists()
    text = (render / f"{PREFIX}{job}.plist").read_bytes()
    plist = plistlib.loads(text)
    assert plist["Label"] == PREFIX + job and b"@" not in text
    assert "/store" in plist["ProgramArguments"] or job == "ops-watchdog"
    # Rendering again would overwrite it.
    again = install("install_ops_launchd.sh", *args, "--render-dir", str(render))
    assert again.returncode == 73


@pytest.mark.parametrize(
    "args", [("other",), ("ops-watchdog",), ("pit-archive", "--live", "/a"),
             ("ops-watchdog", "--live", "relative"), ("ops-watchdog", "--live", "/a/../b"),
             ("ops-watchdog", "--live")]
)  # fmt: skip
def test_bad_arguments_are_refused(args: tuple[str, ...]) -> None:
    assert install("install_ops_launchd.sh", *args).returncode in (64, 65)


@pytest.mark.skipif(sys.platform != "darwin", reason="plutil is part of macOS")
def test_isolation_only_plans_by_default(tmp_path: Path) -> None:
    plist = tmp_path / f"{PREFIX}a-job.plist"
    body = plistlib.dumps({"Label": PREFIX + "a-job", "ProgramArguments": ["/main/python", "x"]})
    plist.write_bytes(body)
    done = install("isolate_launchd_venv.sh", "a-job", LAUNCH_AGENTS=str(tmp_path))
    assert done.returncode == 0 and "/main/python" in done.stdout and "dry run" in done.stdout
    assert plist.read_bytes() == body
    assert install("isolate_launchd_venv.sh", "../x").returncode == 64
    assert install("isolate_launchd_venv.sh", "none", LAUNCH_AGENTS=str(tmp_path)).returncode == 66
