"""Mirror capture store: immutability, flags, failures and host allow-list (#256). No network."""

from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from bil.data import mirror_capture as mc


def parquet_bytes(tmp_path: Path, rows: int, columns: tuple[str, ...] = ("a", "b")) -> bytes:
    path = tmp_path / f"fx-{rows}-{'-'.join(columns)}.parquet"
    select = ", ".join(f"i AS {c}" for c in columns)
    with duckdb.connect() as connection:
        connection.execute(
            f"COPY (SELECT {select} FROM range(?) t(i)) TO ? (FORMAT PARQUET)", [rows, str(path)]
        )
    return path.read_bytes()


class FakeMirror:
    """Serves release inventories, assets and trees from a mutable dict of name -> bytes."""

    def __init__(self, tmp_path: Path, updated: str = "2026-11-30T15:00:00Z") -> None:
        self.updated = updated
        self.files: dict[str, bytes] = {
            "game_matchups_2027.parquet": parquet_bytes(tmp_path, 100),
            "leaguehustlestatsplayer_regular-season_totals_2027.parquet": parquet_bytes(
                tmp_path, 50
            ),
            "player_tracking_defense_2027.parquet": parquet_bytes(tmp_path, 40),
            "rosters_2027.parquet": parquet_bytes(tmp_path, 30),
        }
        self.tags = {
            "nba_stats_game_matchups": ["game_matchups_2027.parquet"],
            "nba_stats_hustle": ["leaguehustlestatsplayer_regular-season_totals_2027.parquet"],
            "nba_stats_game_report_shots": [],  # optional: a missing file is no gap
            "nba_stats_leaguedash": ["player_tracking_defense_2027.parquet"],
            "nba_stats_rosters": ["rosters_2027.parquet"],
        }
        for key in mc.LEAGUEDASH_EXPANSION:
            name = f"{key}_2027.parquet"
            self.files[name] = self.files["player_tracking_defense_2027.parquet"]
            self.tags["nba_stats_leaguedash"].append(name)
        self.urls: list[str] = []
        self.fail: set[str] = set()

    def __call__(self, url: str) -> mc.Response:
        self.urls.append(url)
        if any(token in url for token in self.fail):
            return mc.Response(503, b"", "HTTP 503")
        if "/releases/tags/" in url:
            tag = url.rsplit("/", 1)[1]
            assets = [
                {
                    "name": name,
                    "id": 1000 + len(self.files[name]),
                    "size": len(self.files[name]),
                    "updated_at": self.updated,
                    "digest": "sha256:" + mc.sha256_bytes(self.files[name]),
                }
                for name in self.tags[tag]
            ]
            return mc.Response(200, json.dumps({"assets": assets}).encode())
        if "/releases/download/" in url:
            return mc.Response(200, self.files[url.rsplit("/", 1)[1]])
        if url == mc.SHUF_ROOT_TREE:
            tree = [{"path": "datasets", "type": "tree", "sha": "abc"}]
            return mc.Response(200, json.dumps({"tree": tree}).encode())
        tree = [{"path": f"matchups_{y}.tar.xz", "type": "blob"} for y in range(2017, 2026)]
        return mc.Response(200, json.dumps({"tree": tree, "truncated": False}).encode())


T1 = datetime(2026, 11, 30, 17, 0, 0, tzinfo=UTC)


def run(root: Path, mirror: FakeMirror, moment: datetime, **kwargs):
    return mc.capture(root, fetch=mirror, clock=lambda: moment, sleep=lambda s: None, **kwargs)


def codes(summary: dict, severity: str | None = None) -> set[str]:
    return {f["code"] for f in summary["flags"] if severity in (None, f["severity"])}


def pairs(summary: dict) -> set[tuple[str, str]]:
    return {(f["code"], f["key"]) for f in summary["flags"]}


def test_capture_stores_content_addressed_objects_and_a_verifiable_receipt(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    summary = run(root, mirror, T1)
    assert summary["failures"] == []
    assert summary["requests"] == 25 == len(mirror.urls)
    assert all(mc.host_allowed(u) and "nba.com" not in u for u in mirror.urls)
    capture = mc.load_mirror_capture(root, summary["capture"])
    assert capture.manifest_sha256 == summary["manifest_sha256"]
    roster = capture.asset("roster")
    assert roster is not None
    assert roster.rows == 30 and roster.release_updated_at == "2026-11-30T15:00:00Z"
    assert roster.release_asset_id == 1000 + roster.size_bytes
    assert roster.path == mc.object_relpath(roster.sha256, "parquet")
    assert (root / roster.path).read_bytes() == mirror.files["rosters_2027.parquet"]
    assert capture.asset("shufinskiy:datasets-tree") is not None
    assert codes(summary) == {"first_capture"}
    log = (root / "request-log.tsv").read_text().splitlines()
    assert len(log) == 26 and log[0].startswith("utc\thost")


def test_rerun_is_idempotent_and_never_rewrites_earlier_captures(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    first = run(root, mirror, T1)
    receipt = root / "captures" / first["capture"] / "manifest.json"
    before = receipt.read_bytes()

    def snapshot() -> dict[str, int]:
        return {p.name: p.stat().st_mtime_ns for p in (root / "objects").rglob("*") if p.is_file()}

    objects = snapshot()
    second = run(root, mirror, T1 + timedelta(days=7))
    assert second["capture"] != first["capture"]
    assert receipt.read_bytes() == before
    assert snapshot() == objects
    assert "bytes_unchanged" in codes(second) and codes(second, "warning") == set()
    with pytest.raises(mc.CaptureError, match="already exists"):
        run(root, mirror, T1 + timedelta(days=7))
    assert len(mc.list_captures(root)) == 2


def test_falling_rows_size_and_schema_are_flagged_not_aborted(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    run(root, mirror, T1)
    mirror.files["game_matchups_2027.parquet"] = parquet_bytes(tmp_path, 60)
    mirror.files["player_tracking_defense_2027.parquet"] = parquet_bytes(tmp_path, 40, ("a", "c"))
    mirror.files["rosters_2027.parquet"] = parquet_bytes(tmp_path, 900)
    second = run(root, mirror, T1 + timedelta(days=1))
    assert second["failures"] == []
    found = pairs(second)
    assert ("row_count_fell", "matchups") in found
    assert ("size_changed", "roster") in found and ("size_fell", "roster") not in found
    assert ("schema_changed", "rim") in found
    changed = next(f for f in second["flags"] if f["code"] == "schema_changed")
    assert json.loads(changed["detail"]) == {"added": ["c"], "removed": ["b"], "retyped": []}
    stored = mc.load_mirror_capture(root, second["capture"]).asset("matchups")
    assert stored is not None and stored.rows == 60


def test_http_failures_are_recorded_as_gaps_without_aborting(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    mirror.fail = {"player_tracking_defense_2027.parquet", "git/trees/main"}
    summary = run(root, mirror, T1)
    assert {f["key"] for f in summary["failures"]} == {"rim", "shufinskiy:root-tree"}
    capture = mc.load_mirror_capture(root, summary["capture"])
    assert capture.asset("rim") is None and capture.asset("roster") is not None
    full = run(root, FakeMirror(tmp_path), T1 + timedelta(days=1))
    assert ("asset_not_captured", "rim") not in pairs(full)
    again = run(root, mirror, T1 + timedelta(days=2))
    assert ("asset_not_captured", "rim") in pairs(again)


def test_group_selection_and_missing_inventory_entry(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    run(root, mirror, T1)
    mirror.urls.clear()
    del mirror.tags["nba_stats_rosters"][0]
    summary = run(root, mirror, T1 + timedelta(days=1), groups=("roster",))
    assert [f["key"] for f in summary["failures"]] == ["roster"]
    assert len(mirror.urls) == 1
    with pytest.raises(mc.CaptureError, match="unknown capture groups"):
        run(root, mirror, T1 + timedelta(days=2), groups=("nba",))


def test_digest_mismatch_with_published_inventory_is_flagged(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)

    def swap(url: str) -> mc.Response:
        if url.endswith("rosters_2027.parquet"):
            return mc.Response(200, parquet_bytes(tmp_path, 31))
        return mirror(url)

    summary = mc.capture(root, fetch=swap, clock=lambda: T1, sleep=lambda s: None)
    mismatched = {f["key"] for f in summary["flags"] if f["code"] == "release_digest_mismatch"}
    assert mismatched == {"roster"}


def test_store_refuses_to_overwrite_and_receipt_detects_tampering(tmp_path: Path) -> None:
    root = tmp_path / "store"
    root.mkdir()
    digest, relative, new = mc.store_object(root, b"abc", "json")
    assert new and mc.store_object(root, b"abc", "json") == (digest, relative, False)
    (root / relative).chmod(0o644)
    (root / relative).write_bytes(b"xyz")
    with pytest.raises(mc.CaptureError, match="content address"):
        mc.store_object(root, b"abc", "json")
    store, mirror = tmp_path / "s2", FakeMirror(tmp_path)
    summary = run(store, mirror, T1)
    roster = mc.load_mirror_capture(store, summary["capture"]).asset("roster")
    assert roster is not None
    (store / roster.path).chmod(0o644)
    (store / roster.path).write_bytes(b"tampered")
    with pytest.raises(mc.CaptureError, match="differ from the receipt"):
        mc.load_mirror_capture(store, summary["capture"])


def test_nba_hosts_and_foreign_redirects_are_refused() -> None:
    for url in (
        "https://stats.nba.com/stats/x",
        "https://www.nba.com/robots.txt",
        "http://github.com/x",
        "https://evilgithub.com/x",
    ):
        assert not mc.host_allowed(url)
        with pytest.raises(mc.CaptureError, match="allow-list"):
            mc.http_fetch(url)
    assert mc.host_allowed("https://release-assets.githubusercontent.com/a")
    assert mc.host_allowed("https://api.github.com/repos/x")


def test_each_key_is_compared_with_the_last_receipt_that_held_it(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    run(root, mirror, T1)
    run(root, mirror, T1 + timedelta(days=1), groups=("roster",))
    mirror.files["game_matchups_2027.parquet"] = parquet_bytes(tmp_path, 60)
    weekly = run(root, mirror, T1 + timedelta(days=7), groups=("tracking",))
    found = pairs(weekly)
    assert ("row_count_fell", "matchups") in found
    assert ("bytes_unchanged", "hustle") in found
    assert not any(code in {"asset_not_captured", "new_asset"} for code, _ in found)


def test_redirect_guard_refuses_nba_and_allows_github_asset_hosts() -> None:
    guard = mc._Guard()
    request = mc.Request("https://github.com/x/releases/download/t/a.parquet")
    with pytest.raises(mc.HTTPError, match="allow-list"):
        guard.redirect_request(request, None, 302, "Found", {}, "https://stats.nba.com/a")
    followed = guard.redirect_request(
        request, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/a"
    )
    assert followed is not None and guard.seen == ["https://release-assets.githubusercontent.com/a"]


def test_redirect_targets_are_logged(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)

    def redirecting(url: str) -> mc.Response:
        response = mirror(url)
        if "/releases/download/" in url:
            return mc.Response(
                200, response.body, None, ("https://objects.githubusercontent.com/z",)
            )
        return response

    mc.capture(root, groups=("roster",), fetch=redirecting, clock=lambda: T1, sleep=lambda s: None)
    lines = (root / "redirect-log.tsv").read_text().splitlines()
    assert len(lines) == 2 and lines[1].endswith("https://objects.githubusercontent.com/z")


def test_size_fall_unreadable_receipt_and_same_second_jobs(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    run(root, mirror, T1)
    mirror.files["rosters_2027.parquet"] = parquet_bytes(tmp_path, 30, ("a",))
    second = run(root, mirror, T1 + timedelta(days=1))
    assert ("size_fell", "roster") in pairs(second)
    first = root / "captures" / mc.list_captures(root)[0] / "manifest.json"
    first.chmod(0o644)
    first.write_text("{broken")
    third = run(root, mirror, T1 + timedelta(days=2))
    assert "previous_receipt_unreadable" in codes(third, "warning")
    # Two different jobs in the same second keep separate receipts.
    one = run(root, mirror, T1 + timedelta(days=3), groups=("roster",))
    two = run(root, mirror, T1 + timedelta(days=3), groups=("tracking",))
    assert one["capture"] != two["capture"]


def test_receipts_are_read_only_and_stale_temporaries_are_removed(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    summary = run(root, mirror, T1)
    manifest = root / "captures" / summary["capture"] / "manifest.json"
    assert manifest.stat().st_mode & 0o222 == 0
    stale = root / "objects" / "ab" / ".tmp-1-deadbeef"
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_bytes(b"x")
    old = time.time() - 7200
    os.utime(stale, (old, old))
    assert mc.clean_stale_temporaries(root) == 1 and not stale.exists()


def test_season_rolls_over_in_october() -> None:
    assert mc.current_season_end_year(datetime(2026, 11, 30, tzinfo=UTC)) == 2027
    assert mc.current_season_end_year(datetime(2027, 6, 30, tzinfo=UTC)) == 2027
    assert mc.current_season_end_year(datetime(2027, 10, 1, tzinfo=UTC)) == 2028


def test_expanded_tracking_excludes_invalid_assets(tmp_path: Path) -> None:
    root, mirror = tmp_path / "store", FakeMirror(tmp_path)
    mirror.tags["nba_stats_leaguedash"].remove("player_tracking_drives_2027.parquet")
    good = mirror.files["player_tracking_passing_2027.parquet"]
    footer_start = len(good) - 8 - int.from_bytes(good[-8:-4], "little")
    mirror.files["player_tracking_passing_2027.parquet"] = (
        good[:4] + bytes(footer_start - 4) + good[footer_start:]
    )

    def fetch(url: str) -> mc.Response:
        response = mirror(url)
        if url.endswith("/tags/nba_stats_leaguedash"):
            listing = json.loads(response.body)
            for item in listing["assets"]:
                if item["name"] == "player_tracking_possessions_2027.parquet":
                    del item["id"]
                if item["name"] == "player_tracking_catchshoot_2027.parquet":
                    item["updated_at"] = "yesterday"
                if item["name"] == "player_bio_2027.parquet":
                    item["size"] += 1
                if item["name"] == "player_tracking_pullupshot_2027.parquet":
                    item["digest"] = "sha256:" + "0" * 64
            return mc.Response(200, json.dumps(listing).encode())
        return response

    summary = mc.capture(
        root, groups=("tracking",), fetch=fetch, clock=lambda: T1, sleep=lambda _: None
    )
    assert {f["key"]: f["error"] for f in summary["failures"]} == {
        "player_tracking_drives": "asset absent from the release inventory",
        "player_tracking_passing": "unreadable parquet",
        "player_tracking_possessions": "missing release asset metadata",
        "player_tracking_catchshoot": "missing release asset metadata",
        "player_bio": "release metadata mismatch",
        "player_tracking_pullupshot": "release metadata mismatch",
    }
    receipt = mc.load_mirror_capture(root, summary["capture"])
    for key in mc.LEAGUEDASH_EXPANSION:
        asset = receipt.asset(key)
        if key in {f["key"] for f in summary["failures"]}:
            assert asset is None
        else:
            assert asset is not None and asset.release_asset_id is not None
            assert (root / asset.path).stat().st_mode & 0o777 == 0o444
