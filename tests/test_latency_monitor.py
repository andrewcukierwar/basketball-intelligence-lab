"""Metadata-only latency monitor (#255). Fixture fetches only; no network."""

from __future__ import annotations

import http.client
import io
import json
import stat
import urllib.request
import urllib.response
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from bil import latency_monitor as m

NOW = datetime(2026, 12, 1, 14, 35, tzinfo=UTC)


def _payload(target: m.Target, version: int) -> m.Response:
    """A synthetic response per target kind; ``version`` moves update times forward."""
    stamp = f"2026-12-01T{12 + version:02d}:08:00Z"
    if target.kind == "partition_head":
        return m.Response(
            200,
            {
                "Last-Modified": f"Tue, 01 Dec 2026 {12 + version:02d}:45:21 GMT",
                "ETag": f'"etag-{version}"',
                "Content-Length": str(1000 + version),
            },
        )
    if target.kind == "billmill_metadata":
        body = {
            "datasets": {
                "game_rotations": {
                    "source": "stats",
                    "first_season": 1997,
                    "last_season": 2027,
                    "updated": stamp,
                    "rows": 123,  # not kept
                }
            },
            "secret_values": [1, 2, 3],  # not kept
        }
    elif target.kind == "workflow_runs":
        body = {
            "workflow_runs": [
                {
                    "id": 7,
                    "event": "schedule",
                    "status": "completed",
                    "conclusion": "success",
                    "created_at": stamp,
                    "run_started_at": stamp,
                    "updated_at": stamp,
                    "head_sha": "abc",
                    "logs_url": "https://example.invalid/not-kept",
                }
            ]
        }
    elif target.kind == "release":
        body = {
            "tag_name": target.url.rsplit("/", 1)[1],
            "assets": [
                {
                    "id": 1,
                    "name": "pbp_regular_2027.parquet",
                    "size": 5000 + version,
                    "created_at": stamp,
                    "updated_at": stamp,
                    "digest": f"sha256:{version:064d}",
                    "browser_download_url": "https://example.invalid/not-kept",
                }
            ],
        }
    elif target.kind == "commits":
        body = [{"sha": "c" * 40, "commit": {"committer": {"date": stamp}, "message": "upd\nx"}}]
    else:
        files = [{"path": "nbastatsv3_2025.tar.xz", "type": "blob", "size": 9, "sha": "a" * 40}]
        if version >= 2:
            files.append(
                {"path": "nbastatsv3_2026.tar.xz", "type": "blob", "size": 5, "sha": "b" * 40}
            )
        body = {"truncated": False, "tree": files}
    return m.Response(200, {"Content-Type": "application/json"}, json.dumps(body).encode())


class FakeFetch:
    def __init__(self, version: int = 0) -> None:
        self.version = version
        self.calls: list[m.Target] = []

    def __call__(self, target: m.Target) -> m.Response:
        self.calls.append(target)
        return _payload(target, self.version)


def _clock(start: datetime):  # type: ignore[no-untyped-def]
    ticks = iter(start + timedelta(seconds=i) for i in range(10_000))
    return lambda: next(ticks)


def test_registered_targets_are_metadata_only() -> None:
    items = m.targets()
    assert len({t.target_id for t in items}) == len(items)
    for target in items:
        m.check_target(target)
        if target.kind == "partition_head":
            assert target.method == "HEAD"
            assert "season=2027" in target.url
        else:
            assert target.method == "GET"
    assert not any("nba.com" in t.url for t in items)


@pytest.mark.parametrize(
    "target",
    [
        # A data partition must never be read with GET.
        m.Target(
            "x",
            "https://basketball-data.billmill.org/nba/stats/game_rotations/season=2027/data.parquet",
            "GET",
            "partition_head",
        ),
        m.Target(
            "x",
            "https://basketball-data.billmill.org/nba/raw/stats/2027/playbyplay/1.json.gz",
            "GET",
            "billmill_metadata",
        ),
        m.Target(
            "x",
            "https://github.com/ramirobentes/nba_data/releases/download/pbp/pbp_regular_2027.parquet",
            "GET",
            "release",
        ),
        m.Target(
            "x",
            "https://raw.githubusercontent.com/shufinskiy/nba_data/main/datasets/x_2026.tar.xz",
            "GET",
            "tree",
        ),
        m.Target(
            "x", "https://api.github.com/repos/a/b/contents/datasets/x_2026.tar.xz", "GET", "tree"
        ),
        m.Target("x", "https://cdn.nba.com/static/json/x.json", "HEAD", "partition_head"),
        m.Target("x", "https://stats.nba.com/stats/x", "GET", "billmill_metadata"),
        m.Target("x", "http://api.github.com/repos/a/b/commits", "GET", "commits"),
        m.Target("x", "https://api.github.com/repos/a/b/commits", "HEAD", "commits"),
        # N1: nba.net, case and trailing dots, HEAD host and path, dot segments, escapes.
        m.Target("x", "https://stats.nba.net/x", "HEAD", "partition_head"),
        m.Target("x", "https://CDN.NBA.COM./static/x.json", "HEAD", "partition_head"),
        m.Target("x", "https://Stats.Nba.Com/stats/x", "GET", "billmill_metadata"),
        m.Target(
            "x",
            "https://api.github.com/repos/a/b/stats/x/season=2027/data.parquet",
            "HEAD",
            "partition_head",
        ),
        m.Target(
            "x",
            "https://basketball-data.billmill.org/nba/raw/stats/2027/playbyplay/1.json.gz",
            "HEAD",
            "partition_head",
        ),
        m.Target(
            "x",
            "https://api.github.com/repos/a/b/git/trees/main:datasets/../../contents/x",
            "GET",
            "tree",
        ),
        m.Target("x", "https://api.github.com/repos/a/b/git/trees/main/..", "GET", "tree"),
        m.Target("x", "https://api.github.com/repos/a/b/git/trees/main%2F..", "GET", "tree"),
        m.Target(
            "x",
            "https://basketball-data.billmill.org/nba/stats/a/season=2027/../data.parquet",
            "HEAD",
            "partition_head",
        ),
    ],
)
def test_check_target_refuses_value_reads(target: m.Target) -> None:
    with pytest.raises(m.MonitorError):
        m.check_target(target)


def test_capture_keeps_only_allowlisted_metadata(tmp_path: Path) -> None:
    fetch = FakeFetch()
    result = m.capture(tmp_path, NOW, fetch=fetch, clock=_clock(NOW))
    assert result["outcome"] == "captured"
    assert result["failures"] == []
    receipt = tmp_path / "receipts" / "2026-12-01" / "14Z"
    manifest = m.validate_receipt(receipt)
    assert manifest["targets"] == [t.target_id for t in m.targets()]
    observations = json.loads((receipt / "observations.json").read_text())
    text = json.dumps(observations)
    for dropped in ("secret_values", "rows", "logs_url", "browser_download_url"):
        assert dropped not in text
    heads = [o for o in observations if o["method"] == "HEAD"]
    assert heads and all("body_sha256" not in o for o in heads)
    gets = [o for o in observations if o["method"] == "GET"]
    assert all(len(o["body_sha256"]) == 64 for o in gets)
    assert sorted(p.name for p in receipt.iterdir()) == ["manifest.json", "observations.json"]


def test_capture_is_idempotent_and_never_rewrites(tmp_path: Path) -> None:
    m.capture(tmp_path, NOW, fetch=FakeFetch(0), clock=_clock(NOW))
    receipt = tmp_path / "receipts" / "2026-12-01" / "14Z"
    before = {p.name: p.read_bytes() for p in receipt.iterdir()}
    second = FakeFetch(5)
    again = m.capture(tmp_path, NOW + timedelta(minutes=10), fetch=second, clock=_clock(NOW))
    assert again["outcome"] == "unchanged"
    assert second.calls == []
    assert {p.name: p.read_bytes() for p in receipt.iterdir()} == before
    assert not [p for p in receipt.parent.iterdir() if p.name.startswith(".")]


def test_tampered_receipt_is_refused(tmp_path: Path) -> None:
    m.capture(tmp_path, NOW, fetch=FakeFetch(), clock=_clock(NOW))
    receipt = tmp_path / "receipts" / "2026-12-01" / "14Z"
    observations = receipt / "observations.json"
    assert stat.S_IMODE(observations.stat().st_mode) == 0o444
    assert stat.S_IMODE(receipt.stat().st_mode) == 0o555
    with pytest.raises(PermissionError):
        observations.write_text("[]\n")
    receipt.chmod(0o755)
    observations.chmod(0o644)
    observations.write_text("[]\n")
    with pytest.raises(m.MonitorError):
        m.capture(tmp_path, NOW, fetch=FakeFetch(), clock=_clock(NOW))


def test_capture_window_and_naive_clock(tmp_path: Path) -> None:
    out = m.capture(tmp_path, NOW, fetch=FakeFetch(), until=date(2026, 11, 30))
    assert out["outcome"] == "outside_capture_window"
    assert not (tmp_path / "receipts").exists()
    with pytest.raises(m.MonitorError):
        m.capture(tmp_path, NOW.replace(tzinfo=None), fetch=FakeFetch())


def test_failed_fetch_is_recorded_not_raised(tmp_path: Path) -> None:
    def failing(target: m.Target) -> m.Response:
        if target.target_id == "bentes/release/pbp":
            raise TimeoutError("slow")
        if target.kind == "release":
            raise m.FetchRefused("redirected")
        if target.kind == "partition_head":
            return m.Response(404, {})
        return _payload(target, 0)

    result = m.capture(tmp_path, NOW, fetch=failing, clock=_clock(NOW))
    assert result["outcome"] == "captured"
    assert set(result["failures"]) == {
        *(f"bentes/release/{tag}" for tag in m.BENTES_TAGS),
        *(f"billmill/{t}/season=2027" for t in m.BILLMILL_TABLES),
    }


def test_head_with_body_is_a_contract_violation(tmp_path: Path) -> None:
    def leaky(target: m.Target) -> m.Response:
        response = _payload(target, 0)
        if target.method == "HEAD":
            return m.Response(200, response.headers, b"PAR1values")
        return response

    with pytest.raises(m.MonitorError):
        m.capture(tmp_path, NOW, fetch=leaky, clock=_clock(NOW))
    assert not (tmp_path / "receipts" / "2026-12-01" / "14Z").exists()


def _three_receipts(root: Path) -> None:
    for hour, version in ((12, 0), (13, 0), (15, 2)):
        at = NOW.replace(hour=hour)
        m.capture(root, at, fetch=FakeFetch(version), clock=_clock(at))


def test_report_is_deterministic_and_finds_versions(tmp_path: Path) -> None:
    _three_receipts(tmp_path)
    first = m.write_report(tmp_path, tmp_path / "a.json")
    second = m.write_report(tmp_path, tmp_path / "b.json")
    assert first["sha256"] == second["sha256"]
    assert (tmp_path / "a.json").read_bytes() == (tmp_path / "b.json").read_bytes()
    report = json.loads((tmp_path / "a.json").read_text())
    assert report["receipts"] == 3
    assert report["first_slot"] == "2026-12-01/12Z"
    assert report["shufinskiy_nba_2026_archives_seen"] == ["nbastatsv3_2026.tar.xz"]
    changed = {c["item"] for c in report["changes"]}
    assert "billmill/game_rotations/season=2027" in changed
    assert "bentes/release/pbp/pbp_regular_2027.parquet" in changed
    head = next(c for c in report["changes"] if c["item"] == "billmill/team_game_logs/season=2027")
    assert head["published_hint"] == "2026-12-01T14:45:21+00:00"
    assert head["first_observed_at"].startswith("2026-12-01T15:35")
    assert head["observation_lag_h"] == pytest.approx(0.833, abs=0.01)


def test_report_skips_invalid_receipts(tmp_path: Path) -> None:
    _three_receipts(tmp_path)
    bad = tmp_path / "receipts" / "2026-12-01" / "13Z" / "manifest.json"
    bad.parent.chmod(0o755)
    bad.chmod(0o644)
    bad.write_text("{}")
    report = m.report(tmp_path)
    assert report["receipts"] == 2
    assert report["invalid_receipts"] == ["2026-12-01/13Z"]


def test_report_on_empty_root(tmp_path: Path) -> None:
    report = m.report(tmp_path)
    assert report["receipts"] == 0 and report["changes"] == []


def test_report_summarizes_current_season_items(tmp_path: Path) -> None:
    _three_receipts(tmp_path)
    current = m.report(tmp_path)["current_season_items"]
    assert current["bentes/release/pbp/pbp_regular_2027.parquet"]["versions"] == 2
    assert current["billmill/metadata/game_rotations"]["latest_published_hint"] == (
        "2026-12-01T14:08:00Z"
    )
    assert "shufinskiy/tree/datasets/nbastatsv3_2025.tar.xz" not in current


def test_launchd_template_is_staggered_from_the_55_job() -> None:
    import plistlib

    template = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "launchd"
        / "com.basketball-intelligence-lab.latency-monitor.plist"
    )
    plist = plistlib.loads(template.read_bytes())
    assert plist["StartCalendarInterval"] == {"Minute": 35}  # #55 runs at minute 05
    arguments = plist["ProgramArguments"]
    assert arguments[arguments.index("-m") + 1] == "bil.latency_monitor"
    assert arguments[-4:] == ["__RUNTIME__/data", "capture", "--until", "__UNTIL__"]
    assert "-I" not in arguments  # isolated mode would drop PYTHONPATH


def test_targets_command_makes_no_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("no request may be made")

    monkeypatch.setattr(m, "opener", refuse)
    m.main([str(tmp_path), "targets"])
    listed = json.loads(capsys.readouterr().out)["targets"]
    assert [t["target_id"] for t in listed] == [t.target_id for t in m.targets()]
    assert not (tmp_path / "receipts").exists()


class FakeHTTPS(urllib.request.HTTPSHandler):
    """Answers every HTTPS request locally; records each URL it is asked to open."""

    def __init__(self, status: int, location: str | None = None, body: bytes = b"{}") -> None:
        super().__init__()
        self.status, self.location, self.body = status, location, body
        self.calls: list[str] = []

    def https_open(self, req: urllib.request.Request) -> urllib.response.addinfourl:
        self.calls.append(req.full_url)
        headers = http.client.HTTPMessage()
        if self.location:
            headers["Location"] = self.location
        response = urllib.response.addinfourl(
            io.BytesIO(self.body), headers, req.full_url, code=self.status
        )
        response.msg = "fake"  # type: ignore[attr-defined]
        return response


def _metadata_target() -> m.Target:
    return next(t for t in m.targets() if t.target_id == "billmill/metadata")


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize(
    "location",
    [
        "https://cdn.nba.com/static/json/liveData/playbyplay/playbyplay_1.json",
        "http://basketball-data.billmill.org/nba/metadata.json",
        "https://basketball-data.billmill.org/nba/stats/game_events/season=2027/data.parquet",
    ],
)
def test_http_fetch_refuses_redirects_without_following(status: int, location: str) -> None:
    handler = FakeHTTPS(status, location)
    director = urllib.request.build_opener(m.NoRedirect, handler)
    with pytest.raises(m.FetchRefused):
        m.http_fetch(_metadata_target(), director)
    assert handler.calls == [_metadata_target().url]  # the redirect target was never opened


def test_observe_records_a_refused_redirect(tmp_path: Path) -> None:
    handler = FakeHTTPS(302, "https://stats.nba.com/stats/x")
    director = urllib.request.build_opener(m.NoRedirect, handler)

    def fetch(target: m.Target) -> m.Response:
        return m.http_fetch(target, director)

    result = m.capture(
        tmp_path, NOW, fetch=fetch, clock=_clock(NOW), registered=[_metadata_target()]
    )
    assert result["failures"] == ["billmill/metadata"]
    receipt = tmp_path / "receipts" / "2026-12-01" / "14Z" / "observations.json"
    (observation,) = json.loads(receipt.read_text())
    assert observation["error"] == "FetchRefused"
    assert handler.calls == [_metadata_target().url]


def test_http_fetch_reads_metadata_and_heads_without_body() -> None:
    handler = FakeHTTPS(200, body=b'{"datasets": {}}')
    director = urllib.request.build_opener(m.NoRedirect, handler)
    response = m.http_fetch(_metadata_target(), director)
    assert (response.status, response.body) == (200, b'{"datasets": {}}')
    head = next(t for t in m.targets() if t.method == "HEAD")
    assert m.http_fetch(head, director).body == b""


def test_http_fetch_checks_before_any_request() -> None:
    handler = FakeHTTPS(200)
    director = urllib.request.build_opener(m.NoRedirect, handler)
    with pytest.raises(m.MonitorError):
        m.http_fetch(m.Target("x", "https://cdn.nba.com/x", "HEAD", "partition_head"), director)
    assert handler.calls == []


def test_production_opener_refuses_redirects() -> None:
    handlers = m.opener().handlers
    assert any(isinstance(h, m.NoRedirect) for h in handlers)
    assert not any(type(h) is urllib.request.HTTPRedirectHandler for h in handlers)


def test_unexpected_metadata_shape_fails_one_target_only(tmp_path: Path) -> None:
    def odd(target: m.Target) -> m.Response:
        if target.kind == "commits":
            body = [{"sha": "c", "commit": {"committer": None, "message": None}}]
            return m.Response(200, {}, json.dumps(body).encode())
        if target.kind == "release":
            return m.Response(200, {}, json.dumps({"assets": 7}).encode())
        return _payload(target, 0)

    result = m.capture(tmp_path, NOW, fetch=odd, clock=_clock(NOW))
    assert result["outcome"] == "captured"
    assert set(result["failures"]) == {f"bentes/release/{tag}" for tag in m.BENTES_TAGS}
    receipt = tmp_path / "receipts" / "2026-12-01" / "14Z" / "observations.json"
    observations = {o["target_id"]: o for o in json.loads(receipt.read_text())}
    assert observations["shufinskiy/commits/datasets"]["metadata"] == [
        {"sha": "c", "committed_at": None, "message": ""}
    ]
    assert observations["bentes/release/pbp"]["error"] == "unexpected_metadata_shape"


def test_report_skips_non_iso_and_naive_hints(tmp_path: Path) -> None:
    for hour, stamp in ((12, "2026-12-01T12:08:00"), (13, "not a date"), (14, "2026-12-01")):

        def fetch(target: m.Target, stamp: str = stamp) -> m.Response:
            if target.kind != "billmill_metadata":
                return _payload(target, 0)
            body = {"datasets": {"game_rotations": {"updated": stamp}}}
            return m.Response(200, {}, json.dumps(body).encode())

        at = NOW.replace(hour=hour)
        m.capture(tmp_path, at, fetch=fetch, clock=_clock(at))
    report = m.report(tmp_path)
    changes = [c for c in report["changes"] if c["item"] == "billmill/metadata/game_rotations"]
    assert len(changes) == 2 and all(c["observation_lag_h"] is None for c in changes)
    assert "billmill/metadata" not in report["update_hours_utc"]


def test_install_script_never_invokes_launchctl() -> None:
    text = (
        Path(__file__).resolve().parents[1] / "scripts" / "install_latency_monitor.sh"
    ).read_text()
    in_heredoc = False
    for line in text.splitlines():
        stripped = line.strip()
        if in_heredoc:
            in_heredoc = stripped != "EOF"
            continue
        if stripped.startswith("cat <<EOF"):
            in_heredoc = True
            continue
        if stripped.startswith("#"):
            continue
        assert "launchctl" not in line, line
        assert "LaunchAgents" not in line, line
    assert "date -u -v+13d" in text  # 14 UTC dates, with --until inclusive
