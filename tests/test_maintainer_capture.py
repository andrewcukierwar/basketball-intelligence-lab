"""Offline tests for the shared guarded request-list capture (ADR-0051)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError

import pytest

from bil.data import maintainer_capture as mc
from bil.data.local_capture import FetchResponse, PoliteClient


class FakeNet:
    def __init__(self, responses: Mapping[str, bytes | int]) -> None:
        self.responses = dict(responses)
        self.urls: list[str] = []

    def __call__(self, url: str, headers: Mapping[str, str], timeout: int) -> FetchResponse:
        self.urls.append(url)
        result = self.responses.get(url, 404)
        if isinstance(result, int):
            raise HTTPError(url, result, "synthetic", {}, None)  # type: ignore[arg-type]
        return FetchResponse(status=200, body=result, headers={}, final_url=url)


class Clock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


ENV = {"BIL_MAINTAINER_CAPTURE": "1"}


def _client(net: FakeNet) -> PoliteClient:
    return PoliteClient(fetcher=net, min_interval=0.0, jitter=0.0, max_retries=1)


def _ok(raw: bytes) -> tuple[bool, str | None]:
    return (raw.startswith(b"ok"), None if raw.startswith(b"ok") else "not ok")


def _requests(n: int) -> list[mc.CaptureRequest]:
    return [
        mc.CaptureRequest(
            key=f"k{i}", url=f"https://stats.nba.com/stats/x?i={i}", validator=_ok, meta={"i": i}
        )
        for i in range(n)
    ]


def _run(store: Path, net: FakeNet, reqs: list[mc.CaptureRequest], clock: Clock, **kw: int):
    return mc.run_capture(
        store,
        reqs,
        client=_client(net),
        version="t",
        attribution="NBA.com",
        max_requests=kw.get("max_requests", 100),
        confirmed=True,
        env=ENV,
        max_consecutive_failures=kw.get("max_consecutive_failures", 5),
        now_fn=clock,
    )


def test_guard_requires_env_and_flag() -> None:
    with pytest.raises(SystemExit, match="maintainer-run"):
        mc.guard({}, True, what="x")
    with pytest.raises(SystemExit, match="maintainer-run"):
        mc.guard({"BIL_MAINTAINER_CAPTURE": "1"}, False, what="x")
    mc.guard({"BIL_MAINTAINER_CAPTURE": "1"}, True, what="x")
    with pytest.raises(SystemExit, match="requests to NBA hosts"):
        mc.guard({}, True, what="x")
    with pytest.raises(SystemExit, match=r"requests to ESPN \(site\.api\.espn\.com\)\."):
        mc.guard({}, True, what="x", hosts="ESPN (site.api.espn.com)")
    with pytest.raises(SystemExit, match="polite"):
        mc.check_interval(0.5)


def test_capture_records_attempts_and_resumes(tmp_path: Path) -> None:
    reqs = _requests(3)
    net = FakeNet({reqs[0].url: b"ok-0", reqs[1].url: b"bad", reqs[2].url: 503})
    clock = Clock(datetime(2026, 12, 16, tzinfo=UTC))
    manifest = _run(tmp_path, net, reqs, clock)
    assert manifest["counts"] == {"attempted": 3, "ok": 1, "failed": 2}
    assert set(mc.first_valid_observations(tmp_path)) == {"k0"}
    obs = list(mc.iter_observations(tmp_path))
    assert [o["i"] for o in obs] == [0, 1, 2]
    assert all(o["received_utc"] > o["observed_utc"] for o in obs)
    # Invalid bytes are stored as evidence.
    assert obs[1]["sha256"] and not obs[1]["ok"]

    net.responses[reqs[1].url] = b"ok-1"
    net.urls.clear()
    manifest = _run(tmp_path, net, reqs, clock)
    assert manifest["already_captured"] == 1
    assert net.urls == [reqs[1].url, reqs[2].url]
    assert set(mc.first_valid_observations(tmp_path)) == {"k0", "k1"}


def test_never_attempted_requests_go_first(tmp_path: Path) -> None:
    reqs = _requests(4)
    clock = Clock(datetime(2026, 12, 16, tzinfo=UTC))
    net = FakeNet({})
    _run(tmp_path, net, reqs[:2], clock)  # k0, k1 fail
    net.urls.clear()
    _run(tmp_path, net, reqs, clock, max_requests=2)
    assert net.urls == [reqs[2].url, reqs[3].url]


def test_stops_after_consecutive_failures_and_cap(tmp_path: Path) -> None:
    reqs = _requests(6)
    clock = Clock(datetime(2026, 12, 16, tzinfo=UTC))
    manifest = _run(tmp_path / "a", FakeNet({}), reqs, clock, max_consecutive_failures=2)
    assert manifest["stop_reason"] == "consecutive_failures"
    assert manifest["counts"]["attempted"] == 2
    ok = FakeNet({r.url: b"ok" for r in reqs})
    manifest = _run(tmp_path / "b", ok, reqs, clock, max_requests=4)
    assert manifest["stop_reason"] == "max_requests"
    assert manifest["counts"]["ok"] == 4


def test_manifest_written_when_run_raises(tmp_path: Path) -> None:
    reqs = _requests(2)

    def boom(raw: bytes) -> tuple[bool, str | None]:
        raise KeyboardInterrupt

    reqs[0] = mc.CaptureRequest(key="k0", url=reqs[0].url, validator=boom)
    net = FakeNet({r.url: b"ok" for r in reqs})
    with pytest.raises(KeyboardInterrupt):
        _run(tmp_path, net, reqs, Clock(datetime(2026, 12, 16, tzinfo=UTC)))
    (manifest_path,) = tmp_path.glob("captures/*/manifest.json")
    assert json.loads(manifest_path.read_text())["stop_reason"].startswith("error: Keyboard")


def test_duplicate_keys_and_host_allow_list(tmp_path: Path) -> None:
    reqs = _requests(1) * 2
    with pytest.raises(mc.MaintainerCaptureError, match="duplicate"):
        _run(tmp_path, FakeNet({}), reqs, Clock(datetime(2026, 12, 16, tzinfo=UTC)))
    off_list = [mc.CaptureRequest(key="x", url="https://example.com/x", validator=_ok)]
    manifest = _run(
        tmp_path / "b", FakeNet({}), off_list, Clock(datetime(2026, 12, 16, tzinfo=UTC))
    )
    assert manifest["counts"]["failed"] == 1
    (obs,) = mc.iter_observations(tmp_path / "b")
    assert "allow-list" in obs["error"]


def test_parse_utc_requires_offset() -> None:
    assert mc.parse_utc("2026-12-16T01:02:03Z") == datetime(2026, 12, 16, 1, 2, 3, tzinfo=UTC)
    with pytest.raises(mc.MaintainerCaptureError):
        mc.parse_utc("2026-12-16T01:02:03")


def test_run_capture_applies_the_guard_itself(tmp_path: Path) -> None:
    net = FakeNet({})
    for env, confirmed in (({}, True), (ENV, False)):
        with pytest.raises(SystemExit, match=r"maintainer-run.*requests to stats\.nba\.com\."):
            mc.run_capture(
                tmp_path,
                _requests(1),
                client=_client(net),
                version="t",
                attribution="NBA.com",
                max_requests=1,
                confirmed=confirmed,
                env=env,
            )
    assert net.urls == [] and not (tmp_path / "captures").exists()


def test_metadata_may_not_overwrite_receipt_fields(tmp_path: Path) -> None:
    bad = [mc.CaptureRequest(key="k", url="https://stats.nba.com/x", validator=_ok, meta={"ok": 1})]
    with pytest.raises(mc.MaintainerCaptureError, match="metadata"):
        _run(tmp_path, FakeNet({}), bad, Clock(datetime(2026, 12, 16, tzinfo=UTC)))


def test_github_fetch_refuses_other_hosts() -> None:
    assert mc.github_host("https://github.com/sportsdataverse/x/releases/download/t/a.parquet")
    assert mc.github_host("https://release-assets.githubusercontent.com/a")
    assert not mc.github_host("https://stats.nba.com/stats/x")
    assert not mc.github_host("http://github.com/x")
    assert not mc.github_host("https://github.com.evil.example/x")
    with pytest.raises(mc.MaintainerCaptureError):
        mc.github_fetch("https://stats.nba.com/stats/x", user_agent="t")
