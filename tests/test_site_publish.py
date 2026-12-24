"""The folder that Render serves (#874)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from bil.site import publish

WEB = Path(__file__).parents[1] / "web"


@pytest.fixture
def places(tmp_path: Path) -> tuple[Path, Path]:
    live, web = tmp_path / "live", tmp_path / "web"
    edition = live / "site/20261224T000000Z"
    (edition / "players").mkdir(parents=True)
    (edition / "players/7.json").write_text("{}")
    (edition / "stray.json").write_text("not listed")
    files = {"players/7.json": hashlib.sha256(b"{}").hexdigest()}
    listed = json.dumps(files)
    (edition / "files.json").write_text(listed)
    about = {"id": edition.name, "synthetic": False, "schema": "9.9", "files_sha256": hashlib.sha256(listed.encode()).hexdigest()}  # fmt: skip
    (edition / "edition.json").write_text(json.dumps(about))
    (live / "site/latest.json").write_text(json.dumps({"folder": edition.name}))
    (live / "salaries.json").write_text("private")
    (web / "dist").mkdir(parents=True)
    (web / "dist/index.html").write_text("page")
    for name in publish.SERVER:
        (web / name).write_text('SCHEMA = "9.9"')
    (web / "requirements.txt").write_text("fastapi==1\npytest==2\nuvicorn==3\n")
    return live, web


def test_only_named_files_are_packed(places: tuple[Path, Path], tmp_path: Path) -> None:
    out = publish.bundle(*places, tmp_path / "out")
    held = {str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()}
    at = "live/site/20261224T000000Z"
    assert held == {
        "render.yaml", "web/requirements.txt", "web/dist/index.html", "src/bil/__init__.py",
        "live/site/latest.json", f"{at}/edition.json", f"{at}/files.json", f"{at}/players/7.json",
        *(f"web/{n}" for n in publish.SERVER), *(f"src/bil/site/{n}" for n in publish.SHARED),
    }  # fmt: skip
    assert (out / "web/requirements.txt").read_text() == "fastapi==1\nuvicorn==3\n"
    assert "BILL_PASSWORD\n        sync: false" in (out / "render.yaml").read_text()


@pytest.mark.parametrize(("name", "text", "why"), [("players/7.json", "[]", "7.json was changed"), ("files.json", "{}", "was changed")])  # fmt: skip
def test_changed_data_is_refused(places: tuple[Path, Path], tmp_path: Path, name: str, text: str, why: str) -> None:  # fmt: skip
    (places[0] / "site/20261224T000000Z" / name).write_text(text)
    with pytest.raises(ValueError, match=why):
        publish.bundle(*places, tmp_path / "out")


def test_finished_seasons_are_packed_if_unchanged(
    places: tuple[Path, Path], tmp_path: Path
) -> None:
    live, web = places
    folder = live / "seasons"
    (folder / "2025").mkdir(parents=True)
    (folder / "2025/teams.json").write_text("{}")
    (folder / "stray.json").write_text("not listed")

    def lists(name: str) -> None:
        files = {name: hashlib.sha256(b"{}").hexdigest()}
        (folder / "index.json").write_text(json.dumps({"files": files}))

    lists("2025/teams.json")
    out = publish.bundle(live, web, tmp_path / "a")
    held = {p.relative_to(out / "live/seasons").as_posix() for p in (out / "live/seasons").rglob("*.json")}  # noqa: E501  # fmt: skip
    assert held == {"index.json", "2025/teams.json"}
    lists("../salaries.json")
    with pytest.raises(ValueError, match="not a page"):
        publish.bundle(live, web, tmp_path / "b")
    lists("2025/teams.json")
    (folder / "2025/teams.json").write_text("[]")
    with pytest.raises(ValueError, match="was changed"):
        publish.bundle(live, web, tmp_path / "c")


def _seal(live: Path, files: dict[str, str], **about: object) -> None:
    folder = live / "site/20261224T000000Z"
    listed = json.dumps(files)
    (folder / "files.json").write_text(listed)
    held = json.loads((folder / "edition.json").read_text())
    held |= {"files_sha256": hashlib.sha256(listed.encode()).hexdigest(), **about}
    (folder / "edition.json").write_text(json.dumps(held))


def test_private_files_cannot_be_listed_or_linked(
    places: tuple[Path, Path], tmp_path: Path
) -> None:
    live, web = places
    digest = hashlib.sha256(b"private").hexdigest()
    _seal(live, {"../../salaries.json": digest})
    with pytest.raises(ValueError, match="not a page"):
        publish.bundle(live, web, tmp_path / "a")
    (live / "site/20261224T000000Z/linked.json").symlink_to(live / "salaries.json")
    _seal(live, {"linked.json": digest})
    with pytest.raises(ValueError, match="plain file"):
        publish.bundle(live, web, tmp_path / "b")
    _seal(live, {}, id="another")
    with pytest.raises(ValueError, match="changed"):
        publish.bundle(live, web, tmp_path / "c")


def test_strays_among_the_built_pages_are_refused(
    places: tuple[Path, Path], tmp_path: Path
) -> None:
    live, web = places
    (web / "dist/salaries.json").write_text("private")
    with pytest.raises(ValueError, match="built pages"):
        publish.bundle(live, web, tmp_path / "a")
    (web / "dist/salaries.json").unlink()
    (web / "dist/assets").mkdir()
    (web / "dist/assets/a.js").symlink_to(live / "salaries.json")
    with pytest.raises(ValueError, match="plain file"):
        publish.bundle(live, web, tmp_path / "b")


def test_pages_must_be_built(places: tuple[Path, Path], tmp_path: Path) -> None:
    dist = places[1] / "dist"
    (dist / "index.html").unlink()
    for _ in range(2):  # an empty folder, then none
        with pytest.raises(ValueError, match="index.html"):
            publish.bundle(*places, tmp_path / "out")
        if dist.exists():
            dist.rmdir()
    assert not (tmp_path / "out").exists()


def test_server_and_data_need_one_schema(places: tuple[Path, Path], tmp_path: Path) -> None:
    (places[1] / "loader.py").write_text('SCHEMA = "9.8"')
    with pytest.raises(ValueError, match="schemas"):
        publish.bundle(*places, tmp_path / "out")


def test_push_keeps_one_commit(places: tuple[Path, Path], tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    for n in range(2):
        publish.push(publish.bundle(*places, tmp_path / f"out{n}"), str(remote))
    count = subprocess.run(["git", "-C", str(remote), "rev-list", "--count", "main"], capture_output=True, text=True, check=True)  # fmt: skip
    assert count.stdout.strip() == "1"


def test_every_shared_file_uses_the_standard_library() -> None:
    package = WEB.parent / "src/bil/site"
    for name in publish.SHARED:
        for line in (package / name).read_text().splitlines():
            if name.endswith(".py") and line.startswith(("import ", "from ")):
                assert "numpy" not in line and "duckdb" not in line
                if line.startswith("from bil"):
                    assert line.split()[1].rsplit(".", 1)[1] + ".py" in publish.SHARED
