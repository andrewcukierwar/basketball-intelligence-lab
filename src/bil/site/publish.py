"""Pack the site for Render: pages, server and the newest data in one folder (#874).

``python -m bil.site.publish --live LIVE --web WEB --out BUNDLE`` makes the folder. It holds only the
files named here and one site edition. Salaries, raw data and model files are never copied. With
``--push REMOTE`` the folder replaces everything on that private repository's ``main`` branch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

SERVER = ("api.py", "hosted.py", "invented.py", "loader.py", "llms.md")
SHARED = (
    "__init__.py",
    "inplay.py",
    "inplay.json",
    "props.py",
    "roster.py",
    "scale.py",
    "scenario.py",
)
REQUIREMENTS = ("fastapi", "uvicorn")
BLUEPRINT = """\
services:
  - type: web
    name: bill
    runtime: python
    plan: free
    rootDir: web
    buildCommand: pip install -r requirements.txt
    startCommand: uvicorn hosted:app --host 0.0.0.0 --port $PORT
    healthCheckPath: /healthz
    envVars:
      - key: BILL_LIVE
        value: ../live
      - key: PYTHON_VERSION
        value: 3.12.11
      - key: BILL_PASSWORD
        sync: false
"""


def _edition(live: Path) -> Path:
    """The newest edition, with every file checked against its list."""
    folder = live / "site" / json.loads((live / "site/latest.json").read_text())["folder"]
    about = json.loads((folder / "edition.json").read_text())
    listed = (folder / "files.json").read_bytes()
    if about["synthetic"] or hashlib.sha256(listed).hexdigest() != about["files_sha256"]:
        raise ValueError("the newest site data is invented or was changed")
    for name, digest in json.loads(listed).items():
        if hashlib.sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} was changed")
    return folder


def bundle(live: Path, web: Path, out: Path) -> Path:
    """Write the folder. ``out`` must not exist."""
    edition = _edition(live)
    schema = f'SCHEMA = "{json.loads((edition / "edition.json").read_text())["schema"]}"'
    if schema not in (web / "loader.py").read_text():
        raise ValueError("the server and the site data have different schemas")
    out.mkdir(parents=True)
    (out / "web").mkdir()
    shared = out / "src/bil/site"
    shared.mkdir(parents=True)
    for name in SERVER:
        shutil.copy(web / name, out / "web" / name)
    shutil.copytree(web / "dist", out / "web/dist")
    package = Path(__file__).parent
    for name in SHARED:
        shutil.copy(package / name, shared / name)
    (out / "src/bil/__init__.py").write_text("")
    pinned = (web / "requirements.txt").read_text().splitlines()
    kept = [line for line in pinned if line.split("==")[0] in REQUIREMENTS]
    (out / "web/requirements.txt").write_text("\n".join(kept) + "\n")
    data = out / "live/site" / edition.name
    data.mkdir(parents=True)
    listed = json.loads((edition / "files.json").read_text())
    for name in ("edition.json", "files.json", *listed):
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(edition / name, data / name)
    (out / "live/site/latest.json").write_text(json.dumps({"folder": edition.name}))
    (out / "render.yaml").write_text(BLUEPRINT)
    return out


def push(folder: Path, remote: str) -> None:
    """Replace the private repository's only commit. It keeps no history of the data."""

    def git(*words: str) -> None:
        subprocess.run(["git", *words], cwd=folder, check=True, capture_output=True, text=True)

    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("-c", "user.name=bill", "-c", "user.email=bill@localhost", "commit", "-q", "-m", "Site")
    git("push", "-q", "--force", remote, "main")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    for name in ("live", "web", "out"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--push", help="address of the private repository that Render reads")
    a = parser.parse_args(argv)
    made = bundle(a.live, a.web, a.out)
    if a.push:
        push(made, a.push)
    print(made)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
