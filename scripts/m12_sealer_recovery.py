"""Prepare a new offline #678 environment or check the invoking Python against the archive.

Run with python -I -B. Nothing here installs, schedules or runs the sealer.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SEALER = "bil.models.availability_170_daily"


def prepare(runtime: Path, target: Path) -> None:
    # Never sync into an existing environment (including a symlink to one).
    if target.is_symlink() or not target.is_absolute():
        raise ValueError("supply a new absolute environment path, not a symlink")
    target = target.resolve()
    if target.is_relative_to(runtime) or any((p / ".git").exists() for p in target.parents):
        raise ValueError("prepare outside the checkout and runtime")
    target.mkdir(mode=0o700)
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(target)}
    env.pop("VIRTUAL_ENV", None)
    subprocess.run(
        [
            "uv",
            "sync",
            "--locked",
            "--offline",
            "--no-python-downloads",
            "--no-install-project",
            "--link-mode",
            "copy",
            "--extra",
            "pilot",
            "--extra",
            "rapm",
            "--extra",
            "availability",
        ],
        cwd=REPO,
        env=env,
        check=True,
    )
    subprocess.run(
        [
            target / "bin/python",
            "-I",
            "-B",
            Path(__file__).resolve(),
            "--runtime",
            runtime,
            "--check",
        ],
        check=True,
    )


def check(runtime: Path) -> None:
    # Use the archive alone. Neither the checkout nor #55's injected PDF tree
    # should satisfy missing imports in this interpreter.
    if not sys.flags.isolated or not sys.dont_write_bytecode:
        raise ValueError("invoke the selected Python with -I -B")
    if sys.version_info < (3, 11) or sys.prefix == sys.base_prefix:
        raise ValueError("a Python >=3.11 virtual environment is required")
    src = runtime / "src"
    sys.path.insert(0, str(src))
    versions = {}
    for name in ("numpy", "duckdb", "pypdf", "scipy"):
        module = importlib.import_module(name)
        if not module.__file__ or not Path(module.__file__).resolve().is_relative_to(
            Path(sys.prefix).resolve()
        ):
            raise ValueError(f"{name} came from outside this virtual environment")
        versions[name] = module.__version__
    for name in (SEALER, "bil.evaluation.rfc3161_receipts"):
        module = importlib.import_module(name)
        expected = src.joinpath(*name.split(".")).with_suffix(".py")
        if not module.__file__ or Path(module.__file__).resolve() != expected:
            raise ValueError(f"{name} did not load from the requested archive")
    # argparse help reaches both parsers without evaluating a game or contacting a TSA.
    for command, flag in (("run", "--availability-root"), ("verify", "--timestamp-sla-hours")):
        help_text = subprocess.check_output(
            [sys.executable, "-B", "-s", "-P", "-m", SEALER, command, "--help"],
            cwd=runtime,
            env={"PATH": os.defpath, "PYTHONPATH": str(src)},
            text=True,
        )
        if flag not in help_text:
            raise ValueError(f"unexpected {command} CLI help")
    print(
        json.dumps(
            {
                "status": "offline_imports_and_cli_ok",
                "python": sys.executable,
                "revision": (runtime / "REVISION").read_text().strip(),
                "checkout_uv_lock_sha256": hashlib.sha256(
                    (REPO / "uv.lock").read_bytes()
                ).hexdigest(),
                "versions": versions,
            },
            sort_keys=True,
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="installed #678 archive")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--prepare", type=Path, help="new external environment, parent must exist")
    mode.add_argument("--check", action="store_true", help="check the invoking Python only")
    args = parser.parse_args()
    try:
        runtime = args.runtime.resolve(strict=True)
        if (
            not (runtime / "src/bil/models/availability_170_daily.py").is_file()
            or not (runtime / "REVISION").is_file()
        ):
            raise ValueError("expected the archived #678 runtime with REVISION")
        if not re.fullmatch("[0-9a-f]{40}", (runtime / "REVISION").read_text().strip()):
            raise ValueError("expected the full archived #678 git revision")
        if args.prepare is not None:
            prepare(runtime, args.prepare)
        else:
            check(runtime)
    except (
        AttributeError,
        ImportError,
        OSError,
        SyntaxError,
        ValueError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"offline sealer check failed ({sys.executable}): {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
