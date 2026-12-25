"""Local, single-instance launchd entry point for the approved 2026–27 paired shadow.

Use the reviewed private runtime, never a checkout that changes between invocations.
The first compatible nightly or refresh wins, even if injury reports are still incomplete.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

LABEL = "com.basketball-intelligence-lab.readable-977"
LAST = date(2027, 4, 11)


def tick(root: Path, lab: Path, output: Path, marker: Path, day: date) -> str:
    if day > LAST:
        return "expired"
    if not output.is_dir():
        raise FileNotFoundError("private output unavailable")
    latest = json.loads((root / "latest.json").read_text())
    if latest["day"] != str(day):
        return "no current slate"
    key = latest["manifest_sha256"]
    if marker.is_file() and marker.read_text() == key:
        return "already processed"
    stamp, kind = Path(latest["folder"]).name.split("-")
    run = f"{kind}-{stamp}"
    archive = lab / "recorded" / str(day) / f"{run}.json"
    if not archive.is_file():
        return "waiting for matching v2"
    return capture(root, lab, output, marker, day, run, key)


def capture(
    root: Path, lab: Path, output: Path, marker: Path, day: date, run: str, key: str
) -> str:
    # Avoid importing the model stack on every five-minute wake.
    from bil.evaluation.readable_shadow_977 import sample
    from bil.evaluation.sub13_development import digest
    from bil.site.source import Edition

    edition = Edition.open(root)
    if (
        edition.run.name != run
        or edition.day != day
        or digest(edition.export / "manifest.json") != key
    ):
        return "edition changed; retry"
    statuses = sample(edition, lab / "nights", output)
    marker.write_text(key)
    return f"{run}: {statuses}"


def main() -> None:
    now = datetime.now(UTC)
    day = now.astimezone(ZoneInfo("America/New_York")).date()
    # Expose the fixed cutoff to the local job monitor, but never allow an extension.
    if sys.argv[5:] != ["--end", LAST.isoformat()]:
        raise ValueError("unexpected season cutoff")
    result = tick(*(Path(x) for x in sys.argv[1:5]), day)
    if result != "already processed":
        print(now.isoformat(), result, flush=True)
    if result == "expired" and os.environ.get("XPC_SERVICE_NAME") == LABEL:
        # Retire only this user agent. The no-I/O cutoff above still applies if
        # launchd declines either request. Never delete the records or plist.
        target = f"gui/{os.getuid()}/{LABEL}"
        subprocess.run(["/bin/launchctl", "disable", target], check=True)
        subprocess.run(["/bin/launchctl", "bootout", target], check=True)


if __name__ == "__main__":
    main()
