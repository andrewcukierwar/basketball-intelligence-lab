"""The site's only data source: the JSON folder that ``python -m bil.site.build`` writes.

``BILL_LIVE`` is the nightly runner's output folder. ``BILL_LIVE=synthetic`` serves made-up data
for tests and design work, and every page then says so. Missing or broken data is an error. It is
never replaced by made-up data.
"""

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any

SCHEMA = "1.14"  # of bil.site.build
PAST_SCHEMA = "1"  # of bil.site.seasons
FOLDER = re.compile(r"\d{8}T\d{6}Z")


class NoData(Exception):
    pass


class Unlisted(KeyError):
    """The edition never had this page."""


def synthetic() -> dict[str, Any]:
    """The made-up pages. The hosted site has no such module."""
    from invented import synthetic as made

    return made()


def page(name: str, edition: str | None = None) -> object:
    """A page of the newest edition, or of the one that the reader's other pages came from."""
    found = _find(f"{name}.json", edition)
    return json.loads(found) if isinstance(found, bytes) else found


def past(name: str) -> object:
    """A page of ``bil.site.seasons``: finished seasons, which no nightly edition changes.

    ``KeyError`` if there is no such page.
    """
    source = os.environ.get("BILL_LIVE")
    if not source:
        raise NoData("Set BILL_LIVE to the nightly runner's output folder")
    if source == "synthetic":
        return synthetic()[f"seasons/{name}"]
    folder = Path(source) / "seasons"
    if not folder.exists():
        raise NoData("No past seasons yet: run python -m bil.site.seasons")
    try:
        index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        if index["schema"] != PAST_SCHEMA:
            raise NoData("Past seasons have another schema: run python -m bil.site.seasons")
        if name == "index":
            return index
        if (wanted := index["files"].get(f"{name}.json")) is None:
            raise Unlisted(name)
        data = (folder / f"{name}.json").read_bytes()
        if _digest(data) != wanted:
            raise ValueError(name)
        return json.loads(data)
    except Unlisted:
        raise
    except (OSError, ValueError, KeyError) as error:
        raise NoData("Past seasons are damaged: run python -m bil.site.seasons") from error


def newest() -> str | None:
    """The newest edition's folder, so that one answer can read two files of the same edition."""
    source = os.environ.get("BILL_LIVE")
    if not source or source == "synthetic":
        return None
    try:
        return str(json.loads((Path(source) / "site/latest.json").read_text())["folder"])
    except (OSError, ValueError, KeyError) as error:
        raise NoData("No site data yet: run python -m bil.site.build") from error


def draws(game: str, edition: str | None = None) -> bytes:
    """A game's simulated draws, as ``bil.site.props`` reads them."""
    data = _find(f"props/{game}.bin", edition)
    assert isinstance(data, bytes)
    return data


def live(name: str) -> object:
    """A file of ``bil.live.watch``, or nothing if no watcher has written it."""
    source = os.environ.get("BILL_LIVE")
    if not source:
        raise NoData("Set BILL_LIVE to the nightly runner's output folder")
    if source == "synthetic":
        return synthetic().get(f"live/{name}")
    try:
        return json.loads((Path(source) / "inplay" / f"{name}.json").read_text())
    except (OSError, ValueError):
        return None


def sleeper() -> dict[str, str]:
    """The league that the Sleeper page opens: ``sleeper.json`` with ``league`` and ``username``."""
    source = os.environ.get("BILL_LIVE")
    if not source or source == "synthetic":
        return {}
    try:
        found = json.loads((Path(source) / "sleeper.json").read_text(encoding="utf-8"))
        return {k: str(found[k]) for k in ("league", "username")}
    except (OSError, ValueError, KeyError):
        return {}


def salaries() -> dict[str, Any] | None:
    """The file of ``bil.data.contracts_802``, if it was fetched."""
    source = os.environ.get("BILL_LIVE")
    if not source or source == "synthetic":
        return None
    path = Path(source) / "salaries.json"
    if not path.exists():
        return None
    found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return found


def _find(name: str, edition: str | None) -> object:
    """The file's bytes, exactly as the build wrote them, or the made-up page itself."""
    source = os.environ.get("BILL_LIVE")
    if not source:
        raise NoData("Set BILL_LIVE to the nightly runner's output folder")
    if source == "synthetic":
        pages = synthetic()
        return pages[name.removesuffix(".json")]
    site = Path(source) / "site"
    try:
        chosen = edition or json.loads((site / "latest.json").read_text())["folder"]
        if not FOLDER.fullmatch(chosen):
            raise ValueError(chosen)
        folder = site / chosen
        head = (folder / "edition.json").read_bytes()
        about = json.loads(head)
        schema = about["schema"]
    except (OSError, ValueError, KeyError) as error:
        raise NoData("No site data yet: run python -m bil.site.build") from error
    if schema != SCHEMA:
        raise NoData(f"Site data has schema {schema}: rebuild it")
    try:
        listed = (folder / "files.json").read_bytes()
        if about["id"] != chosen or _digest(listed) != about["files_sha256"]:
            raise ValueError(chosen)
        if name == "edition.json":
            return head
        if (wanted := json.loads(listed).get(name)) is None:
            raise Unlisted(name)
        data = (folder / name).read_bytes()
        if _digest(data) != wanted:
            raise ValueError(name)
    except Unlisted:
        raise
    except (OSError, ValueError, KeyError) as error:
        raise NoData("Site data is damaged or was changed: rebuild it") from error
    return data


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
