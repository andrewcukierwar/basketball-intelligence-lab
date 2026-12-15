import json
import stat
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from bil.data import injury_backfill as backfill
from bil.data.injury_backfill import (
    EASTERN,
    BackfillError,
    FetchResponse,
    PlannedReport,
    PoliteClient,
)

BASE = backfill.REPORT_BASE
PDF = b"%PDF-1.4 fake report"
S3_DENIED = b"<?xml version='1.0'?><Error><Code>AccessDenied</Code></Error>"


def test_hour_only_names_are_the_half_past_report():
    slot = backfill.parse_report_url(BASE + "Injury-Report_2023-01-10_05PM.pdf")
    assert slot == datetime(2023, 1, 10, 17, 30, tzinfo=EASTERN)
    midnight = backfill.parse_report_url(BASE + "Injury-Report_2023-01-10_12AM.pdf")
    assert midnight == datetime(2023, 1, 10, 0, 30, tzinfo=EASTERN)


def test_quarter_hour_names_keep_their_minute():
    slot = backfill.parse_report_url(BASE + "Injury-Report_2026-12-15_01_45PM.pdf")
    assert slot == datetime(2026, 12, 15, 13, 45, tzinfo=EASTERN)


@pytest.mark.parametrize(
    "url",
    [
        "http://ak-static.cms.nba.com/referee/injury/Injury-Report_2023-01-10_05PM.pdf",
        "https://example.com/referee/injury/Injury-Report_2023-01-10_05PM.pdf",
        BASE + "Injury-Report_2023-01-10_13PM.pdf",
        BASE + "Injury-Report_2023-01-10_05_10PM.pdf",
        BASE + "Injury-Report_2023-01-10_05PM.pdf?x=1",
        BASE + "Report_2023-01-10_05PM.pdf",
        BASE + "sub/Injury-Report_2023-01-10_05PM.pdf",
        BASE + "../../x/Injury-Report_2023-01-10_05PM.pdf",
        "https://ak-static.cms.nba.com:8443/referee/injury/Injury-Report_2023-01-10_05PM.pdf",
        "https://u:p@ak-static.cms.nba.com/referee/injury/Injury-Report_2023-01-10_05PM.pdf",
        "https://AK-STATIC.cms.nba.com/referee/injury/Injury-Report_2023-01-10_05PM.pdf",
        "https://[::1/referee/injury/Injury-Report_2023-01-10_05PM.pdf",
    ],
)
def test_rejects_non_official_or_malformed_urls(url):
    with pytest.raises(BackfillError):
        backfill.parse_report_url(url)


def test_report_url_uses_the_era_format():
    hourly = datetime(2025, 12, 21, 17, 30, tzinfo=EASTERN)
    quarter = datetime(2025, 12, 22, 9, 15, tzinfo=EASTERN)
    assert backfill.report_url(hourly).endswith("Injury-Report_2025-12-21_05PM.pdf")
    assert backfill.report_url(quarter).endswith("Injury-Report_2025-12-22_09_15AM.pdf")
    with pytest.raises(BackfillError):
        backfill.report_url(datetime(2025, 12, 21, 17, 0, tzinfo=EASTERN))
    for slot in (hourly, quarter):
        assert backfill.parse_report_url(backfill.report_url(slot)) == slot


def test_day_slots_switch_cadence_on_the_transition_morning():
    before = backfill.day_slots(date(2024, 1, 5), 9, 23)
    assert len(before) == 15 and all(slot.minute == 30 for slot in before)
    transition = backfill.day_slots(date(2025, 12, 22), 8, 9)
    assert [slot.strftime("%H:%M") for slot in transition] == [
        "08:30",
        "09:00",
        "09:15",
        "09:30",
        "09:45",
    ]
    assert len(backfill.day_slots(date(2026, 1, 5), 9, 23)) == 60


def test_season_of_rolls_over_in_august():
    assert backfill.season_of(date(2022, 7, 31)) == "2021-22"
    assert backfill.season_of(date(2022, 8, 1)) == "2022-23"


def test_plan_dedupes_keeps_expected_sha_and_rejects_conflicts():
    url = BASE + "Injury-Report_2023-01-10_05PM.pdf"
    plan, rejected = backfill.build_plan(
        [(url, None), (url, "a" * 64), ("https://example.com/x.pdf", None)]
    )
    assert [item.expected_sha256 for item in plan] == ["a" * 64]
    assert len(rejected) == 1
    with pytest.raises(BackfillError):
        backfill.build_plan([(url, "a" * 64), (url, "b" * 64)])


def test_plan_round_trips(tmp_path):
    plan, _ = backfill.build_plan([(BASE + "Injury-Report_2023-01-10_05PM.pdf", "c" * 64)])
    path = tmp_path / "plan.json"
    backfill.write_plan(path, plan, ["manifest.csv"])
    assert backfill.read_plan(path) == plan


def test_manifest_rows_validate_sha(tmp_path):
    good = tmp_path / "good.csv"
    good.write_text(f"url,sha256\n{BASE}Injury-Report_2023-01-10_05PM.pdf,{'D' * 64}\n")
    assert backfill.manifest_rows(good)[0][1] == "d" * 64
    bad = tmp_path / "bad.csv"
    bad.write_text(f"url,sha256\n{BASE}Injury-Report_2023-01-10_05PM.pdf,nothex\n")
    with pytest.raises(BackfillError):
        backfill.manifest_rows(bad)


class FakeFetcher:
    def __init__(self, responses):
        self.responses = responses
        self.calls: list[str] = []

    def __call__(self, url, headers, timeout):
        self.calls.append(url)
        assert headers["User-Agent"] == backfill.USER_AGENT
        status, body = self.responses[url]
        return FetchResponse(status, body, {"content-type": "application/pdf"}, url)


def _item(name: str, sha: str | None = None) -> PlannedReport:
    url = BASE + name
    slot = backfill.parse_report_url(url)
    return PlannedReport(slot, url, backfill.season_of(slot.date()), sha)


def _client(fetcher):
    return PoliteClient(fetcher=fetcher, min_interval=0, jitter=0, sleep_fn=lambda _s: None)


NOW = datetime(2026, 12, 15, 20, 0, tzinfo=UTC)


def test_fetch_stores_immutable_pdfs_and_records_unpublished_slots(tmp_path: Path):
    stored = _item("Injury-Report_2023-01-10_05PM.pdf", sha=None)
    missing = _item("Injury-Report_2023-01-10_06PM.pdf")
    fetcher = FakeFetcher({stored.url: (200, PDF), missing.url: (403, S3_DENIED)})
    counts = backfill.fetch_plan(
        tmp_path, [stored, missing], client=_client(fetcher), now_fn=lambda: NOW
    )
    assert counts["stored"] == 1 and counts["not_published"] == 1
    receipts = backfill.read_receipts(tmp_path)
    obj = tmp_path / receipts[0]["object_relpath"]
    assert obj.read_bytes() == PDF
    assert stat.S_IMODE(obj.stat().st_mode) == 0o444
    # A rerun makes no requests: both outcomes are terminal.
    again = backfill.fetch_plan(tmp_path, [stored, missing], client=_client(fetcher))
    assert again["skipped_done"] == 2 and len(fetcher.calls) == 2


def test_non_s3_403_is_a_retryable_failure_and_stops_the_run(tmp_path: Path):
    items = [_item(f"Injury-Report_2023-01-{day:02d}_05PM.pdf") for day in range(1, 6)]
    fetcher = FakeFetcher({item.url: (403, b"<html>blocked</html>") for item in items})
    counts = backfill.fetch_plan(
        tmp_path, items, client=_client(fetcher), max_consecutive_failures=3, now_fn=lambda: NOW
    )
    assert counts["failed"] == 3 and counts["stopped_early"] == 1
    assert len(fetcher.calls) == 3


def test_fetch_flags_manifest_mismatch_and_respects_limit_and_priority(tmp_path: Path):
    quarter = _item("Injury-Report_2026-01-05_05_15PM.pdf")
    half = _item("Injury-Report_2026-01-05_05_30PM.pdf", sha="0" * 64)
    fetcher = FakeFetcher({quarter.url: (200, PDF), half.url: (200, PDF)})
    counts = backfill.fetch_plan(
        tmp_path, [quarter, half], client=_client(fetcher), limit=1, now_fn=lambda: NOW
    )
    assert fetcher.calls == [half.url]
    assert counts["sha_mismatch"] == 1 and counts["remaining"] == 1
    assert backfill.read_receipts(tmp_path)[0]["manifest_match"] is False


def test_fetch_rejects_non_pdf_bodies(tmp_path: Path):
    item = _item("Injury-Report_2023-01-10_05PM.pdf")
    fetcher = FakeFetcher({item.url: (200, b"<html>not a pdf</html>")})
    counts = backfill.fetch_plan(tmp_path, [item], client=_client(fetcher), now_fn=lambda: NOW)
    assert counts["failed"] == 1
    assert not (tmp_path / "objects").exists()


def test_ingest_mirror_maps_names_and_checks_sha(tmp_path: Path):
    mirror = tmp_path / "mirror" / "2023-01-10"
    mirror.mkdir(parents=True)
    (mirror / "Injury-Report_2023-01-10_05PM.pdf").write_bytes(PDF)
    (mirror / "Injury-Report_2023-01-10_06PM.pdf").write_bytes(PDF)
    import hashlib

    plan = [_item("Injury-Report_2023-01-10_05PM.pdf", sha=hashlib.sha256(PDF).hexdigest())]
    store = tmp_path / "store"
    counts = backfill.ingest_mirror(store, plan, tmp_path / "mirror", "github:x/y@abc")
    assert counts == {
        "stored": 1,
        "failed": 0,
        "skipped_done": 0,
        "not_in_plan": 1,
        "sha_mismatch": 0,
    }
    receipt = backfill.read_receipts(store)[0]
    assert receipt["manifest_match"] is True and receipt["source"] == "github:x/y@abc"
    again = backfill.ingest_mirror(store, plan, tmp_path / "mirror", "github:x/y@abc")
    assert again["skipped_done"] == 1


def test_cli_plan_from_manifest_and_slot_dates(tmp_path: Path, capsys):
    manifest = tmp_path / "m.csv"
    manifest.write_text(f"url,sha256\n{BASE}Injury-Report_2023-01-10_05PM.pdf,{'e' * 64}\n")
    dates = tmp_path / "dates.txt"
    dates.write_text("2023-04-20\n")
    out = tmp_path / "plan.json"
    assert (
        backfill.main(
            [
                "plan",
                str(out),
                "--manifest",
                str(manifest),
                "--slot-dates",
                str(dates),
                "--first-hour",
                "17",
                "--last-hour",
                "18",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["planned"] == 3
    assert len(backfill.read_plan(out)) == 3


def test_cli_refuses_relative_store(tmp_path: Path):
    plan = tmp_path / "plan.json"
    backfill.write_plan(plan, [], [])
    with pytest.raises(SystemExit):
        backfill.main(["fetch", str(plan), "relative/store"])


@pytest.mark.parametrize(
    "name",
    [
        "Injury-Report_2023-01-10_05_30PM.pdf",  # minute name before the quarter-hour era
        "Injury-Report_2026-01-05_05PM.pdf",  # hour-only name after it
        "Injury-Report_2023-02-30_05PM.pdf",  # impossible date
    ],
)
def test_rejects_names_from_the_wrong_era_or_impossible_dates(name):
    with pytest.raises(BackfillError):
        backfill.parse_report_url(BASE + name)


def test_recent_access_denied_is_not_terminal(tmp_path: Path):
    item = _item("Injury-Report_2026-12-15_02_45PM.pdf")  # 19:45 UTC, 15 min before NOW
    fetcher = FakeFetcher({item.url: (403, S3_DENIED)})
    counts = backfill.fetch_plan(tmp_path, [item], client=_client(fetcher), now_fn=lambda: NOW)
    assert counts["not_yet_published"] == 1 and counts["not_published"] == 0
    assert backfill._terminal_urls(tmp_path) == set()


class RetryingFetcher:
    def __init__(self, status: int):
        self.status = status
        self.calls = 0

    def __call__(self, url, headers, timeout):
        from urllib.error import HTTPError

        self.calls += 1
        raise HTTPError(url, self.status, "busy", {}, None)  # type: ignore[arg-type]


def test_limit_counts_requests_including_retries(tmp_path: Path):
    items = [_item(f"Injury-Report_2023-01-{day:02d}_05PM.pdf") for day in range(1, 6)]
    fetcher = RetryingFetcher(503)
    counts = backfill.fetch_plan(
        tmp_path, items, client=_client(fetcher), limit=4, now_fn=lambda: NOW
    )
    assert fetcher.calls == 4
    assert counts["failed"] == 2 and counts["remaining"] == 3


def test_unexpected_errors_become_failed_receipts(tmp_path: Path):
    import http.client

    def broken(url, headers, timeout):
        raise http.client.IncompleteRead(b"partial")

    item = _item("Injury-Report_2023-01-10_05PM.pdf")
    client = PoliteClient(
        fetcher=broken, min_interval=0, jitter=0, max_retries=1, sleep_fn=lambda _s: None
    )
    counts = backfill.fetch_plan(tmp_path, [item], client=client, now_fn=lambda: NOW)
    assert counts["failed"] == 1
    assert backfill.read_receipts(tmp_path)[0]["outcome"] == "failed"


def test_client_and_cli_reject_bad_pacing(tmp_path: Path):
    with pytest.raises(BackfillError):
        PoliteClient(min_interval=float("nan"))
    plan = tmp_path / "plan.json"
    backfill.write_plan(plan, [], [])
    with pytest.raises(SystemExit):
        backfill.main(["fetch", str(plan), str(tmp_path / "s"), "--min-interval", "nan"])
    with pytest.raises(SystemExit):
        backfill.main(["fetch", str(plan), str(tmp_path / "s"), "--limit", "0"])


def test_torn_final_receipt_is_ignored_and_repaired(tmp_path: Path):
    good = {"url": BASE + "Injury-Report_2023-01-10_05PM.pdf", "outcome": "stored"}
    (tmp_path / "receipts.jsonl").write_text(json.dumps(good) + '\n{"url": "tor')
    assert backfill.read_receipts(tmp_path) == [good]
    item = _item("Injury-Report_2023-01-11_05PM.pdf")
    fetcher = FakeFetcher({item.url: (200, PDF)})
    backfill.fetch_plan(tmp_path, [item], client=_client(fetcher), now_fn=lambda: NOW)
    lines = (tmp_path / "receipts.jsonl").read_text().splitlines()
    assert len(lines) == 2 and all(json.loads(line) for line in lines)


def _write_raw_plan(path: Path, rows: list[dict[str, object]]) -> None:
    payload = {"version": backfill.PLAN_VERSION, "sources": [], "reports": rows}
    path.write_text(json.dumps(payload))


def test_read_plan_rejects_duplicates_bad_season_and_bad_sha(tmp_path: Path):
    row = _item("Injury-Report_2023-01-10_05PM.pdf").as_json()
    cases = [
        [row, row],
        [{**row, "season": "2023-24"}],
        [{**row, "expected_sha256": "xyz"}],
    ]
    for index, rows in enumerate(cases):
        path = tmp_path / f"plan{index}.json"
        _write_raw_plan(path, rows)
        with pytest.raises(BackfillError):
            backfill.read_plan(path)


def test_redirect_guard_refuses_every_redirect():
    from urllib.error import HTTPError

    guard = backfill._HostGuard()
    for target in (BASE + "Injury-Report_2023-01-10_06PM.pdf", "https://evil.example/x.pdf"):
        with pytest.raises(HTTPError):
            guard.redirect_request(None, None, 302, "Found", {}, target)


def test_unpublished_answer_for_another_url_is_not_terminal(tmp_path: Path):
    item = _item("Injury-Report_2023-01-10_05PM.pdf")
    other = BASE + "Injury-Report_2023-01-10_09PM.pdf"

    def redirected(url, headers, timeout):
        return FetchResponse(403, S3_DENIED, {}, other)

    counts = backfill.fetch_plan(tmp_path, [item], client=_client(redirected), now_fn=lambda: NOW)
    assert counts["failed"] == 1 and counts["not_published"] == 0
    assert backfill._terminal_urls(tmp_path) == set()


def test_cli_caps_the_run_limit(tmp_path: Path):
    plan = tmp_path / "plan.json"
    backfill.write_plan(plan, [], [])
    with pytest.raises(SystemExit):
        backfill.main(["fetch", str(plan), str(tmp_path / "s"), "--limit", "2001"])
