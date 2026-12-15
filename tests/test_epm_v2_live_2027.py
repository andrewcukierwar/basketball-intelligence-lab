"""Lean live EPM v2 producer (#677): synthetic checks, no private data."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from bil.evaluation.m11_ratings import canonical_parquet, checked_snapshot
from bil.models.epm import v2_live_2027 as live
from bil.models.epm.v2_outer import GAMMA, _table, write_heads, write_ratings
from bil.models.epm.v2_validate import load_heads, with_heads
from bil.models.expected_impact import Ratings
from bil.models.rapm.multiseason import Rows, SeasonLoad, SeasonPin, build_matrix

FROZEN_EPM_V2 = "0745cf52e51fe10e1a032d817665566bbd438c74939c241c3ec08e25f457b633"
# config_hashes() value for the v1 replay arm (as recorded in published manifests).
FROZEN_V1_REPLAY = "483adc2b5be1d9c1c1c5379680589b2638f3f60ab3782bacc4ec0d7ec4d96248"
OPENING = date(2026, 10, 1)


def _method_kwargs() -> dict[str, object]:
    return {
        "season": 2026,
        "spm_fit_sha256": "1025774a8d327cbb25f6c284b49b9cbd80406e88a0406108a0877bf77b1edd90",
        "frozen_configuration_sha256": FROZEN_EPM_V2,
        "frozen_v1_replay_sha256": FROZEN_V1_REPLAY,
    }


def test_method_digest_is_stable_new_and_method_sensitive() -> None:
    kwargs = _method_kwargs()
    digest = live.method_digest(**kwargs)
    assert digest == live.method_digest(**kwargs)
    assert digest not in {FROZEN_EPM_V2, FROZEN_V1_REPLAY}
    # #697 (ADR-0081): VERSION bumped, so the digest supersedes 17443834....
    assert live.VERSION == "epm-v2-live-2027-v2"
    assert digest != "17443834f95ecbd7788bc1707867ab7984809e606a5fea485a964a9c8e79ed9c"
    # Every method constant feeds the digest; per-origin inputs never do.
    assert digest != live.method_digest(**{**kwargs, "spm_fit_sha256": "b" * 64})
    assert digest != live.method_digest(**kwargs, offense_ridge=4001.0)
    assert digest != live.method_digest(**kwargs, defense_ridge=3999.0)
    assert digest != live.method_digest(**kwargs, half_life_days=730.0)
    assert digest != live.method_digest(**kwargs, window_days=(1, 730))
    assert digest != live.method_digest(**kwargs, version="epm-v2-live-2027-v9")
    assert digest != live.method_digest(**kwargs, module_sha256="0" * 64)
    assert digest != live.method_digest(**{**kwargs, "season": 2025})
    # Per-rebuild inputs never enter the method digest (stable across rebuilds).
    payload = live.method_payload(
        **{k: v for k, v in kwargs.items() if k != "frozen_v1_replay_sha256"}  # type: ignore[arg-type]
    )
    assert "rows_sha256" not in payload and "reconciled" not in str(payload)
    from bil.data.pilot_sources import sha256_file

    assert payload["module_sha256"] == sha256_file(Path(live.__file__))
    assert digest == live.method_digest(**kwargs)
    with pytest.raises(TypeError):
        live.method_digest(**kwargs, rows_sha256="c" * 64)  # type: ignore[call-arg]


def test_input_digest_tracks_feed_without_touching_method() -> None:
    base = {
        "live_receipt": {"manifest_sha256": "m" * 64, "model_row_sha256": "r" * 64},
        "silver_receipt": {"row_manifest_sha256": "s" * 64, "pilot_manifest_sha256": "p" * 64},
        "raw_receipt": {
            "spm_fit_sha256": "a" * 64,
            "spm_manifest_sha256": "b" * 64,
            "box": {
                "2025": {"logs": {"player_game_logs.parquet": "c" * 64}},
                "2026": {"player_game_logs.parquet": "d" * 64},
            },
        },
        "reconciled_dir": Path("/feed/reconciled"),
        "box_dir": Path("/feed/box"),
    }
    core, combined = live.build_input_digest(**base)  # type: ignore[arg-type]
    again_core, again = live.build_input_digest(**base)  # type: ignore[arg-type]
    assert combined == again and core == again_core
    assert core["reconciled_model_row_sha256"] == "r" * 64
    assert core["box_current_player_game_logs_sha256"] == "d" * 64
    changed = {**base, "live_receipt": {**base["live_receipt"], "model_row_sha256": "e" * 64}}
    _, changed_digest = live.build_input_digest(**changed)  # type: ignore[arg-type]
    assert changed_digest != combined


def _arrays(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "game_id": np.array(["0022600001", "0022600001", "0022600002"]),
        "possession_seq": np.array([1, 2, 1]),
        "off_n": np.full(3, 5),
        "def_n": np.full(3, 5),
        "season_start_year": np.full(3, 2026),
        "weight": np.ones(3),
    }
    return {**base, **overrides}


def test_reconciled_array_checks_mirror_silver_view() -> None:
    live.check_reconciled_arrays(**_arrays())  # type: ignore[arg-type]
    for bad, match in [
        ({"weight": np.array([1.0, 0.5, 1.0])}, "unit weight"),
        ({"off_n": np.array([5, 4, 5])}, "five players"),
        ({"possession_seq": np.array([1, 1, 1])}, "keys repeat"),
        ({"season_start_year": np.array([2026, 2026, 2025])}, "season 2026"),
    ]:
        with pytest.raises(ValueError, match=match):
            live.check_reconciled_arrays(**_arrays(**bad))  # type: ignore[arg-type]


def test_live_season_dates_refuse_out_of_scope_rows() -> None:
    def load(day: str) -> SeasonLoad:
        return SimpleNamespace(
            data={"game_date": np.array([day], dtype="datetime64[D]")},
            pin=SimpleNamespace(label="2026-27"),
        )

    assert live.live_season_dates(load("2026-11-15"), 2026)[0] == np.datetime64("2026-11-15")  # type: ignore[arg-type]
    for bad in ("2026-06-30", "2027-07-01"):
        with pytest.raises(ValueError, match="out-of-scope"):
            live.live_season_dates(load(bad), 2026)  # type: ignore[arg-type]


def _synthetic_load() -> SeasonLoad:
    pin = SeasonPin("2026-27", "m" * 64, "live-feed-v1", "r" * 64, "live-feed-v1")
    data = {
        "game_id": np.array(["0022600001"] * 3 + ["0022600002"] * 3),
        "season_type": np.full(6, "regular"),
        "game_date": np.array(["2026-11-14"] * 3 + ["2026-11-15"] * 3, dtype="datetime64[D]"),
        "season_start_year": np.full(6, 2026),
        "period": np.ones(6, dtype=np.int64),
        "possession_seq": np.array([1, 2, 3, 1, 2, 3]),
        "model_points": np.array([0.0, 2.0, 3.0, 1.0, 0.0, 2.0]),
        "off_n": np.full(6, 5),
        "def_n": np.full(6, 5),
    }
    return SeasonLoad(2026, pin, {}, {}, {}, {}, data, set())


def test_mask_reconciled_load_hides_outcomes_and_keeps_private_points() -> None:
    load = _synthetic_load()
    view, private, receipt = live.mask_reconciled_load(
        load,
        weight=np.ones(6),
        stream_revision=np.ones(6, dtype=np.int64),
        game_revision=np.ones(6, dtype=np.int64),
    )
    assert np.isnan(np.asarray(view.data["model_points"], dtype=np.float64)).all()
    assert np.array_equal(private, np.array([0.0, 2.0, 3.0, 1.0, 0.0, 2.0]))
    assert receipt["rows"] == 6 and receipt["games"] == 2
    assert receipt["first_date"] == "2026-11-14" and receipt["last_date"] == "2026-11-15"
    with pytest.raises(ValueError, match="does not align"):
        live.mask_reconciled_load(
            load,
            weight=np.ones(5),
            stream_revision=np.ones(6, dtype=np.int64),
            game_revision=np.ones(6, dtype=np.int64),
        )


def _reveal_universe() -> live.LiveUniverse:
    """Minimal 2026 universe exercising only the outcome clock."""
    universe = live.LiveUniverse.__new__(live.LiveUniverse)
    n_each = 3
    days = np.repeat(
        np.array([date(2026, 11, 14), date(2026, 11, 15)], dtype="datetime64[D]"), n_each
    )
    rows = Rows(
        season=np.full(2 * n_each, 2026, dtype=np.int64),
        playoff=np.zeros(2 * n_each, dtype=bool),
        day=np.repeat([d.toordinal() for d in (date(2026, 11, 14), date(2026, 11, 15))], n_each),
        game=np.repeat([0, 1], n_each),
        game_ids=("0022600001", "0022600002"),
        team_game=np.repeat([0, 1], n_each),
        possession_seq=np.array([1, 2, 3, 1, 2, 3]),
        period=np.ones(2 * n_each, dtype=np.int64),
        y=np.full(2 * n_each, np.nan),
        offense=np.arange(1, 2 * n_each * 5 + 1).reshape(-1, 5),
        defense=np.arange(101, 101 + 2 * n_each * 5).reshape(-1, 5),
        context=np.zeros((2 * n_each, 2)),
        no_livedata=np.zeros(2 * n_each, dtype=bool),
    )
    universe.season = 2026
    universe.opening = OPENING
    universe.rows = rows
    universe.design = build_matrix(rows.offense, rows.defense)
    universe.start = 0
    universe.days = days
    universe.role = np.full(days.size, "regular")
    universe.revealed_through = None
    universe._private_points = np.array([0.0, 2.0, 3.0, 1.0, 0.0, 2.0])
    universe.view = None  # type: ignore[assignment]
    universe.data = None  # type: ignore[assignment]
    return universe


def test_reveal_is_strictly_after_ratings_and_monotone() -> None:
    universe = _reveal_universe()
    day = date(2026, 11, 14)
    assert np.isnan(universe.rows.y).all()  # nothing leaked before the fit
    out = universe.reveal(day, day + timedelta(days=1))
    assert out.tolist() == [0, 1, 2]
    assert np.array_equal(universe.rows.y[:3], [0.0, 200.0, 300.0])
    assert np.isnan(universe.rows.y[3:]).all()  # future day untouched
    with pytest.raises(ValueError, match="cannot move backwards"):
        universe.reveal(day, day + timedelta(days=1))
    nxt = day + timedelta(days=1)
    universe.reveal(nxt, nxt + timedelta(days=1))
    assert np.array_equal(universe.rows.y, [0.0, 200.0, 300.0, 100.0, 0.0, 200.0])


def test_compare_rating_fields_reports_max_delta_and_roster_gaps() -> None:
    exact = live.compare_rating_fields(
        np.array([1, 2]),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
        np.array([1, 2]),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
    )
    assert exact["max_abs_delta"] == {"o_impact": 0.0, "d_impact": 0.0, "total_impact": 0.0}
    drift = live.compare_rating_fields(
        np.array([1, 3]),
        np.array([1.5, 9.0]),
        np.array([3.0, 9.0]),
        np.array([1, 2]),
        np.array([1.0, 2.0]),
        np.array([3.0, 4.0]),
    )
    assert drift["common_players"] == 1
    assert drift["fresh_only_players"] == 1 and drift["frozen_only_players"] == 1
    assert drift["max_abs_delta"]["o_impact"] == 0.5


def _rating() -> Ratings:
    ids = np.array([101, 202, 303], dtype=np.int64)
    return Ratings(
        cutoff=date(2026, 11, 15),
        player_ids=ids,
        prior=np.array([[0.1, -0.2], [0.3, 0.0], [-0.1, 0.4]]),
        deviation=np.array([[1.0, -1.0], [2.0, 0.5], [0.0, -0.5]]),
        exposure=np.array([10.0, 20.0, 30.0]),
        box_history=np.array([True, True, False]),
        intercept=-0.25,
        snapshot_id="synthetic",
        spm_origin="contiguous@2024-07-01",
        cold=np.array([-0.9, -0.1]),
    )


def test_canonical_write_loads_through_m12_contract_and_heads_attach(tmp_path: Path) -> None:
    digest = live.method_digest(**_method_kwargs())
    day = date(2026, 11, 15)
    write_ratings(tmp_path / "epm_v2.parquet", _table("epm_v2", digest, 2026, day, _rating()))
    head = {
        "model_id": "epm_v2",
        "season": 2026,
        "as_of_date": np.datetime64(day, "us"),
        "level": -0.25,
        **{g: float(i) for i, g in enumerate(GAMMA)},
        "cold_o": -0.9,
        "cold_d": -0.1,
    }
    write_heads(tmp_path / "heads.parquet", {k: np.asarray([head[k]]) for k in head})
    ratings = canonical_parquet("epm_v2", digest, tmp_path / "epm_v2.parquet")
    snap = checked_snapshot(ratings, 2026, day)
    assert snap.player_id.tolist() == [101, 202, 303]
    assert snap.o_impact.tolist() == pytest.approx([1.1, 2.3, -0.1])
    assert snap.as_of_date == day and snap.season == 2026
    attached = with_heads(ratings, load_heads(tmp_path / "heads.parquet"))
    native = attached.days[2026, day]
    assert native.cold == (-0.9, -0.1) and native.native_level == -0.25
    assert np.array_equal(native.native_gamma, np.arange(len(GAMMA), dtype=np.float64))


def test_fit_live_day_reads_gamma_from_prepare_not_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """proxy_origin returns empty `prepared`; gamma must come from universe.prepared."""
    rating = _rating()
    fake_forecast = SimpleNamespace(
        ratings={live.CANDIDATE.name: rating},
        prepared={},
        predictions=np.zeros((0, 1)),
    )
    monkeypatch.setattr(live, "proxy_origin", lambda *a, **k: fake_forecast)
    gamma = np.arange(len(GAMMA), dtype=np.float64) * 0.5
    universe = SimpleNamespace(
        season=2026,
        scored=lambda first, stop: np.zeros(0, dtype=np.int64),
        analysis=lambda log: object(),
        prepared=lambda analysis, cutoff, priors: {"raw": SimpleNamespace(gamma=gamma)},
    )
    _, head = live.fit_live_day(universe, date(2026, 11, 15))  # type: ignore[arg-type]
    assert [head[g] for g in GAMMA] == gamma.tolist()
    assert head["level"] == rating.intercept
    assert head["cold_o"] == float(rating.cold[0])


def test_output_guard_allows_only_authorized_repo_tree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    outside = tmp_path / "out" / "epm-v2-live-v2" / "2026-11-15"
    assert live.ensure_output_allowed(outside, repo=repo) == outside.resolve()
    for series in ("v1", "v2", "v3", "v4"):
        allowed = repo / f"data/processed/2026-27/epm-v2-live-{series}/2026-11-15"
        assert live.ensure_output_allowed(allowed, repo=repo) == allowed.resolve()
    with pytest.raises(ValueError, match="refusing output inside the repo"):
        live.ensure_output_allowed(repo / "src" / "x", repo=repo)


def test_write_live_origin_shares_method_digest_across_inputs(tmp_path: Path) -> None:
    """Same canonical config_hash with different per-origin input digests."""
    import json

    digest = live.method_digest(**_method_kwargs())
    forecast = SimpleNamespace(ratings={live.CANDIDATE.name: _rating()})
    head = {
        "model_id": "epm_v2",
        "season": 2026,
        "as_of_date": np.datetime64(date(2026, 11, 15), "us"),
        "level": -0.25,
        **{g: float(i) for i, g in enumerate(GAMMA)},
        "cold_o": -0.9,
        "cold_d": -0.1,
    }
    manifests = []
    for suffix, rows in (("2026-11-15", "r" * 64), ("2026-11-30", "e" * 64)):
        extra = {
            "method_digest": digest,
            "input_digest": {"reconciled_model_row_sha256": rows},
            "input_digest_sha256": rows,
        }
        path = live.write_live_origin(
            tmp_path,
            season=2026,
            day=date(2026, 11, 15) if suffix.endswith("15") else date(2026, 11, 30),
            forecast=forecast,  # type: ignore[arg-type]
            head=head,
            config_hash=digest,
            manifest_extra=extra,
        )
        manifests.append(json.loads((path / "manifest.json").read_text()))
    assert {m["config_hash"] for m in manifests} == {digest}
    assert manifests[0]["input_digest_sha256"] != manifests[1]["input_digest_sha256"]


def _write_schedule(tmp_path: Path) -> Path:
    import duckdb

    path = tmp_path / "schedule.parquet"
    with duckdb.connect() as conn:
        conn.execute("CREATE TABLE t (game_id VARCHAR, game_date DATE, game_type VARCHAR)")
        conn.executemany(
            "INSERT INTO t VALUES (?, ?, ?)",
            [
                ("0022600001", date(2026, 12, 14), "regular_season"),
                ("0022600002", date(2026, 12, 14), "regular_season"),
                ("0012600001", date(2026, 12, 13), "preseason"),
                ("0062600001", date(2026, 12, 15), "cup_final"),
            ],
        )
        conn.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")
    return path


def _write_pinned_schedule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, receipt_ok: bool = True
) -> Path:
    """Bare schedule plus mandatory manifest/pin siblings (#697).

    The RFC 3161 chain is stubbed at ``live.verify_receipt`` (the real
    verifier is exercised against the published pin in the #697 republish);
    ``receipt_ok=False`` makes the stub reject, like a bad real receipt.
    """
    import json

    from bil.data.pilot_sources import sha256_file

    path = _write_schedule(tmp_path)
    manifest = {"sources": {"schedule": {"sha256": sha256_file(path)}}}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    pin = {
        "files": {
            "schedule.parquet": sha256_file(path),
            "manifest.json": sha256_file(tmp_path / "manifest.json"),
        }
    }
    (tmp_path / "pin.json").write_text(json.dumps(pin), encoding="utf-8")
    (tmp_path / "pin.tsr").write_bytes(b"synthetic-tsr")

    def fake_verify(receipt: Path, target: Path) -> tuple[datetime, str]:
        if not receipt_ok:
            raise live.ReceiptError("synthetic bad receipt")
        return datetime(2026, 12, 15, tzinfo=UTC), "freetsa"

    monkeypatch.setattr(live, "verify_receipt", fake_verify)
    return path


def test_validate_scheduled_origins_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_pinned_schedule(tmp_path, monkeypatch)
    counts = live.validate_scheduled_origins([date(2026, 12, 14)], path)
    assert counts == {"2026-12-14": 2}
    for bad in (date(2026, 12, 13), date(2026, 12, 15), date(2026, 12, 16)):
        with pytest.raises(ValueError, match="not scheduled regular-season"):
            live.validate_scheduled_origins([bad], path)
    with pytest.raises(FileNotFoundError):
        live.validate_scheduled_origins([date(2026, 12, 14)], tmp_path / "nope.parquet")


def test_validate_scheduled_origins_checks_manifest_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Mandatory denominator (#697): missing manifest, missing sha field,
    # missing/mismatched pin.json and a bad pin receipt each fail closed.
    import json

    path = _write_pinned_schedule(tmp_path, monkeypatch)
    day = [date(2026, 12, 14)]
    assert live.validate_scheduled_origins(day, path) == {"2026-12-14": 2}
    # Manifest deleted.
    (tmp_path / "manifest.json").unlink()
    with pytest.raises(ValueError, match="manifest.json is required"):
        live.validate_scheduled_origins(day, path)
    # Manifest present but sha field missing.
    (tmp_path / "manifest.json").write_text(
        json.dumps({"sources": {"schedule": {}}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="lacks sources.schedule.sha256"):
        live.validate_scheduled_origins(day, path)
    # Manifest sha mismatched.
    (tmp_path / "manifest.json").write_text(
        json.dumps({"sources": {"schedule": {"sha256": "0" * 64}}}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        live.validate_scheduled_origins(day, path)
    # Restore a valid manifest, then delete pin.json.
    _write_pinned_schedule(tmp_path, monkeypatch)
    (tmp_path / "pin.json").unlink()
    with pytest.raises(ValueError, match="pin.json is required"):
        live.validate_scheduled_origins(day, path)
    # Pin recorded schedule sha mismatched.
    _write_pinned_schedule(tmp_path, monkeypatch)
    pin = json.loads((tmp_path / "pin.json").read_text(encoding="utf-8"))
    pin["files"]["schedule.parquet"] = "0" * 64
    (tmp_path / "pin.json").write_text(json.dumps(pin), encoding="utf-8")
    with pytest.raises(ValueError, match="pin.json schedule.parquet sha256"):
        live.validate_scheduled_origins(day, path)
    # Bad RFC3161 pin receipt (stubbed verifier rejects).
    _write_pinned_schedule(tmp_path, monkeypatch, receipt_ok=False)
    with pytest.raises(ValueError, match="RFC3161 receipt verification failed"):
        live.validate_scheduled_origins(day, path)


def test_producer_tree_state_runtime_archive_and_absent(tmp_path: Path) -> None:
    # Runtime-archive: REVISION present, no .git -> clean by construction.
    (tmp_path / "REVISION").write_text("a" * 40 + "\n", encoding="utf-8")
    state = live.producer_tree_state(tmp_path)
    assert state == {"commit": "a" * 40, "clean": True, "source": "runtime-archive"}
    # Neither .git nor REVISION -> absent.
    absent = tmp_path / "absent"
    absent.mkdir()
    assert live.producer_tree_state(absent) == {
        "commit": None,
        "clean": False,
        "source": "absent",
    }


def test_producer_tree_state_git_clean_and_dirty(tmp_path: Path) -> None:
    import shutil
    import subprocess

    if shutil.which("git") is None:
        pytest.skip("git executable unavailable")
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
        (repo / "f.txt").write_text("one\n", encoding="utf-8")
        subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "add", "f.txt"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "one"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except subprocess.CalledProcessError:
        pytest.skip("git init/commit unavailable in this environment")
    clean_state = live.producer_tree_state(repo)
    assert clean_state["source"] == "git"
    assert clean_state["clean"] is True
    assert isinstance(clean_state["commit"], str) and len(clean_state["commit"]) >= 7
    (repo / "f.txt").write_text("two\n", encoding="utf-8")
    dirty_state = live.producer_tree_state(repo)
    assert dirty_state["source"] == "git"
    assert dirty_state["clean"] is False


def test_pop_due_origins_and_feed_staleness() -> None:
    pending = [date(2026, 12, 10), date(2026, 12, 14)]
    assert live.pop_due_origins(pending, date(2026, 12, 9)) == []
    assert live.pop_due_origins(pending, date(2026, 12, 10)) == [date(2026, 12, 10)]
    # Feed-ahead origin becomes due at the terminal calendar day, after reveals.
    assert live.pop_due_origins(pending, date(2027, 7, 1)) == [date(2026, 12, 14)]
    assert pending == []
    assert live.feed_staleness(date(2026, 12, 14), date(2026, 12, 10)) == 4
    assert live.feed_staleness(date(2026, 11, 15), date(2026, 11, 30)) == -15
    assert live.feed_staleness(date(2026, 11, 15), None) is None


def test_write_live_origin_refuses_empty_placeholder_dir(tmp_path: Path) -> None:
    """Claim-by-mkdir: a pre-created empty origin dir is refused, never replaced."""
    placeholder = tmp_path / "2026-11-15"
    placeholder.mkdir()
    forecast = SimpleNamespace(ratings={live.CANDIDATE.name: _rating()})
    head = {
        "model_id": "epm_v2",
        "season": 2026,
        "as_of_date": np.datetime64(date(2026, 11, 15), "us"),
        "level": -0.25,
        **{g: float(i) for i, g in enumerate(GAMMA)},
        "cold_o": -0.9,
        "cold_d": -0.1,
    }
    with pytest.raises(FileExistsError):
        live.write_live_origin(
            tmp_path,
            season=2026,
            day=date(2026, 11, 15),
            forecast=forecast,  # type: ignore[arg-type]
            head=head,
            config_hash=live.method_digest(**_method_kwargs()),
            manifest_extra={},
        )
    assert placeholder.is_dir() and list(placeholder.iterdir()) == []
