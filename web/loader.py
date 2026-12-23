"""The site's only data source: the JSON folder that ``python -m bil.site.build`` writes.

``BILL_LIVE`` is the nightly runner's output folder. ``BILL_LIVE=synthetic`` serves made-up data
for tests and design work, and every page then says so. Missing or broken data is an error. It is
never replaced by made-up data.
"""

import json
import os
import re
from pathlib import Path

from invented import synthetic

SCHEMA = "1.3"  # of bil.site.build
FOLDER = re.compile(r"\d{8}T\d{6}Z")


class NoData(Exception):
    pass


def page(name: str, edition: str | None = None) -> object:
    """A page of the newest edition, or of the one that the reader's other pages came from."""
    source = os.environ.get("BILL_LIVE")
    if not source:
        raise NoData("Set BILL_LIVE to the nightly runner's output folder")
    if source == "synthetic":
        pages = synthetic()
        if name not in pages:
            raise KeyError(name)
        return pages[name]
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
    path = folder / f"{name}.json"
    if not path.is_file():
        raise KeyError(name)
    return json.loads(path.read_text())
