"""Save the injury reports that the hourly collector skips: those of :15, :30 and :45 (#932).

The NBA publishes a report every quarter-hour. The hourly job (#55) keeps the one of each full
hour from 9:00 to 22:00 Eastern, and stays as it is. This keeps the three in between in its own
store, one folder for each report, written whole or not at all and never changed:

    STORE/2026-12-26/1815/{report.pdf, receipt.json}

``receipt.json`` has the address, the digest, the time in the report's address and the time it was
fetched. A report counts as known only from ``retrieved_at``. A run also fetches reports that earlier
runs missed in the last ``REACH``; their receipts say when they really came.

    python3 -I scripts/injury_quarters.py STORE
    PYTHON -I scripts/injury_quarters.py STORE --audit 2026-12-28 2026-12-29 ... \
        --hourly SNAPSHOTS --pypdf DIR

The second form needs Python 3.11 or later and makes no request. It checks the reports of both jobs for those days: 56 a day, each
the file its receipt describes, with the right time printed on its first page, fetched within
``ON_TIME``. It exits with 1 when any is missing, late or wrong.

It uses the same user agent as the project's existing injury collector (#55). A 404 means that a
report is not there yet, and transient 5xx or connection errors end only the current run so the next
15-minute tick tries again. If the host sends a ``Retry-After`` header, nothing is asked until that
time has passed.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
CDN = "https://ak-static.cms.nba.com/referee/injury/"
ALLOWED_HOSTS = frozenset({"ak-static.cms.nba.com"})
HEADERS = {
    "User-Agent": "basketball-intelligence-lab/1.0 (private noncommercial research; maintainer-run)",
    "Accept": "application/pdf",
}
MAX_BYTES = 2 * 1024 * 1024
LAST = date(2027, 6, 30)  # as the hourly job
HOURS, QUARTERS = range(9, 23), (15, 30, 45)
REACH, ON_TIME = timedelta(hours=2), timedelta(minutes=15)
FALLBACK_WAIT = timedelta(minutes=5)
PRINTED = re.compile(
    r"\bInjury\s*Report\s*:\s*(\d{1,2}/\d{1,2}/\d{2})\s+(\d{1,2}:\d{2})\s*([AP]M)", re.I
)
Fetch = Callable[[str], bytes]


class RefusedError(Exception):
    """An answer other than the report. ``wait`` is the host's ``Retry-After``, if it sent one."""

    def __init__(self, said: str, wait: str | None = None) -> None:
        super().__init__(said)
        self.wait = wait


class _HostGuard(HTTPRedirectHandler):
    """Follow redirects only over HTTPS on ``ALLOWED_HOSTS``."""

    def redirect_request(
        self, req: Any, fp: Any, code: Any, msg: Any, headers: Any, newurl: Any
    ) -> Request | None:
        parsed = urlparse(str(newurl))
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in ALLOWED_HOSTS:
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPEN = build_opener(_HostGuard()).open


def until(wait: str | None, now: datetime) -> datetime:
    """When the host may be asked again: ``Retry-After`` is a number of seconds or a date."""
    if wait is None:
        return now
    try:
        if wait.strip().isdigit():
            return now + timedelta(seconds=int(wait))
        named = parsedate_to_datetime(wait)
        return max(now, named if named.tzinfo else named.replace(tzinfo=now.tzinfo))
    except (TypeError, ValueError, OverflowError):
        return now + FALLBACK_WAIT


def address(published: datetime) -> str:
    return f"{CDN}Injury-Report_{published:%Y-%m-%d_%I_%M%p}.pdf"


def reports(day: date) -> list[datetime]:
    """When this job's reports of a day are published."""
    return [datetime.combine(day, time(h, m), EASTERN) for h in HOURS for m in QUARTERS]


def fetch(url: str) -> bytes:
    """The report. A 404 stays an ``HTTPError``, and 5xx or a broken connection is an ``OSError``."""
    try:
        answer = OPEN(Request(url, headers=HEADERS), timeout=12)
    except HTTPError as error:
        if error.code == 404:
            raise
        if 500 <= error.code < 600:
            raise OSError(f"HTTP {error.code}") from error
        raise RefusedError(f"HTTP {error.code}", error.headers.get("Retry-After")) from error
    with answer:
        kind = answer.headers.get_content_type()
        if answer.status != 200 or kind != "application/pdf":
            raise RefusedError(f"another answer: {answer.status} {kind}")
        length = answer.headers.get("Content-Length")
        body: bytes = answer.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES or not body.startswith(b"%PDF-"):
        raise RefusedError("not a PDF of a plausible size")
    if (length and int(length) != len(body)) or b"%%EOF" not in body[-1024:]:
        raise OSError("the file is not complete")
    return body


def folder(store: Path, published: datetime) -> Path:
    return store / f"{published:%Y-%m-%d}" / f"{published:%H%M}"


def sync(path: Path) -> None:
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def save(target: Path, body: bytes, receipt: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".new-", dir=target.parent) as temporary:
        stage = Path(temporary) / "report"
        stage.mkdir()
        (stage / "report.pdf").write_bytes(body)
        (stage / "receipt.json").write_text(json.dumps(receipt, indent=1, sort_keys=True))
        for path in (stage / "report.pdf", stage / "receipt.json", stage):
            sync(path)
        stage.rename(target)
    sync(target.parent)


def run(
    store: Path,
    clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),  # noqa: UP017 (3.9)
    get: Fetch = fetch,
) -> dict[str, Any]:
    now = clock().astimezone(EASTERN)
    said: dict[str, str] = {}
    result = {"at": now.isoformat(), "asked": said}
    due = [p for p in reports(now.date()) if now - REACH <= p <= now]
    if now.date() > LAST or not due:
        return result
    marks = store / "refusals"
    marks.mkdir(parents=True, exist_ok=True)
    today = f"{now:%Y-%m-%d}.jsonl"
    with (store / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # another run is at work: fail
        missing = [p for p in reversed(due) if not folder(store, p).is_dir()]
        refusals = [
            json.loads(line)
            for file in sorted(marks.glob("*.jsonl"))
            for line in file.read_text().splitlines()
        ]
        if any(now < datetime.fromisoformat(r["until"]) for r in refusals):
            return {**result, "waiting": "after a refusal"}
        for published in missing:
            slot, url = f"{published:%H%M}", address(published)
            try:
                body = get(url)
            except HTTPError as error:
                said[slot] = f"HTTP {error.code}"  # not there yet
                continue
            except RefusedError as error:
                said[slot] = str(error)
                if error.wait is not None:
                    at = clock()
                    mark = {"at": at.isoformat(), "slot": slot, "said": said[slot]}
                    mark["until"] = until(error.wait, at).isoformat()
                    with (marks / today).open("a") as out:
                        out.write(json.dumps(mark) + "\n")
                break
            except OSError as error:
                said[slot] = str(error)
                break
            came = clock()
            if came < published:
                raise ValueError("this computer's clock went back")
            receipt = {
                "source": "NBA.com official injury reports",
                "url": url,
                "published_at": published.isoformat(),
                "retrieved_at": came.isoformat(),
                "sha256": hashlib.sha256(body).hexdigest(),
                "bytes": len(body),
            }
            save(folder(store, published), body, receipt)
            said[slot] = "saved"
    return result


def printed_time(pdf: Path) -> datetime:
    """The time on the report's first page."""
    from pypdf import PdfReader  # only the audit needs it; see --pypdf

    found = PRINTED.search(PdfReader(pdf).pages[0].extract_text())
    if found is None:
        raise ValueError("no time printed on the first page")
    clock = datetime.strptime(" ".join(found.groups()).upper(), "%m/%d/%y %I:%M %p")
    return clock.replace(tzinfo=EASTERN)


def check(
    held: Path, published: datetime, hourly: bool, printed: Callable[[Path], datetime]
) -> bool:
    """Whether a held report came in time. Raises when it is not the report of ``published``."""
    receipt = json.loads((held / ("manifest.json" if hourly else "receipt.json")).read_text())
    names = ("source_url", "publication_clock") if hourly else ("url", "published_at")
    digest = receipt["outputs"]["report.pdf"] if hourly else receipt["sha256"]
    body = (held / "report.pdf").read_bytes()
    if hashlib.sha256(body).hexdigest() != digest:
        raise ValueError("the report differs from its receipt")
    if not hourly and receipt["bytes"] != len(body):
        raise ValueError("the receipt gives another size")
    if hourly and receipt["quality"] != "verified":
        raise ValueError(f"the hourly job marked it {receipt['quality']}")
    if receipt[names[0]] != address(published):
        raise ValueError("the receipt names another report")
    if datetime.fromisoformat(receipt[names[1]]) != published:
        raise ValueError("the receipt gives another publication time")
    if printed(held / "report.pdf") != published:
        raise ValueError("another time is printed on the report")
    waited = datetime.fromisoformat(receipt["retrieved_at"]) - published
    if waited < timedelta(0):
        raise ValueError("fetched before it was published")
    return waited <= ON_TIME


def audit(
    store: Path, day: date, hourly: Path, printed: Callable[[Path], datetime] = printed_time
) -> dict[str, Any]:
    """The day's 56 reports. As each must have its own time printed on it, none can count twice."""
    slots = [(p, folder(store, p), False) for p in reports(day)]
    full = [datetime.combine(day, time(h), EASTERN) for h in HOURS]
    slots += [(p, folder(hourly, p), True) for p in full]
    late, bad = [], []
    for published, held, is_hourly in sorted(slots, key=lambda s: s[0]):
        slot = f"{published:%H%M}"
        try:
            if not check(held, published, is_hourly, printed):
                late.append(slot)
        except FileNotFoundError:
            bad.append(f"{slot}: missing")
        except ImportError:
            raise
        except Exception as error:  # a damaged receipt or PDF can fail in many ways
            bad.append(f"{slot}: {error or type(error).__name__}")
    good = len(slots) - len(late) - len(bad)
    return {"day": str(day), "expected": len(slots), "good": good, "late": late, "bad": bad}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("store", type=Path)
    parser.add_argument("--audit", type=date.fromisoformat, metavar="DAY", nargs="+")
    parser.add_argument("--hourly", type=Path, help="the hourly job's snapshots folder")
    parser.add_argument("--pypdf", type=Path, help="a folder with the pypdf package")
    args = parser.parse_args()
    os.umask(0o077)
    if args.audit is None:
        print(json.dumps(run(args.store), sort_keys=True), flush=True)
        return 0
    if args.hourly is None or args.pypdf is None:
        parser.error("--audit needs --hourly and --pypdf")
    sys.path.append(str(args.pypdf))
    days = [audit(args.store, day, args.hourly) for day in sorted(set(args.audit))]
    for day in days:
        print(json.dumps(day, sort_keys=True))
    good, expected = sum(d["good"] for d in days), sum(d["expected"] for d in days)
    print(f"{good} of {expected} reports on {len(days)} days are held, right and on time")
    return 0 if good == expected else 1


if __name__ == "__main__":
    sys.exit(main())
