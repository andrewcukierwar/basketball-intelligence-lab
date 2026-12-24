"""Pack the site for Render: pages, server and the newest data in one folder (#874).

``python -m bil.site.publish --live LIVE --web WEB --out BUNDLE`` makes the folder. It holds only the
files named here, one site edition and the finished seasons. Salaries, raw data and model files are never copied. With
``--push REMOTE`` the folder replaces everything on that private repository's ``main`` branch.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

SERVER = ("api.py", "hosted.py", "loader.py", "sleeper.py", "llms.md")
SHARED = (
    "__init__.py",
    "inplay.py",
    "inplay.json",
    "lockin.py",
    "lockin.json",
    "props.py",
    "roster.py",
    "scale.py",
    "scenario.py",
)
REQUIREMENTS = ("fastapi", "uvicorn")
EDITION = re.compile(r"\d{8}T\d{6}Z")
DATA = re.compile(r"[a-z]+(/[a-z0-9_]+)?\.(json|bin)")  # a page, or one of a page's items
PAST = re.compile(r"\d{4}/[a-z]+(/\d+)?\.json|explore\.json")  # of bil.site.seasons
BUILT = re.compile(r"index\.html|assets/[\w.-]+\.(js|css|wasm|woff2?)")
BLUEPRINT = """\
services:
  - type: web
    name: bill
    runtime: python
    plan: free
    buildCommand: pip install -r web/requirements.txt
    startCommand: uvicorn hosted:app --app-dir web --host 0.0.0.0 --port $PORT
    healthCheckPath: /healthz
    envVars:
      - key: BILL_LIVE
        value: live
      - key: PYTHON_VERSION
        value: 3.12.11
      - key: BILL_PASSWORD
        sync: false
"""


def _plain(root: Path, name: str) -> Path:
    """``root/name`` if it is a real file inside ``root`` with no link on the way."""
    path = root / name
    if not path.is_file() or path.resolve() != root.resolve() / name:
        raise ValueError(f"{name} is not a plain file")
    return path


def _edition(live: Path) -> Path:
    """The newest edition, with every file checked against its list."""
    name = json.loads((live / "site/latest.json").read_text())["folder"]
    if not EDITION.fullmatch(name):
        raise ValueError("the newest site data has no proper name")
    folder: Path = live / "site" / name
    about = json.loads(_plain(folder, "edition.json").read_text())
    listed = _plain(folder, "files.json").read_bytes()
    if (
        about["id"] != name
        or about["synthetic"]
        or hashlib.sha256(listed).hexdigest() != about["files_sha256"]
    ):
        raise ValueError("the newest site data is invented or was changed")
    for page, digest in json.loads(listed).items():
        if not DATA.fullmatch(page):
            raise ValueError(f"{page} is not a page of the site")
        if hashlib.sha256(_plain(folder, page).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{page} was changed")
    return folder


def _past(live: Path) -> list[str]:
    """The pages of finished seasons, checked like an edition's. None is fine."""
    folder = live / "seasons"
    if not folder.exists():
        return []
    listed = json.loads(_plain(folder, "index.json").read_text())["files"]
    for page, digest in listed.items():
        if not PAST.fullmatch(page):
            raise ValueError(f"{page} is not a page of a finished season")
        if hashlib.sha256(_plain(folder, page).read_bytes()).hexdigest() != digest:
            raise ValueError(f"{page} was changed")
    return ["index.json", *listed]


def bundle(live: Path, web: Path, out: Path) -> Path:
    """Write the folder. ``out`` must not exist."""
    edition, past = _edition(live), _past(live)
    schema = f'SCHEMA = "{json.loads((edition / "edition.json").read_text())["schema"]}"'
    if schema not in (web / "loader.py").read_text():
        raise ValueError("the server and the site data have different schemas")
    _plain(web / "dist", "index.html")  # the pages must have been built
    out.mkdir(parents=True)
    (out / "web").mkdir()
    shared = out / "src/bil/site"
    shared.mkdir(parents=True)
    for name in SERVER:
        shutil.copy(web / name, out / "web" / name)
    (out / "web/dist/assets").mkdir(parents=True)
    for path in sorted(p for p in (web / "dist").rglob("*") if not p.is_dir() or p.is_symlink()):
        name = path.relative_to(web / "dist").as_posix()
        if not BUILT.fullmatch(name):
            raise ValueError(f"{name} is not part of the built pages")
        shutil.copy(_plain(web / "dist", name), out / "web/dist" / name)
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
    for name in past:
        (out / "live/seasons" / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(live / "seasons" / name, out / "live/seasons" / name)
    (out / "live/site/latest.json").write_text(json.dumps({"folder": edition.name}))
    (out / "render.yaml").write_text(BLUEPRINT)
    return out


def push(folder: Path, remote: str) -> None:
    """Replace the private repository's only commit. The branch then shows only the newest data."""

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
