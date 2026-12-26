"""The quarter-hour injury reports (#932). No test makes a request."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import UTC, date, datetime, time, timedelta
from email.message import Message
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import injury_quarters as job  # noqa: E402

DAY = date(2026, 12, 26)
URL = "https://example.org/report.pdf"
NIGHT = datetime(2026, 12, 26, 23, 35, tzinfo=UTC)  # 18:35 Eastern


def pdf(url: str) -> bytes:
    return b"%PDF-" + url.encode() + b"%%EOF"


class Host:
    def __init__(self, missing: str = "", refuse: bool = False, wait: str | None = None) -> None:
        self.missing, self.refuse, self.wait = missing, refuse, wait
        self.asked: list[str] = []

    def __call__(self, url: str) -> bytes:
        self.asked.append(url.rsplit("_", 2)[-2] + url[-8:-4])
        if self.asked[-1] == self.missing:
            raise HTTPError(url, 404, "no", Message(), None)
        if self.refuse:
            raise job.RefusedError("HTTP 403", self.wait)
        return pdf(url)


def test_the_address_is_the_one_the_hourly_job_uses() -> None:
    first = job.reports(DAY)[0]
    assert job.address(first) == job.CDN + "Injury-Report_2026-12-26_09_15AM.pdf"
    assert job.address(job.reports(DAY)[-1]).endswith("_10_45PM.pdf")
    assert len(job.reports(DAY)) == 42 and all(p.minute for p in job.reports(DAY))


def test_a_run_saves_what_is_missing_newest_first_and_only_once(tmp_path: Path) -> None:
    host = Host(missing="0630PM")
    done = job.run(tmp_path, lambda: NIGHT, host)
    assert host.asked == ["0630PM", "0615PM", "0545PM", "0530PM", "0515PM", "0445PM"]
    assert done["asked"]["1830"] == "HTTP 404" and done["asked"]["1815"] == "saved"
    receipt = json.loads((tmp_path / "2026-12-26/1815/receipt.json").read_text())
    assert receipt["retrieved_at"] == NIGHT.isoformat()
    assert receipt["published_at"] == "2026-12-26T18:15:00-05:00"
    later = Host()
    job.run(tmp_path, lambda: NIGHT + timedelta(minutes=5), later)
    assert later.asked == ["0630PM"]


def test_refusals_end_the_run_without_locking_out_the_rest_of_the_day(tmp_path: Path) -> None:
    host = Host(refuse=True)
    for _ in range(5):
        job.run(tmp_path, lambda: NIGHT, host)
    assert len(host.asked) == 5
    assert not (tmp_path / "2026-12-26").exists()
    assert (
        job.run(tmp_path, lambda: NIGHT + timedelta(minutes=15), Host())["asked"]["1830"] == "saved"
    )


def test_user_agent_matches_existing_injury_collector() -> None:
    assert job.HEADERS["User-Agent"] == (
        "basketball-intelligence-lab/1.0 (private noncommercial research; maintainer-run)"
    )


def test_it_waits_as_long_as_the_host_asks(tmp_path: Path) -> None:
    job.run(tmp_path, lambda: NIGHT, Host(refuse=True, wait="1800"))
    host = Host()
    job.run(tmp_path, lambda: NIGHT + timedelta(minutes=29), host)
    assert host.asked == []
    job.run(tmp_path, lambda: NIGHT + timedelta(minutes=30), host)
    assert host.asked


def test_a_long_wait_goes_on_past_midnight(tmp_path: Path) -> None:
    late = datetime(2026, 12, 27, 3, 50, tzinfo=UTC)  # 22:50 Eastern
    job.run(tmp_path, lambda: late, Host(refuse=True, wait="43200"))
    host = Host()
    job.run(tmp_path, lambda: late + timedelta(hours=11), host)  # 9:50
    assert host.asked == []
    job.run(tmp_path, lambda: late + timedelta(hours=12), host)
    assert host.asked


@pytest.mark.parametrize(
    ("wait", "delta"),
    [
        (None, timedelta(0)),
        ("172800", timedelta(hours=48)),
        ("Sun, 27 Dec 2026 01:35:00 GMT", timedelta(hours=2)),
        ("soon", timedelta(minutes=5)),
        ("Fri, 25 Dec 2026 01:35:00 GMT", timedelta(0)),
    ],
)  # fmt: skip
def test_both_forms_of_retry_after_are_read(wait: str | None, delta: timedelta) -> None:
    assert job.until(wait, NIGHT) == NIGHT + delta


def test_off_host_redirect_is_not_followed() -> None:
    asked = []

    class Site(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            self.send_response(302 if self.path == "/report.pdf" else 404)
            self.send_header("Location", "https://evil.example/denied")
            self.end_headers()

        def log_message(self, *_: object) -> None:
            return None

    with HTTPServer(("127.0.0.1", 0), Site) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        with pytest.raises(job.RefusedError, match="302"):
            job.fetch(f"http://127.0.0.1:{server.server_port}/report.pdf")
        server.shutdown()
    assert asked == ["/report.pdf"]


def test_nothing_is_asked_at_night_or_after_the_season(tmp_path: Path) -> None:
    host = Host()
    for moment in (
        datetime(2026, 12, 26, 13, 50, tzinfo=UTC),  # 8:50
        datetime(2026, 12, 27, 6, 20, tzinfo=UTC),  # 1:20
        datetime(2027, 7, 1, 20, 20, tzinfo=UTC),
    ):
        job.run(tmp_path, lambda moment=moment: moment, host)  # type: ignore[misc]
    assert host.asked == []


def test_a_broken_connection_ends_the_run_and_leaves_nothing_behind(tmp_path: Path) -> None:
    asked = []

    def broken(url: str) -> bytes:
        asked.append(url)
        raise OSError("the file is not complete")

    for _ in range(4):
        job.run(tmp_path, lambda: NIGHT, broken)
    assert len(asked) == 4 and not list(tmp_path.rglob("*.pdf"))


class Answer:
    status = 200

    def __init__(self, body: bytes, kind: str, url: str, length: int | None) -> None:
        self.body, self.url, self.headers = body, url, Message()
        self.headers["Content-Type"] = kind
        if length is not None:
            self.headers["Content-Length"] = str(length)

    def geturl(self) -> str:
        return self.url

    def read(self, limit: int) -> bytes:
        return self.body[:limit]

    def __enter__(self) -> Answer:
        return self

    def __exit__(self, *_: object) -> None:
        return None


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({}, None),
        ({"kind": "text/html"}, job.RefusedError),
        ({"body": b"<html>"}, job.RefusedError),
        ({"length": 999}, OSError),
        ({"body": b"%PDF-1.7 cut", "length": None}, OSError),
    ],
)
def test_only_a_whole_report_is_accepted(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], error: type[Exception] | None
) -> None:
    body = change.get("body", pdf("u"))
    answer = {"body": body, "kind": "application/pdf", "url": URL, "length": len(body), **change}
    monkeypatch.setattr(job, "OPEN", lambda *_, **__: Answer(**answer))
    if error is None:
        assert job.fetch(URL) == body
    else:
        with pytest.raises(error):
            job.fetch(URL)


def test_http_status_classification(monkeypatch: pytest.MonkeyPatch) -> None:
    headers = Message()
    headers["Retry-After"] = "60"

    def answer(code: int) -> None:
        def raise_it(*_: object, **__: object) -> None:
            raise HTTPError(URL, code, "no", headers, None)

        monkeypatch.setattr(job, "OPEN", raise_it)

    answer(404)
    with pytest.raises(HTTPError):
        job.fetch(URL)
    answer(503)
    with pytest.raises(OSError, match="HTTP 503"):
        job.fetch(URL)
    answer(429)
    with pytest.raises(job.RefusedError) as refused:
        job.fetch(URL)
    assert refused.value.wait == "60"


def stamp(path: Path) -> datetime:
    """Stands in for the time printed on the page: the one in the file's address."""
    clock = path.read_bytes().decode().split("Report_")[1][:18]
    return datetime.strptime(clock, "%Y-%m-%d_%I_%M%p").replace(tzinfo=job.EASTERN)


@pytest.fixture
def day(tmp_path: Path) -> tuple[Path, Path]:
    """A day on which both jobs saved every report."""
    store, hourly = tmp_path / "store", tmp_path / "hourly"
    for published in job.reports(DAY):
        job.run(store, lambda p=published: p + timedelta(minutes=5), Host())  # type: ignore[misc]
    for hour in job.HOURS:
        write_hourly(hourly, hour, datetime.combine(DAY, time(hour), job.EASTERN))
    return store, hourly


def write_hourly(hourly: Path, hour: int, published: datetime, **change: Any) -> None:
    held = hourly / str(DAY) / f"{hour:02d}00"
    held.mkdir(parents=True, exist_ok=True)
    body = pdf(job.address(published))
    (held / "report.pdf").write_bytes(body)
    manifest = {
        "source_url": job.address(published),
        "publication_clock": published.isoformat(),
        "retrieved_at": (published + timedelta(minutes=5)).isoformat(),
        "quality": "verified",
        "outputs": {"report.pdf": hashlib.sha256(body).hexdigest()},
        **change,
    }
    (held / "manifest.json").write_text(json.dumps(manifest))


def test_a_whole_day_passes_the_audit(day: tuple[Path, Path]) -> None:
    found = job.audit(day[0], DAY, day[1], stamp)
    assert found == {"day": str(DAY), "expected": 56, "good": 56, "late": [], "bad": []}


def test_the_audit_rejects_an_hourly_report_of_another_time(day: tuple[Path, Path]) -> None:
    # The hourly job falls back to an earlier quarter when a report is not out.
    write_hourly(day[1], 10, datetime.combine(DAY, time(9, 45), job.EASTERN))
    write_hourly(
        day[1], 11, datetime.combine(DAY, time(11), job.EASTERN), quality="report_unverified"
    )
    (day[1] / str(DAY) / "1200/manifest.json").unlink()
    found = job.audit(day[0], DAY, day[1], stamp)
    assert found["good"] == 53
    assert found["bad"] == [
        "1000: the receipt names another report",
        "1100: the hourly job marked it report_unverified",
        "1200: missing",
    ]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ({"retrieved_at": "2026-12-26T18:14:00-05:00"}, "fetched before it was published"),
        ({"retrieved_at": "2026-12-26T18:20:00"}, "naive"),
        ({"retrieved_at": None}, "fromisoformat"),
        ({"published_at": "2026-12-26T18:30:00-05:00"}, "another publication time"),
        ({"url": "elsewhere"}, "names another report"),
        ({"bytes": 1}, "another size"),
        ({"sha256": "0"}, "differs from its receipt"),
        ({"retrieved_at": "2026-12-26T18:31:00-05:00"}, None),
    ],
)
def test_the_audit_reads_the_whole_receipt(
    day: tuple[Path, Path], change: dict[str, Any], said: str | None
) -> None:
    path = day[0] / "2026-12-26/1815/receipt.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    found = job.audit(day[0], DAY, day[1], stamp)
    assert found["good"] == 55
    if said is None:
        assert found["late"] == ["1815"] and not found["bad"]
    else:
        assert said in found["bad"][0] and not found["late"]


def test_the_audit_reads_the_time_on_the_page(day: tuple[Path, Path]) -> None:
    held = day[0] / "2026-12-26/1815"
    body = pdf(job.address(datetime.combine(DAY, time(18), job.EASTERN)))
    (held / "report.pdf").write_bytes(body)
    receipt = json.loads((held / "receipt.json").read_text())
    changed = {"sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body)}
    (held / "receipt.json").write_text(json.dumps({**receipt, **changed}))
    found = job.audit(day[0], DAY, day[1], stamp)
    assert found["bad"] == ["1815: another time is printed on the report"]
