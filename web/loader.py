"""The site's only data source: the JSON folder that ``python -m bil.site.build`` writes.

``BILL_LIVE`` is the nightly runner's output folder. ``BILL_LIVE=synthetic`` serves made-up data
for tests and design work, and every page then says so. Missing or broken data is an error. It is
never replaced by made-up data.
"""

import json
import os
import re
from pathlib import Path
from typing import Any

from invented import synthetic

SCHEMA = "1.7"  # of bil.site.build
FOLDER = re.compile(r"\d{8}T\d{6}Z")


class NoData(Exception):
    pass


def page(name: str, edition: str | None = None) -> object:
    """A page of the newest edition, or of the one that the reader's other pages came from."""
    found = _find(f"{name}.json", edition)
    return json.loads(found.read_text()) if isinstance(found, Path) else found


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
    found = _find(f"props/{game}.bin", edition)
    data = found.read_bytes() if isinstance(found, Path) else found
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
    """The file, or the made-up page itself."""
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
        schema = json.loads((folder / "edition.json").read_text())["schema"]
    except (OSError, ValueError, KeyError) as error:
        raise NoData("No site data yet: run python -m bil.site.build") from error
    if schema != SCHEMA:
        raise NoData(f"Site data has schema {schema}: rebuild it")
    path = folder / name
    if not path.is_file():
        raise KeyError(name)
    return path
