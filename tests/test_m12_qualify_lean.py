"""Synthetic tests for the lean M12 v2 qualification module (#679).

All fixtures are synthetic files built in tmp dirs: no private data, no
frozen-report values beyond the committed report the module itself verifies.
"""

import csv
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.evaluation import m12_qualify as q
from bil.evaluation import m12_qualify_lean as lean
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot
from bil.models.availability_minutes import VERSION as SEALED_VERSION
from bil.models.team_outcomes import BoxIndex, Game

DAY = date(2026, 12, 8)
PRIOR = date(2026, 12, 7)
HOME_PLAYERS = (1, 2, 3, 4, 5)
AWAY_PLAYERS = (6, 7, 8, 9, 10)
GAME = Game("0022600001", 2026, DAY, False, "AAA", "BBB", ("AAA", "BBB"), None)
HEADS = {
    "ei_daily": {"a": 0.5, "b": 1.1, "sigma": 12.0},
    "darko_dpm": {"a": -0.25, "b": 0.9, "sigma": 12.0},
    "epm_v2": {"a": 0.0, "b": 1.0, "sigma": 13.0},
}
PACE = 100.0


def _ratings_rows() -> list[tuple[int, float, float]]:
    # Distinct totals per player so minutes shifts move the raw margin.
    return [(pid, pid * 0.3, pid * -0.1) for pid in (*HOME_PLAYERS, *AWAY_PLAYERS)]


def _snapshot(model: str, digest: str) -> RatingSnapshot:
    rows = _ratings_rows()
    return RatingSnapshot(
        model,
        digest,
        DAY,
        2026,
        np.array([r[0] for r in rows], dtype=np.int64),
        np.array([r[1] for r in rows], dtype=np.float64),
        np.array([r[2] for r in rows], dtype=np.float64),
        cold=(0.25, -0.25),
    )


def _index() -> BoxIndex:
    return BoxIndex(
        team_games={(2026, "AAA"): [(PRIOR, "g0")], (2026, "BBB"): [(PRIOR, "g0")]},
        minutes={
            ("g0", "AAA"): {p: 48.0 for p in HOME_PLAYERS},
            ("g0", "BBB"): {p: 48.0 for p in AWAY_PLAYERS},
        },
        player_days={p: [PRIOR] for p in (*HOME_PLAYERS, *AWAY_PLAYERS)},
        player_teams={p: ["AAA"] for p in HOME_PLAYERS} | {p: ["BBB"] for p in AWAY_PLAYERS},
    )


def _write_ratings_parquet(path: Path, model: str, digest: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = _ratings_rows()
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE t (model_id VARCHAR, config_hash VARCHAR, clock_type VARCHAR, "
            "season INTEGER, as_of_date DATE, fit_through DATE, player_id BIGINT, "
            "o_impact DOUBLE, d_impact DOUBLE, total_impact DOUBLE, uncertainty_std DOUBLE)"
        )
        for pid, off, deff in rows:
            connection.execute(
                "INSERT INTO t VALUES (?, ?, 'pregame', 2026, ?, ?, ?, ?, ?, ?, 0.5)",
                [model, digest, DAY, PRIOR, pid, off, deff, off + deff],
            )
        connection.execute(f"COPY t TO '{path}' (FORMAT PARQUET)")


def _write_heads_parquet(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    gammas = ", ".join("0.0" for _ in range(8))
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE h (model_id VARCHAR, season INTEGER, as_of_date DATE, level DOUBLE, "
            + ", ".join(f"gamma_{i} DOUBLE" for i in range(8))
            + ", cold_o DOUBLE, cold_d DOUBLE)"
        )
        for pid in (*HOME_PLAYERS, *AWAY_PLAYERS):
            connection.execute(
                f"INSERT INTO h VALUES ('epm_v2', 2026, ?, 99.0, {gammas}, 0.25, -0.25)",
                [DAY],
            )
        connection.execute(f"COPY h TO '{path}' (FORMAT PARQUET)")


def _sha(path: Path) -> str:
    from bil.data.pilot_sources import sha256_file

    return sha256_file(path)


def _darko_root(
    tmp_path: Path, *, digest: str | None = None, git: dict[str, Any] | None = None
) -> Path:
    root = tmp_path / "darko-live-v1"
    origin = root / DAY.isoformat()
    origin.mkdir(parents=True)
    digest = digest or lean.LEAN_IDENTITIES["darko_dpm"].digest
    _write_ratings_parquet(origin / "ratings.parquet", "darko_dpm", digest)
    manifest = {
        "model_id": "darko_dpm",
        "config_hash": digest,
        "as_of_date": DAY.isoformat(),
        "season": 2026,
        "clock_type": "pregame",
        "version": "darko-live-2027-v1",
        "players": 10,
        "fit_through": PRIOR.isoformat(),
        "git": git if git is not None else {"clean": True, "head": "synthetic"},
    }
    (origin / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _epm_root(
    tmp_path: Path,
    *,
    method_digest: str | None = None,
    tamper_files: bool = False,
    git: dict[str, Any] | None = None,
    scored_rows: int = 10,
    staleness_days: int = 0,
    omit_git: bool = False,
) -> Path:
    root = tmp_path / "epm-v2-live-v3"
    origin = root / DAY.isoformat()
    origin.mkdir(parents=True)
    digest = lean.LEAN_IDENTITIES["epm_v2"].digest
    _write_ratings_parquet(origin / "epm_v2.parquet", "epm_v2", digest)
    _write_heads_parquet(origin / "heads.parquet")
    files = {
        "epm_v2.parquet": _sha(origin / "epm_v2.parquet"),
        "heads.parquet": "0" * 64 if tamper_files else _sha(origin / "heads.parquet"),
    }
    manifest: dict[str, Any] = {
        "model_id": "epm_v2",
        "config_hash": digest,
        "as_of_date": DAY.isoformat(),
        "season": 2026,
        "clock_type": "pregame",
        "version": "epm-v2-live-2027-v2",
        "players": 10,
        "fit_through": PRIOR.isoformat(),
        "files": files,
        "input_digest_sha256": "a" * 64,
        "scored_rows": scored_rows,
        "staleness_days": staleness_days,
        "feed_max_date": DAY.isoformat(),
    }
    if not omit_git:
        manifest["git"] = git if git is not None else {"clean": True, "head": "synthetic"}
    if method_digest is None:
        manifest["method_digest"] = digest
    elif method_digest:
        manifest["method_digest"] = method_digest
    (origin / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return root


def _ei_root(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "ei-live-v1"
    artifact = root / DAY.isoformat() / DAY.isoformat() / ("b" * 64)
    artifact.mkdir(parents=True)
    ratings = artifact / "ratings.csv"
    with ratings.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "as_of",
                "player_id",
                "rating_offense",
                "rating_defense",
                "cold_offense",
                "cold_defense",
            ]
        )
        for pid, off, deff in _ratings_rows():
            writer.writerow([DAY.isoformat(), pid, off, deff, 0.25, -0.25])
    manifest = {
        "config": {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0},
        "parents": {"spm": "synthetic"},
        "version": "synthetic-ei-v1",
        "origin": DAY.isoformat(),
        "artifact_id": "b" * 64,
        "working_tree_clean": True,
        "eligibility": {
            "cutoff": DAY.isoformat(),
            "window_last": PRIOR.isoformat(),
            "spm_origin": "synthetic",
        },
        "source_resolution": {"mode": "strict_rolling"},
        "outputs": {"ratings.csv": _sha(ratings)},
    }
    (artifact / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    derived = q.ei_refresh_config_id([manifest])
    return root, derived


def _sealed_root(
    tmp_path: Path, *, frozen_offset: timedelta = timedelta(minutes=2), total: float = 240.0
) -> Path:
    root = tmp_path / "sealed"
    game_dir = root / DAY.isoformat() / GAME.game_id
    game_dir.mkdir(parents=True)
    origin = "2026-12-08T18:30:00-05:00"
    from datetime import datetime

    origin_dt = datetime.fromisoformat(origin)
    generated = origin_dt + timedelta(minutes=1)
    frozen = origin_dt + frozen_offset
    per_player = total / 5
    payload = {
        "version": SEALED_VERSION,
        "game_id": GAME.game_id,
        "origin": origin,
        "generated_at": generated.isoformat(),
        "frozen_at": frozen.isoformat(),
        "teams": {
            "AAA": {
                "candidate": {str(p): per_player for p in HOME_PLAYERS},
                "baseline": {str(p): 48.0 for p in HOME_PLAYERS},
                "coverage": "availability",
            },
            "BBB": {
                "candidate": {str(p): per_player for p in AWAY_PLAYERS},
                "baseline": {str(p): 48.0 for p in AWAY_PLAYERS},
                "coverage": "availability",
            },
        },
    }
    (game_dir / "forecast.json").write_text(
        json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8"
    )
    return root


def test_lean_identity_table_registered_and_alias_free() -> None:
    assert lean.LEAN_IDENTITIES["ei_daily"].digest == q.EI_REFRESH_CONFIG_ID_PIN
    digests = {identity.digest for identity in lean.LEAN_IDENTITIES.values()}
    assert len(digests) == 3
    assert lean.FROZEN_ARCHIVE_HASH not in digests
    for identity in lean.LEAN_IDENTITIES.values():
        assert len(identity.digest) == 64
        assert all(c in "0123456789abcdef" for c in identity.digest)
        assert identity.record()["aliases_frozen_pin"] is False
    with pytest.raises(ValueError, match="not a lean-set arm"):
        lean.lean_identity("lebron")
    # #697 (ADR-0081): EPM identity supersedes the #677 17443834... digest;
    # the darko digest is unchanged and its module pin matches the file.
    assert (
        lean.EPM_LEAN_DIGEST == "20ff359459530aef0291ab6ec83b01edfd221f4dce4c671ee4d3e15885229d48"
    )
    assert (
        lean.DARKO_LEAN_DIGEST == "7771916d610484f6072a10682428d8303f18714343729fc3e34e5958aa5469b1"
    )
    assert lean._darko_module_path().is_file()
    assert _sha(lean._darko_module_path()) == lean.DARKO_MODULE_SHA256


def test_darko_adapter_loads_and_unknown_digest_fails_closed(tmp_path: Path) -> None:
    root = _darko_root(tmp_path)
    adapter, provenance = lean.darko_lean_adapter(root, DAY)
    snap = adapter.days[(2026, DAY)]
    assert snap.config_hash == lean.LEAN_IDENTITIES["darko_dpm"].digest
    assert provenance[0]["ratings_sha256"] == _sha(root / DAY.isoformat() / "ratings.parquet")
    bad_root = _darko_root(tmp_path / "bad", digest="f" * 64)
    with pytest.raises(ValueError, match="unknown lean identity digest"):
        lean.darko_lean_adapter(bad_root, DAY)


def test_epm_adapter_requires_stable_method_digest_and_file_pins(tmp_path: Path) -> None:
    root = _epm_root(tmp_path)
    adapter, provenance = lean.epm_lean_adapter(root, DAY)
    snap = adapter.days[(2026, DAY)]
    assert snap.cold == (0.25, -0.25)
    assert snap.native_level == 99.0
    assert provenance[0]["input_digest_sha256"] == "a" * 64
    # Pre-fix manifest (no method_digest) is rejected.
    legacy = _epm_root(tmp_path / "legacy", method_digest="")
    with pytest.raises(ValueError, match="stable method_digest"):
        lean.epm_lean_adapter(legacy, DAY)
    # Tampered file pin is rejected.
    tampered = _epm_root(tmp_path / "tampered", tamper_files=True)
    with pytest.raises(ValueError, match="manifest pin"):
        lean.epm_lean_adapter(tampered, DAY)


def test_ei_adapter_registered_pin_and_synthetic_derived_pin(tmp_path: Path) -> None:
    root, derived = _ei_root(tmp_path)
    # Real registered pin: synthetic fixture digest is unknown -> fail closed.
    with pytest.raises(ValueError, match="config identity drift"):
        lean.ei_lean_adapter(root, DAY)
    # NB2: injecting an unregistered pin without the synthetic flag fails closed.
    with pytest.raises(ValueError, match="unknown lean identity digest injected"):
        lean.ei_lean_adapter(root, DAY, expected_config_id=derived)
    adapter, provenance = lean.ei_lean_adapter(
        root, DAY, expected_config_id=derived, synthetic_pin_ok=True
    )
    assert adapter.config_hash == derived
    assert provenance[0]["rows"] == 10
    # Independent replay from the raw CSV agrees exactly with the adapter path.
    index = _index()
    projected = q.common_projected_minutes(index, (GAME,))
    record = lean.forecast_arm(adapter, (GAME,), index, PACE, HEADS["ei_daily"])
    derived_raw = lean.replay_raw_margins(
        "ei_daily", {"ei_daily": root}, DAY, (GAME,), PACE, projected
    )
    assert derived_raw == record["raw_margin"]


def test_missing_producer_is_recorded(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="missing producer"):
        lean.darko_lean_adapter(tmp_path / "empty", DAY)


def test_forecast_arm_matches_541_rehearse_raw() -> None:
    digest = lean.LEAN_IDENTITIES["darko_dpm"].digest
    snap = _snapshot("darko_dpm", digest)
    adapter = DailyRatings("darko_dpm", digest, {(2026, DAY): snap})
    index = _index()
    lean_record = lean.forecast_arm(adapter, (GAME,), index, PACE, HEADS["darko_dpm"])
    rehearsal = q.rehearse(
        {"darko_dpm": adapter},
        (q.GameDay(2026, DAY, (GAME,)),),
        index,
        pace=PACE,
        heads=HEADS,
        game_weights_all=[1.0] * len(q.ARMS),
        members_all=list(q.ARMS),
        expected_config_hashes={"darko_dpm": digest},
        arms=("darko_dpm",),
        label="synthetic-lean-equivalence",
    )
    attempt = rehearsal["per_day"][0]["arms"]["darko_dpm"]
    assert attempt["status"] == "success"
    assert lean_record["raw_margin"] == attempt["raw_margin"]
    assert lean_record["calibrated_margin"] == attempt["calibrated_margin"]


def test_independent_replay_exact_and_tamper_detected(tmp_path: Path) -> None:
    root = _darko_root(tmp_path)
    adapter, _ = lean.darko_lean_adapter(root, DAY)
    index = _index()
    projected = q.common_projected_minutes(index, (GAME,))
    record = lean.forecast_arm(adapter, (GAME,), index, PACE, HEADS["darko_dpm"])
    derived = lean.replay_raw_margins(
        "darko_dpm", {"darko_dpm": root}, DAY, (GAME,), PACE, projected
    )
    assert derived == record["raw_margin"]
    # Tamper one rating in a copy of the raw file: replay must diverge.
    tampered_root = _darko_root(tmp_path / "tampered")
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE t AS SELECT * FROM read_parquet(?)",
            [str(tampered_root / DAY.isoformat() / "ratings.parquet")],
        )
        connection.execute("UPDATE t SET o_impact = o_impact + 5.0 WHERE player_id = 1")
        connection.execute(
            f"COPY t TO '{tampered_root / DAY.isoformat() / 'ratings.parquet'}' (FORMAT PARQUET)"
        )
    tampered = lean.replay_raw_margins(
        "darko_dpm", {"darko_dpm": tampered_root}, DAY, (GAME,), PACE, projected
    )
    assert tampered != record["raw_margin"]


def test_sealed_minutes_loader_window_and_budget(tmp_path: Path) -> None:
    root = _sealed_root(tmp_path)
    sealed = lean.load_sealed_minutes([root], DAY, (GAME,))
    assert sealed.minutes[(GAME.game_id, "AAA")] == {p: 48.0 for p in HOME_PLAYERS}
    assert sealed.missing == ()
    # B1: an unsigned replay vector is labelled, never silently verified.
    assert sealed.provenance[0]["verification_status"] == "unverified_replay_no_receipt"
    assert sealed.provenance[0]["funnel_pin_status"] == "funnel_absent"
    # B3: malformations are per-game sealed_malformed records, not raises.
    late = _sealed_root(tmp_path / "late", frozen_offset=timedelta(minutes=6))
    late_loaded = lean.load_sealed_minutes([late], DAY, (GAME,))
    assert late_loaded.minutes == {}
    assert late_loaded.missing[0]["reason"] == "sealed_malformed"
    assert "origin..origin+5min" in late_loaded.missing[0]["error"]
    short = _sealed_root(tmp_path / "short", total=239.0)
    short_loaded = lean.load_sealed_minutes([short], DAY, (GAME,))
    assert short_loaded.missing[0]["reason"] == "sealed_malformed"
    assert "!= 240" in short_loaded.missing[0]["error"]
    missing = lean.load_sealed_minutes([tmp_path / "nope"], DAY, (GAME,))
    assert missing.minutes == {}
    assert missing.missing[0]["reason"] == "no_sealed_forecast"


def _write_funnel(root: Path, *, tamper_after: bool = False) -> None:
    forecast = root / DAY.isoformat() / GAME.game_id / "forecast.json"
    funnel = {
        "date": DAY.isoformat(),
        "games": {GAME.game_id: {"forecast_sha256": _sha(forecast), "status": "sealed"}},
    }
    (root / DAY.isoformat() / "funnel.json").write_text(json.dumps(funnel), encoding="utf-8")
    if tamper_after:
        payload = json.loads(forecast.read_text(encoding="utf-8"))
        payload["teams"]["AAA"]["candidate"]["1"] = 38.0
        payload["teams"]["AAA"]["candidate"]["2"] = 58.0
        forecast.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")


def test_sealed_tamper_after_seal_rejected_by_funnel_pin(tmp_path: Path) -> None:
    # B1/A8 regression: edit-after-seal diverges from the funnel pin.
    root = _sealed_root(tmp_path)
    _write_funnel(root, tamper_after=True)
    loaded = lean.load_sealed_minutes([root], DAY, (GAME,))
    assert loaded.minutes == {}
    assert loaded.missing[0]["reason"] == "sealed_malformed"
    assert "funnel forecast_sha256" in loaded.missing[0]["error"]
    # Untouched vector with a correct funnel pin loads (still unverified receipt).
    root2 = _sealed_root(tmp_path / "clean")
    _write_funnel(root2)
    loaded2 = lean.load_sealed_minutes([root2], DAY, (GAME,))
    assert loaded2.provenance[0]["funnel_pin_status"] == "funnel_pin_verified"
    assert loaded2.provenance[0]["verification_status"] == "unverified_replay_no_receipt"


def test_sealed_origin_binding_and_candidate_subset(tmp_path: Path) -> None:
    # B1/A7b: wholesale clock move to another date binds out.
    root = _sealed_root(tmp_path)
    forecast = root / DAY.isoformat() / GAME.game_id / "forecast.json"
    payload = json.loads(forecast.read_text(encoding="utf-8"))
    for key in ("origin", "generated_at", "frozen_at"):
        payload[key] = payload[key].replace("2026-12-08", "2026-12-01")
    forecast.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    loaded = lean.load_sealed_minutes([root], DAY, (GAME,))
    assert loaded.missing[0]["reason"] == "sealed_malformed"
    assert "ET date" in loaded.missing[0]["error"]
    # B1/A7c: candidate player outside the sealed baseline binds out.
    root2 = _sealed_root(tmp_path / "alien")
    forecast2 = root2 / DAY.isoformat() / GAME.game_id / "forecast.json"
    payload2 = json.loads(forecast2.read_text(encoding="utf-8"))
    payload2["teams"]["AAA"]["candidate"] = {"999999": 240.0}
    forecast2.write_text(json.dumps(payload2, sort_keys=True) + "\n", encoding="utf-8")
    loaded2 = lean.load_sealed_minutes([root2], DAY, (GAME,))
    assert loaded2.missing[0]["reason"] == "sealed_malformed"
    assert "outside baseline" in loaded2.missing[0]["error"]
    # Tip binding: origin must equal tip-30min when tips are supplied.
    root3 = _sealed_root(tmp_path / "tips")
    from datetime import datetime, timezone

    tips = {GAME.game_id: datetime(2026, 12, 8, 19, 0, tzinfo=timezone.utc)}
    loaded3 = lean.load_sealed_minutes([root3], DAY, (GAME,), tips=tips)
    assert loaded3.missing[0]["reason"] == "sealed_malformed"
    assert "tip-30min" in loaded3.missing[0]["error"]


def test_sealed_receipt_verification_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _sealed_root(tmp_path)
    sealed_dir = root / DAY.isoformat() / GAME.game_id
    payload_sha = _sha(sealed_dir / "forecast.json")
    (sealed_dir / "receipt.json").write_text(
        json.dumps({"payload_sha256": payload_sha}), encoding="utf-8"
    )
    (sealed_dir / "forecast.tsr").write_bytes(b"dummy-token")
    from datetime import datetime, timezone

    signed = datetime(2026, 12, 8, 23, 33, tzinfo=timezone.utc)
    monkeypatch.setattr(lean, "verify_sealed_receipt", lambda _dir: (signed, "freetsa"))
    loaded = lean.load_sealed_minutes([root], DAY, (GAME,))
    assert loaded.provenance[0]["verification_status"] == "verified_receipt"
    assert loaded.provenance[0]["receipt_tsa_id"] == "freetsa"
    # Signed outside [frozen, frozen+24h] -> malformed per game.
    late_signed = datetime(2026, 12, 15, 23, 33, tzinfo=timezone.utc)
    monkeypatch.setattr(lean, "verify_sealed_receipt", lambda _dir: (late_signed, "freetsa"))
    loaded2 = lean.load_sealed_minutes([root], DAY, (GAME,))
    assert loaded2.missing[0]["reason"] == "sealed_malformed"
    assert "signed_at" in loaded2.missing[0]["error"]
    # Sidecar pin mismatch -> malformed.
    (sealed_dir / "receipt.json").write_text(
        json.dumps({"payload_sha256": "0" * 64}), encoding="utf-8"
    )
    monkeypatch.setattr(lean, "verify_sealed_receipt", lambda _dir: (signed, "freetsa"))
    loaded3 = lean.load_sealed_minutes([root], DAY, (GAME,))
    assert loaded3.missing[0]["reason"] == "sealed_malformed"
    assert "receipt payload_sha256" in loaded3.missing[0]["error"]


def test_matched_minutes_consumed_digests_and_tamper(tmp_path: Path) -> None:
    root = _darko_root(tmp_path)
    adapter, _ = lean.darko_lean_adapter(root, DAY)
    index = _index()
    projected = q.common_projected_minutes(index, (GAME,))
    sealed_root = _sealed_root(tmp_path)
    sealed = lean.load_sealed_minutes([sealed_root], DAY, (GAME,))
    result = lean.matched_minutes_assessment(
        "darko_dpm", adapter, (GAME,), PACE, HEADS["darko_dpm"], projected, sealed
    )
    assert result["status"] == "computed"
    consumed = result["consumed_parameters"]
    assert consumed["heads_check"]["status"] == "verified_equal"
    assert consumed["preprocessing_check"]["status"] == "verified_equal"
    assert consumed["weights_check"]["status"] == "not_checked"
    assert consumed["consumed_parameters_verified_identical"] is True
    # Tampered head actually consumed -> digest changes -> mismatch.
    tampered_head = {**HEADS["darko_dpm"], "b": 2.0}
    base = lean.apply_frozen_heads(
        {"darko_dpm": result["baseline_raw_margin"]}, heads={"darko_dpm": HEADS["darko_dpm"]}
    )
    var = lean.apply_frozen_heads(
        {"darko_dpm": result["variant_raw_margin"]}, heads={"darko_dpm": tampered_head}
    )
    comparison = lean.compare_consumed_digests(
        base["consumed_digests"],
        var["consumed_digests"],
        heads_applicable=True,
        weights_applicable=False,
        members_applicable=False,
        not_applicable_reason="synthetic tamper check",
    )
    assert comparison["heads_check"]["status"] == "mismatch"
    assert comparison["consumed_parameters_verified_identical"] is False


def test_schedule_games_and_pin(tmp_path: Path) -> None:
    schedule = tmp_path / "schedule.parquet"
    with duckdb.connect() as connection:
        connection.execute(
            "CREATE TABLE s (game_id VARCHAR, game_date DATE, home_team_id VARCHAR, "
            "away_team_id VARCHAR)"
        )
        connection.execute(
            "INSERT INTO s VALUES ('0022600001', ?, 'AAA', 'BBB'), "
            "('0042600001', ?, 'AAA', 'BBB'), ('0022600002', ?, 'CCC', 'DDD')",
            [DAY, DAY, PRIOR],
        )
        connection.execute(f"COPY s TO '{schedule}' (FORMAT PARQUET)")
    games = lean.load_schedule_games(schedule, DAY)
    assert [g.game_id for g in games] == ["0022600001"]
    assert games[0].home == "AAA" and games[0].season == 2026
    pin = tmp_path / "pin.json"
    pin.write_text(json.dumps({"files": {"schedule.parquet": _sha(schedule)}}), encoding="utf-8")
    assert lean.load_schedule_games(schedule, DAY, pin_path=pin) == games
    bad_pin = tmp_path / "pin_bad.json"
    bad_pin.write_text(json.dumps({"files": {"schedule.parquet": "0" * 64}}), encoding="utf-8")
    with pytest.raises(ValueError, match="denominator pin"):
        lean.load_schedule_games(schedule, DAY, pin_path=bad_pin)


def test_status_mapping() -> None:
    assert lean._status_for(None, []) == "qualified"
    assert lean._status_for(None, ["no_sealed_minutes_vector"]) == "conditionally_ready"
    assert lean._status_for("blocked_missing_producer", []) == "blocked_missing_producer"
    assert lean._blocker_reason("x: unknown lean identity digest from y") == (
        "blocked_identity_unknown_digest"
    )
    assert lean._blocker_reason("missing producer manifest") == "blocked_missing_producer"
    # NB3: pin/count mismatches are identity failures, not forecast failures.
    assert lean._blocker_reason("epm_v2: /x sha256 abc != manifest pin def") == (
        "blocked_identity_unknown_digest"
    )
    assert lean._blocker_reason("darko_dpm: manifest players=9 != parquet rows 10") == (
        "blocked_identity_unknown_digest"
    )


def _synthetic_payload(tmp_path: Path, sealed_root: Path) -> dict[str, Any]:
    ei_root, _derived = _ei_root(tmp_path / "roots")
    roots = {
        "ei_daily": ei_root,
        "darko_dpm": _darko_root(tmp_path),
        "epm_v2": _epm_root(tmp_path),
    }
    return lean.run_qualification(
        roots=roots,
        crosswalk_dir=tmp_path / "crosswalk",
        raw_root=tmp_path / "raw",
        schedule_path=tmp_path / "schedule.parquet",
        schedule_pin_path=None,
        sealed_roots=[sealed_root],
        dates=[DAY],
        index=_index(),
        games_by_date={DAY: (GAME,)},
    )


def test_proof_failure_cannot_leave_arm_qualified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # B2 regression (A10): a raising minutes-variant assessment downgrades arms.
    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("synthetic proof failure")

    monkeypatch.setattr(lean, "minutes_variant_assessment", _boom)
    payload = _synthetic_payload(tmp_path, _sealed_root(tmp_path / "inputs"))
    day = payload["dates"][DAY.isoformat()]
    assert day["minutes_variant_proof"]["status"] == "error"
    for arm in ("darko_dpm", "epm_v2"):
        assert day["arms"][arm]["status"] == "conditionally_ready"
        assert "minutes_variant_proof_unavailable" in day["arms"][arm]["reason_codes"]
    # Proof gate unit checks: supplied divergence blocks; unchanged downgrades.
    bad_proof = {
        "per_arm": {
            "darko_dpm": {
                "baseline_max_abs_diff_vs_game_raw": 1.0,
                "perturbed_changed": True,
                "perturbed_deterministic_rerun": True,
            }
        },
        "consumed_parameters_verified_identical": True,
    }
    blocker, _conds, _entry = lean._proof_gate(bad_proof, "darko_dpm")
    assert blocker == "blocked_forecast"
    flat_proof = {
        "per_arm": {
            "darko_dpm": {
                "baseline_max_abs_diff_vs_game_raw": 0.0,
                "perturbed_changed": False,
                "perturbed_deterministic_rerun": True,
            }
        },
        "consumed_parameters_verified_identical": True,
    }
    blocker2, conds2, _entry2 = lean._proof_gate(flat_proof, "darko_dpm")
    assert blocker2 is None
    assert conds2 == ["minutes_variant_proof_not_changed"]


def test_malformed_sealed_file_recorded_not_fatal(tmp_path: Path) -> None:
    # B3 regression (A7d): late-window sealed file -> evidence still sealed.
    sealed_root = _sealed_root(tmp_path / "inputs", frozen_offset=timedelta(minutes=6))
    payload = _synthetic_payload(tmp_path, sealed_root)
    day = payload["dates"][DAY.isoformat()]
    assert day["sealed_minutes"]["missing"][0]["reason"] == "sealed_malformed"
    for arm in ("darko_dpm", "epm_v2"):
        assert day["arms"][arm]["status"] == "conditionally_ready"
        assert "sealed_vector_malformed" in day["arms"][arm]["reason_codes"]
        assert "no_sealed_minutes_vector" in day["arms"][arm]["reason_codes"]
    written = lean.write_evidence(payload, tmp_path / "out" / "evidence.json")
    assert lean.read_evidence(written)["issue"] == lean.ISSUE


def test_epm_provenance_conditions(tmp_path: Path) -> None:
    # B4 regression (A13): dirty/absent tree-state and zero-scored rows surface.
    dirty = _epm_root(tmp_path / "dirty", git={"clean": False, "head": "x"})
    _adapter, prov = lean.epm_lean_adapter(dirty, DAY)
    assert "producer_working_tree_not_clean" in lean._provenance_conditions("epm_v2", prov)
    absent = _epm_root(tmp_path / "absent", omit_git=True)
    _adapter2, prov2 = lean.epm_lean_adapter(absent, DAY)
    assert "producer_provenance_absent" in lean._provenance_conditions("epm_v2", prov2)
    zero = _epm_root(tmp_path / "zero", scored_rows=0, staleness_days=4)
    _adapter3, prov3 = lean.epm_lean_adapter(zero, DAY)
    conds = lean._provenance_conditions("epm_v2", prov3)
    assert "producer_zero_scored_rows" in conds
    assert "producer_feed_stale" in conds
    # Darko players count is now required (NB5).
    darko_root = _darko_root(tmp_path / "darko")
    manifest_path = darko_root / DAY.isoformat() / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    del manifest["players"]
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="players count"):
        lean.darko_lean_adapter(darko_root, DAY)


def test_runtime_archive_provenance_accepted_for_epm_and_darko(tmp_path: Path) -> None:
    # #697: EPM runtime-archive tree state (clean-by-construction) is clean
    # provenance; darko's no-.git clean=false shape is accepted only with a
    # REVISION runtime + matching module SHA, recorded as an explicit basis.
    archive_git = {"commit": "c" * 40, "clean": True, "source": "runtime-archive"}
    epm_root = _epm_root(tmp_path / "epm-archive", git=archive_git)
    _adapter, prov = lean.epm_lean_adapter(epm_root, DAY)
    assert lean._provenance_conditions("epm_v2", prov) == []
    # A dirty real git tree still flags for EPM.
    dirty_epm = _epm_root(
        tmp_path / "epm-dirty", git={"commit": "d" * 40, "clean": False, "source": "git"}
    )
    _a2, prov2 = lean.epm_lean_adapter(dirty_epm, DAY)
    assert "producer_working_tree_not_clean" in lean._provenance_conditions("epm_v2", prov2)

    runtime_root = tmp_path / "runtime"
    runtime_root.mkdir()
    (runtime_root / "REVISION").write_text("e" * 40 + "\n", encoding="utf-8")
    darko_archive = _darko_root(tmp_path / "darko-archive", git={"clean": False, "head": None})
    _a3, prov3 = lean.darko_lean_adapter(darko_archive, DAY, runtime_root=runtime_root)
    basis = prov3[0]["runtime_archive_provenance"]
    assert basis is not None and basis["source"] == "runtime-archive"
    assert basis["revision"] == "e" * 40
    assert basis["darko_module_sha256"] == lean.DARKO_MODULE_SHA256
    assert lean._provenance_conditions("darko_dpm", prov3) == []
    # Same archive shape without REVISION in the qualifier runtime flags.
    empty_runtime = tmp_path / "empty-runtime"
    empty_runtime.mkdir()
    _a4, prov4 = lean.darko_lean_adapter(darko_archive, DAY, runtime_root=empty_runtime)
    assert prov4[0]["runtime_archive_provenance"] is None
    assert "producer_working_tree_not_clean" in lean._provenance_conditions("darko_dpm", prov4)
    # A dirty real git tree (recorded head) flags even with REVISION present.
    darko_dirty = _darko_root(tmp_path / "darko-dirty", git={"clean": False, "head": "f" * 40})
    _a5, prov5 = lean.darko_lean_adapter(darko_dirty, DAY, runtime_root=runtime_root)
    assert prov5[0]["runtime_archive_provenance"] is None
    assert "producer_working_tree_not_clean" in lean._provenance_conditions("darko_dpm", prov5)
    # A recorded darko module SHA that mismatches the registered pin fails closed.
    bad_sha_root = _darko_root(tmp_path / "darko-badsha", git={"clean": False, "head": None})
    manifest_path = bad_sha_root / DAY.isoformat() / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["module_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="producer module sha256"):
        lean.darko_lean_adapter(bad_sha_root, DAY, runtime_root=runtime_root)


def test_run_qualification_synthetic_end_to_end(tmp_path: Path) -> None:
    ei_root, _derived = _ei_root(tmp_path)
    roots = {
        "ei_daily": ei_root,
        "darko_dpm": _darko_root(tmp_path),
        "epm_v2": _epm_root(tmp_path),
    }
    sealed_root = _sealed_root(tmp_path)
    payload = lean.run_qualification(
        roots=roots,
        crosswalk_dir=tmp_path / "crosswalk",
        raw_root=tmp_path / "raw",
        schedule_path=tmp_path / "schedule.parquet",
        schedule_pin_path=None,
        sealed_roots=[sealed_root],
        dates=[DAY],
        index=_index(),
        games_by_date={DAY: (GAME,)},
    )
    day = payload["dates"][DAY.isoformat()]
    # B1: unsigned synthetic sealed vectors downgrade to conditionally_ready.
    assert day["arms"]["darko_dpm"]["status"] == "conditionally_ready"
    assert "sealed_minutes_unverified_receipt" in day["arms"]["darko_dpm"]["reason_codes"]
    assert day["arms"]["epm_v2"]["status"] == "conditionally_ready"
    assert day["arms"]["darko_dpm"]["replay"]["exact"] is True
    assert day["arms"]["epm_v2"]["replay"]["exact"] is True
    # Synthetic EI fixture digest cannot equal the registered ADR-0079 pin.
    assert day["arms"]["ei_daily"]["status"] == "blocked_identity_unknown_digest"
    proof = day["minutes_variant_proof"]
    assert proof["supplied_reproduces_game_raw_all_arms"] is True
    assert payload["arm_summary"]["darko_dpm"]["status"] == "conditionally_ready"
    written = lean.write_evidence(payload, tmp_path / "out" / "evidence.json")
    read_back = lean.read_evidence(written)
    assert read_back["evidence_sha256"] == lean.seal_evidence(payload)["evidence_sha256"]
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        lean.write_evidence(payload, written)


def test_evidence_tamper_detected(tmp_path: Path) -> None:
    payload = {"version": lean.VERSION, "issue": lean.ISSUE, "x": [1, 2, 3]}
    written = lean.write_evidence(payload, tmp_path / "evidence.json")
    text = written.read_text(encoding="utf-8").replace('"x": [\n    1', '"x": [\n    9')
    written.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="canonical digest"):
        lean.read_evidence(written)
