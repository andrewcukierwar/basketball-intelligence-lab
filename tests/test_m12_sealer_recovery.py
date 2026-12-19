"""Exercise the offline #724 command in a disposable, synthetic virtualenv."""

import json
import os
import subprocess
import sys
import venv
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/m12_sealer_recovery.py"


@pytest.fixture
def archive(tmp_path):
    runtime = tmp_path / "archived runtime"
    package = runtime / "src/bil"
    for name in ("", "models", "evaluation"):
        folder = package / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "__init__.py").touch()
    (runtime / "REVISION").write_text("a" * 40)
    (package / "evaluation/rfc3161_receipts.py").touch()
    (package / "models/availability_170_daily.py").write_text(
        """import sys
if __name__ == "__main__":
    if sys.argv[1:] == ["run", "--help"]:
        print("--availability-root")
    elif sys.argv[1:] == ["verify", "--help"]:
        print("--timestamp-sla-hours")
    else:
        raise SystemExit("unsafe invocation")
"""
    )
    return runtime


def _invoke(python, archive, *args, **env):
    return subprocess.run(
        [python, "-I", "-B", SCRIPT, "--runtime", archive, *args],
        env={**os.environ, **env},
        capture_output=True,
        text=True,
        check=False,
    )


def test_probe_fails_without_dependencies_even_if_on_pythonpath_then_checks_both_clis(
    tmp_path,
    archive,
):
    target = tmp_path / "isolated env"
    venv.EnvBuilder(with_pip=False, symlinks=True).create(target)
    python = target / "bin/python"
    site = Path(
        subprocess.check_output(
            [python, "-I", "-B", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
            text=True,
        ).strip()
    )
    injected = tmp_path / "other"
    injected.mkdir()
    for name in ("numpy", "duckdb", "pypdf", "scipy"):
        (injected / f"{name}.py").write_text("__version__ = 'test'")
    failed = _invoke(python, archive, "--check", PYTHONPATH=str(injected))
    assert failed.returncode == 2 and "numpy" in failed.stderr
    assert not failed.stdout

    for path in injected.iterdir():
        path.rename(site / path.name)
    ok = _invoke(python, archive, "--check")
    assert ok.returncode == 0, ok.stderr
    assert json.loads(ok.stdout)["status"] == "offline_imports_and_cli_ok"
    assert not list(archive.rglob("__pycache__"))
    module = archive / "src/bil/models/availability_170_daily.py"
    module.write_text(module.read_text().replace("--timestamp-sla-hours", "--bad"))
    bad_cli = _invoke(python, archive, "--check")
    assert bad_cli.returncode == 2 and "unexpected verify" in bad_cli.stderr


def test_prepare_uses_lock_offline_and_refuses_reuse(tmp_path, archive):
    target = tmp_path / "sealer env"
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\necho "$UV_PROJECT_ENVIRONMENT|$VIRTUAL_ENV|$@"\nexit 7\n')
    uv.chmod(0o700)
    env = {"PATH": str(tmp_path), "VIRTUAL_ENV": "/must-not-use"}
    failed = _invoke(sys.executable, archive, "--prepare", target, **env)
    assert failed.returncode == 2
    assert failed.stdout.startswith(f"{target.resolve()}||sync --locked --offline")
    assert "--no-python-downloads" in failed.stdout and "--no-install-project" in failed.stdout
    assert all(f"--extra {name}" in failed.stdout for name in ("pilot", "rapm", "availability"))
    for forbidden in (target, archive / "inside", SCRIPT.parent / "inside"):
        refused = _invoke(sys.executable, archive, "--prepare", forbidden, **env)
        assert refused.returncode == 2 and not refused.stdout
