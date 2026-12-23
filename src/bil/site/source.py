"""The one door between the nightly runner (#865) and the website (#873).

``Edition.open`` finds the newest export and the run behind it. Every file read through it is first
checked against the receipts that the export's manifest lists, so the site can only show what the
runner sealed.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data import sdv_live
from bil.data.pilot_sources import sha256_file
from bil.evaluation import rfc3161_receipts
from bil.live import export

AUTHORITIES = {"freetsa": "FreeTSA", "sectigo": "Sectigo", "digicert": "DigiCert"}


class SourceError(ValueError):
    """An export is missing, broken or changed. The site must not be built from it."""


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def runs(root: Path) -> Iterator[tuple[Path, Path, str]]:
    """Each finished run with its export folder and the manifest hash it recorded."""
    for path in sorted((root / "runs").glob("*/*/done.json")):
        made = _json(path).get("export")
        if made:
            # The receipt's path is absolute. Only its place under ``root`` is used, so that a
            # copied folder reads its own files.
            day, name = Path(made["folder"]).parts[-2:]
            yield path.parent, root / "exports" / day / name, made["manifest_sha256"]


def _night_steps(root: Path, run: Path, night: Path, manifest: Mapping[str, Any]) -> dict[str, str]:
    """The receipts of the nightly build that a refresh rests on, from that build's own export.

    A refresh lists only the receipts it read itself. The site also shows what only a nightly build
    makes: the season outlook, the replays and the attribution.
    """
    if night == run:
        return {}
    made = next(((folder, sealed) for r, folder, sealed in runs(root) if r == night), None)
    if made is None:
        raise SourceError("the refresh rests on a nightly build that did not finish")
    folder, digest = made
    if sha256_file(folder / "manifest.json") != digest:
        raise SourceError("the nightly build's export changed after it was made")
    steps: dict[str, str] = _json(folder / "manifest.json")["steps"]
    if any(steps.get(k) != v for k, v in (manifest["nightly_steps"] or {}).items()):
        raise SourceError("the refresh and its nightly build list different receipts")
    return steps


@dataclass(frozen=True)
class Edition:
    root: Path
    run: Path  # the nightly build or refresh behind the newest export
    night: Path  # the nightly build it rests on
    export: Path
    manifest: Mapping[str, Any]
    night_steps: Mapping[str, str]  # the night's receipts, when the export is a refresh's

    @classmethod
    def open(cls, root: Path) -> Edition:
        pointer = root / "latest.json"
        if not pointer.exists():
            raise SourceError(f"no export in {root}")
        latest = _json(pointer)
        folder, digest = root / latest["folder"], latest["manifest_sha256"]
        if sha256_file(folder / "manifest.json") != digest:
            raise SourceError("latest.json does not match its export")
        manifest = export.verify(folder)
        if manifest["schema"].split(".")[0] != export.SCHEMA.split(".")[0]:
            raise SourceError(f"cannot read export schema {manifest['schema']}")
        run = next((r for r, _, sealed in runs(root) if sealed == digest), None)
        if run is None:
            raise SourceError("no finished run made the newest export")
        night = run.parent / manifest["nightly"]
        return cls(root, run, night, folder, manifest, _night_steps(root, run, night, manifest))

    @property
    def day(self) -> date:
        return date.fromisoformat(self.manifest["day"])

    def table(self, name: str) -> list[dict[str, Any]]:
        """A table of the export. ``open`` has checked it."""
        if f"{name}.json" not in self.manifest["files"]:
            return []
        rows: list[dict[str, Any]] = _json(self.export / f"{name}.json")
        return rows

    def _receipt(self, step: str) -> tuple[Path, dict[str, Any]]:
        for folder, listed in (
            (self.run, self.manifest["steps"]), (self.night, self.night_steps),
        ):  # fmt: skip
            if step in listed:
                path = folder / f"steps/{step}.json"
                if sha256_file(path) != listed[step]:
                    raise SourceError(f"the {step} receipt changed after the export")
                return folder, _json(path)
        raise SourceError(f"the export lists no {step} step")

    def file(self, step: str, name: str) -> Path:
        """A file that ``step`` made, if it is unchanged."""
        folder, receipt = self._receipt(step)
        if sha256_file(folder / name) != receipt["files"].get(name):
            raise SourceError(f"{name} changed after the export")
        return folder / name

    def capture(self) -> Path:
        """The night's download, with every file checked."""
        folder, receipt = self._receipt("season")
        path = folder / "capture"
        if sha256_file(path / "capture.json") != receipt["checks"]["capture_sha256"]:
            raise SourceError("the download changed after the export")
        sdv_live.load_capture(path)
        return path

    def possessions(self, season: int) -> dict[str, Any]:
        """The night's possession table for ``season``, checked down from the season receipt."""
        folder = self.file("season", "season/extension.json").parent
        record = _json(folder / "extension.json")
        panel = folder / "panel-cache-v2"
        if sha256_file(panel / "manifest.json") != record["panel_manifest_sha256"]:
            raise SourceError("the possession tables changed after the export")
        entry = _json(panel / "manifest.json")["seasons"][str(season)]
        if sha256_file(panel / entry["file"]) != entry["sha256"]:
            raise SourceError(f"{entry['file']} changed after the export")
        with np.load(panel / entry["file"], allow_pickle=False) as z:
            return {k: z[k] for k in z.files}


def rows(sql: str, *parameters: Any) -> list[dict[str, Any]]:
    with duckdb.connect() as db:
        cursor = db.execute(sql, [str(p) if isinstance(p, Path) else p for p in parameters])
        names = [c[0] for c in cursor.description]
        return [dict(zip(names, r, strict=True)) for r in cursor.fetchall()]


def signature(folder: Path) -> dict[str, str] | None:
    """Who signed an export's manifest and when, checked offline against pinned certificates."""
    receipt = folder / "manifest.tsr"
    if not receipt.exists():
        return None
    try:
        at, authority = rfc3161_receipts.verify_receipt(receipt, folder / "manifest.json")
    except (rfc3161_receipts.ReceiptError, OSError):
        return None  # then the site claims no signature
    return {"at": at.isoformat(), "by": AUTHORITIES[authority]}


def sealed_forecasts(root: Path, model: str) -> dict[str, dict[str, Any]]:
    """``model``'s last forecast of each game that was really written before its tip-off.

    A replay, or any run whose clock was set by hand, never counts. ``signed`` says whether an
    outside service also put its time on the forecast before tip-off.
    """
    found: dict[str, dict[str, Any]] = {}
    newest: dict[str, str] = {}
    made: dict[str, Path] = {}
    for _, folder, digest in runs(root):
        if sha256_file(folder / "manifest.json") != digest:
            raise SourceError(f"the manifest of {folder.name} changed after it was made")
        manifest = _json(folder / "manifest.json")
        early = {g for g, before in manifest["made_before_tip"].items() if before}
        if manifest["clock_given"] or manifest["model"] != model or not early:
            continue
        if sha256_file(folder / "games.json") != manifest["files"]["games.json"]["sha256"]:
            raise SourceError(f"the games of {folder.name} changed after they were made")
        for g in _json(folder / "games.json"):
            game = g["game_id"]
            if game in early and manifest["written_at"] > newest.get(game, ""):
                newest[game] = manifest["written_at"]
                found[game], made[game] = g, folder
    times = {f: signature(f) for f in set(made.values())}
    for game, folder in made.items():
        seal = times[folder]
        early_ = seal and datetime.fromisoformat(seal["at"]) < datetime.fromisoformat(
            found[game]["tip_utc"]
        )
        found[game] = {**found[game], "signed": bool(early_)}
    return found
