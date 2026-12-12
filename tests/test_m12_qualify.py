import copy
import hashlib
import json
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.evaluation import m12_qualify as q
from bil.evaluation.m11_ratings import DailyRatings, RatingSnapshot
from bil.models.team_outcomes import BoxIndex, Game

RESEARCH = Path(__file__).resolve().parents[1] / "docs" / "research"
GAME_DAY = date(2023, 11, 1)
PRIOR_DAY = date(2023, 10, 30)
HOME_PLAYERS = (1, 2, 3, 4, 5)
AWAY_PLAYERS = (6, 7, 8, 9, 10)
HEADS = {
    "arm_a": {"a": 1.0, "b": 1.0, "sigma": 12.0},
    "arm_b": {"a": 1.0, "b": 1.0, "sigma": 12.0},
    "arc": {"a": 1.0, "b": 1.0, "sigma": 12.0},
    "ei_daily": {"a": 0.0, "b": 1.0, "sigma": 12.0},
}


def _freeze() -> dict:
    return json.loads((RESEARCH / "m11-final-freeze.json").read_text())


def _report() -> dict:
    return json.loads((RESEARCH / "m11-final-benchmark.json").read_text())


def _snapshot(
    model: str,
    config: str,
    *,
    as_of: date = GAME_DAY,
    players: tuple[int, ...] = (*HOME_PLAYERS, *AWAY_PLAYERS),
    cold: tuple[float, float] = (0.0, 0.0),
    game_cold: float | None = None,
) -> RatingSnapshot:
    ids = np.array(sorted(players), dtype=np.int64)
    return RatingSnapshot(
        model,
        config,
        as_of,
        2023,
        ids,
        np.linspace(-1.0, 1.0, ids.size),
        np.linspace(1.0, -1.0, ids.size),
        cold=cold,
        game_cold=game_cold,
    )


def _adapter(
    model: str = "arm_a",
    config: str = "a" * 64,
    *,
    snapshot: RatingSnapshot | None = None,
    carry: dict[tuple[int, date], date] | None = None,
) -> DailyRatings:
    snap = snapshot or _snapshot(model, config)
    return DailyRatings(model, config, {(2023, snap.as_of_date): snap}, carry=carry or {})


def _index(extra_home: tuple[int, ...] = ()) -> BoxIndex:
    home = {player: 40.0 for player in HOME_PLAYERS}
    for player in extra_home:
        home[player] = 40.0
    away = {player: 48.0 for player in AWAY_PLAYERS}
    minutes = {("g0", "AAA"): home, ("g0", "BBB"): away}
    team_games = {
        (2023, "AAA"): [(PRIOR_DAY, "g0")],
        (2023, "BBB"): [(PRIOR_DAY, "g0")],
    }
    player_days: dict[int, list[date]] = {}
    player_teams: dict[int, list[str]] = {}
    for team, roster in (("AAA", home), ("BBB", away)):
        for player in roster:
            player_days[player] = [PRIOR_DAY]
            player_teams[player] = [team]
    return BoxIndex(
        team_games=team_games,
        minutes=minutes,
        player_days=player_days,
        player_teams=player_teams,
    )


def _game_day() -> q.GameDay:
    return q.GameDay(
        2023,
        GAME_DAY,
        (
            Game(
                "0022300001",
                2023,
                GAME_DAY,
                False,
                "AAA",
                "BBB",
                ("AAA", "BBB"),
                6.0,
            ),
        ),
    )


def _rehearse(adapters: dict, index: BoxIndex | None = None) -> dict:
    return q.rehearse(
        adapters,
        [_game_day()],
        index or _index(),
        pace=100.0,
        heads=HEADS,
        game_weights_all=[0.0, 0.5, 0.5],
        members_all=list(adapters),
        expected_config_hashes={arm: "a" * 64 for arm in adapters},
    )


def test_inventory_is_ten_arms_with_explicit_classification() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    assert [item.arm for item in inventory] == list(q.ARMS)
    assert [item.arm for item in q.ARM_INVENTORY] == list(q.ARMS)
    by_arm = {item.arm: item for item in inventory}
    # Permitted-update classification is surfaced per arm; only ei_daily is live.
    for item in inventory:
        assert item.permitted_daily_update == "snapshot_refit_under_frozen_config"
        assert item.permitted_basis
        assert item.live_transform_needed
        assert item.refresh_clock
        assert "VARCHAR" in item.identity_source or item.arm == "ei_daily"
        assert set(item.calibration_head_projected) == {"a", "b", "sigma"}
        assert np.isfinite(item.intercept)
    assert by_arm["ei_daily"].live_producer_2026_27 is True
    assert all(not item.live_producer_2026_27 for item in inventory if item.arm != "ei_daily")
    # Frozen settings pinned from the freeze entry.
    assert by_arm["pipm_classic"].cold_prior == (-1.7, -0.3)
    assert by_arm["xpm"].game_cold == -2.0
    assert by_arm["arc"].artifact_sha256
    assert by_arm["ei_daily"].source_kind == "rating_cache"


def test_freeze_only_inventory_is_ten_arms_with_explicit_none_report_fields() -> None:
    # Freeze + PRODUCERS alone must yield the full inventory (clean-checkout / CI
    # installed-package layout); report fields stay explicitly None, never dropped.
    inventory = q.build_arm_inventory(_freeze())
    assert [item.arm for item in inventory] == list(q.ARMS)
    for item in inventory:
        assert item.calibration_head_projected is None
        assert item.intercept is None
        record = item.record()
        assert record["calibration_head_projected"] is None
        assert record["intercept"] is None
        assert record["config_hash"]


def test_lazy_arm_inventory_rebuilds_ten_arms(monkeypatch) -> None:
    monkeypatch.setattr(q, "_ARM_INVENTORY_CACHE", None)
    inventory = q.ARM_INVENTORY
    assert [item.arm for item in inventory] == list(q.ARMS)
    # In a checkout (or repo-root cwd) the committed report enriches the fields.
    for item in inventory:
        assert item.calibration_head_projected is not None
        assert item.intercept is not None


def test_arm_inventory_access_fails_loudly_when_freeze_not_locatable(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(q, "_ARM_INVENTORY_CACHE", None)
    monkeypatch.setattr(q, "_research_candidates", lambda name: (tmp_path / "absent" / name,))
    with pytest.raises(FileNotFoundError, match="not found"):
        q.ARM_INVENTORY


def test_config_hash_drift_fails_closed() -> None:
    with pytest.raises(ValueError, match="config_hash drift"):
        q.require_config_hash("arm_a", "0" * 64, "a" * 64)
    result = _rehearse({"arm_a": _adapter(config="b" * 64), "arm_b": _adapter("arm_b")})
    record = result["per_day"][0]["arms"]["arm_a"]
    assert record["status"] == "failure"
    assert record["reason_code"] == "config_hash_drift"
    assert record["raw_margin"] is None
    assert result["per_day"][0]["arms"]["arm_b"]["status"] == "success"


def test_missing_snapshot_recorded_not_raised_and_not_ready() -> None:
    empty = DailyRatings("arm_a", "a" * 64, {})
    result = _rehearse({"arm_a": empty, "arm_b": _adapter("arm_b")})
    record = result["per_day"][0]["arms"]["arm_a"]
    assert record["status"] == "failure"
    assert record["reason_code"] == "missing_snapshot"
    assert result["per_arm_summary"]["arm_a"]["failure_reasons"] == {"missing_snapshot": 1}
    # Ensemble is skipped with the missing member named, not raised.
    ensemble = result["per_day"][0]["ensembles"]["all"]
    assert ensemble["status"] == "skipped"
    assert ensemble["missing_arms"] == ["arm_a"]

    inventory = q.build_arm_inventory(_freeze(), _report())
    synthetic = replace(inventory[0], arm="arm_a", live_producer_2026_27=False)
    coverage = {"arms": {"arm_a": {"max_season": 2025}}}
    decisions = q.readiness_decisions([synthetic], coverage, [result])
    assert decisions["arm_a"]["decision"] == "not_ready"
    assert "no_successful_historical_rehearsal" in decisions["arm_a"]["reasons"]


@dataclass(frozen=True)
class _FutureAdapter:
    model_id: str = "arm_a"
    config_hash: str = "a" * 64

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        return _snapshot(self.model_id, self.config_hash, as_of=day + timedelta(days=1))


def test_future_snapshot_rejected_and_recorded() -> None:
    future = _FutureAdapter()
    result = q.rehearse(
        {"arm_a": future, "arm_b": _adapter("arm_b")},
        [_game_day()],
        _index(),
        pace=100.0,
        heads=HEADS,
        game_weights_all=[0.0, 0.5, 0.5],
        members_all=["arm_a", "arm_b"],
        expected_config_hashes={},
    )
    record = result["per_day"][0]["arms"]["arm_a"]
    assert record["status"] == "failure"
    assert record["reason_code"] in {"future_snapshot", "snapshot_clock_mismatch"}


def test_cold_player_uses_game_cold_and_cold_share_positive() -> None:
    snap = _snapshot("arm_a", "a" * 64, game_cold=-2.0, cold=(0.5, -0.5))
    assert snap.team().cold == -2.0
    result = _rehearse(
        {"arm_a": _adapter(snapshot=snap), "arm_b": _adapter("arm_b")},
        index=_index(extra_home=(11,)),
    )
    record = result["per_day"][0]["arms"]["arm_a"]
    assert record["status"] == "success"
    assert record["game_cold_applied"] == -2.0
    assert record["cold_share_mean"] > 0.0
    assert record["cold_share_max"] > 0.0
    assert record["minutes_coverage_rated_share"] < 1.0
    assert result["per_arm_summary"]["arm_a"]["cold_share_mean"] > 0.0


def test_projected_minutes_recomputation_identical_across_arms() -> None:
    # Honest scope: game_raw computes its own minutes internally from the shared
    # BoxIndex, so this proves deterministic recomputation on identical inputs —
    # not that arms consumed a shared minutes object.
    index = _index()
    first = q.common_projected_minutes(index, _game_day().games)
    second = q.common_projected_minutes(index, _game_day().games)
    assert first == second
    result = _rehearse({"arm_a": _adapter(), "arm_b": _adapter("arm_b")}, index=index)
    day = result["per_day"][0]
    assert day["projected_minutes_recomputation_identical"] is True
    assert result["projected_minutes_recomputation_identical_all_days"] is True
    assert day["projected_minutes_digest"] == q.records_digest(
        [
            [gid, team, int(player), float(value)]
            for (gid, team), team_minutes in sorted(first.items())
            for player, value in sorted(team_minutes.items())
        ]
    )
    for arm in ("arm_a", "arm_b"):
        assert day["arms"][arm]["status"] == "success"
        assert day["arms"][arm]["minutes_players"] == 10


def test_freshness_lag_from_carry() -> None:
    as_of = GAME_DAY - timedelta(days=3)
    snap = _snapshot("arm_a", "a" * 64, as_of=as_of)
    adapter = DailyRatings(
        "arm_a",
        "a" * 64,
        {(2023, as_of): snap},
        carry={(2023, GAME_DAY): as_of},
    )
    result = _rehearse({"arm_a": adapter, "arm_b": _adapter("arm_b")})
    assert result["per_day"][0]["arms"]["arm_a"]["freshness_lag_days"] == 3


def test_probe_coverage_synthetic_and_missing(tmp_path: Path) -> None:
    data = tmp_path / "data"
    freeze = _freeze()
    arc_rel = freeze["models"]["arc"]["artifact"]
    arc_path = data / arc_rel
    arc_path.parent.mkdir(parents=True)
    with duckdb.connect() as db:
        db.execute(
            "COPY (SELECT 'arc' AS model_id, 2023 AS season, "
            "DATE '2023-10-24' AS as_of_date, 1 AS player_id) TO ? (FORMAT PARQUET)",
            [str(arc_path)],
        )
    before = hashlib.sha256(arc_path.read_bytes()).hexdigest()
    coverage = q.probe_coverage(data, freeze)
    assert hashlib.sha256(arc_path.read_bytes()).hexdigest() == before
    arc = coverage["arms"]["arc"]
    assert arc["exists"] is True
    assert arc["as_of_min"] == "2023-10-24"
    assert arc["season_max"] == 2023
    assert arc["max_season"] == 2023
    # Missing cache/artifacts are recorded, not raised.
    assert coverage["arms"]["ei_daily"]["exists"] is False
    assert coverage["arms"]["ei_daily"]["live_2026_refresh"]["exists"] is False


def _manifest(tmp_path: Path) -> tuple[dict, Path]:
    freeze = _freeze()
    report = _report()
    inventory = q.build_arm_inventory(freeze, report)
    heads, intercepts = q.frozen_heads_intercepts(report)
    game_weights, poss_weights, members = q.frozen_weights(report)
    result = _rehearse({"arm_a": _adapter(), "arm_b": _adapter("arm_b")})
    coverage = {"arms": {item.arm: {"max_season": 2025} for item in inventory}}
    _, _, freeze_sha256, report_sha256 = q.verified_frozen_inputs()
    manifest = q.build_comparator_manifest(
        inventory=inventory,
        coverage=coverage,
        rehearsals=[result],
        heads_projected=heads,
        intercepts=intercepts,
        game_weights=game_weights,
        possession_weights=poss_weights,
        members=members,
        freeze=freeze,
        freeze_sha256=freeze_sha256,
        report_sha256=report_sha256,
    )
    output = tmp_path / "comparator.json"
    q.write_comparator_manifest(manifest, output)
    return manifest, output


def test_manifest_roundtrip_tamper_and_overwrite(tmp_path: Path) -> None:
    manifest, output = _manifest(tmp_path)
    loaded = q.read_comparator_manifest(output)
    assert loaded["pins_sha256"] == manifest["pins_sha256"]
    assert loaded["comparator"]["reduced_diagnostic"]["name"] == q.REDUCED_DIAGNOSTIC_NAME
    assert (
        loaded["comparator"]["reduced_diagnostic"]["can_support_beat_m11_ensemble_claim"] is False
    )
    original = output.read_bytes()
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        q.write_comparator_manifest(manifest, output)
    assert output.read_bytes() == original

    tampered = json.loads(original)
    tampered["readiness"]["arc"]["decision"] = "prospective_ready"
    tampered_path = tmp_path / "tampered.json"
    tampered_path.write_text(json.dumps(tampered))
    with pytest.raises(ValueError, match="canonical digest"):
        q.read_comparator_manifest(tampered_path)

    # A re-sealed weights change still fails the weights pin.
    resealed = copy.deepcopy(loaded)
    resealed["weights"]["game_weights"]["all"] = [99.0]
    resealed.pop("manifest_sha256", None)
    resealed["manifest_sha256"] = q.records_digest(
        {k: v for k, v in resealed.items() if k != "manifest_sha256"}
    )
    resealed_path = tmp_path / "resealed.json"
    resealed_path.write_text(json.dumps(resealed))
    with pytest.raises(ValueError, match="pinned digest"):
        q.read_comparator_manifest(resealed_path)


def test_readiness_ei_conditionally_ready_with_live_evidence() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    coverage = {
        "arms": {
            item.arm: {
                "max_season": 2026 if item.arm == "ei_daily" else 2025,
                "live_2026_refresh": (
                    {"origins": [{"origin": "2026-11-15", "rows": 744}]}
                    if item.arm == "ei_daily"
                    else {}
                ),
            }
            for item in inventory
        }
    }
    hist = _rehearse({"arc": _adapter("arc")})
    assert hist["per_day"][0]["arms"]["arc"]["status"] == "success"
    ei_day = {
        "season": 2026,
        "day": "2026-11-15",
        "games": ["g"],
        "arms": {"ei_daily": {"status": "success"}},
    }
    decisions = q.readiness_decisions(inventory, coverage, [hist, {"per_day": [ei_day]}])
    # B1: ei_daily is gated to conditionally_ready by the blocking equivalence reason.
    assert decisions["ei_daily"]["decision"] == "conditionally_ready"
    assert decisions["ei_daily"]["conditionally_ready"] is True
    assert decisions["ei_daily"]["prospective_ready"] is False
    assert q.EI_REFRESH_EQUIVALENCE_REASON in decisions["ei_daily"]["reasons"]
    assert decisions["arc"]["decision"] == "retrospective_only"
    assert "no_live_2026_27_producer" in decisions["arc"]["reasons"]
    assert decisions["xpm"]["decision"] == "not_ready"


def _ei_origin(tmp_path: Path, *, window_last: str = "2026-11-14") -> tuple[Path, dict]:
    origin = tmp_path / "2026-11-15" / "abc"
    origin.mkdir(parents=True)
    csv_text = (
        "as_of,player_id,rating_offense,rating_defense,cold_offense,cold_defense\n"
        "2026-11-15,2,1.0,-1.0,0.25,-0.25\n"
        "2026-11-15,1,2.0,-2.0,0.25,-0.25\n"
    )
    (origin / "ratings.csv").write_text(csv_text)
    manifest = {
        "artifact_id": "abc",
        "origin": "2026-11-15",
        "version": "origin-refresh-issue-145-v4",
        "working_tree_clean": False,
        "config": {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0},
        "parents": {"spm_fit_id": "spm-1", "spm_manifest_sha256": "d" * 64},
        "source_resolution": {"mode": "retrospective"},
        "eligibility": {
            "cutoff": "2026-11-15",
            "window_last": window_last,
            "spm_origin": "contiguous@2023-06-13",
        },
        "outputs": {"ratings.csv": hashlib.sha256(csv_text.encode()).hexdigest()},
    }
    (origin / "manifest.json").write_text(json.dumps(manifest))
    return origin, manifest


def test_ei_refresh_adapter_from_synthetic_csv(tmp_path: Path) -> None:
    origin, manifest = _ei_origin(tmp_path)
    # Synthetic manifests inject their own expected ID; the real-data default is
    # the pinned EI_REFRESH_CONFIG_ID_PIN (tested separately below).
    adapter, provenance = q.ei_refresh_adapter(
        [origin], expected_config_id=q.ei_refresh_config_id([manifest])
    )
    snap = adapter.snapshot(2026, date(2026, 11, 15))
    assert snap.player_id.tolist() == [1, 2]
    assert snap.cold == (0.25, -0.25)
    assert provenance[0]["artifact_id"] == "abc"
    # B1: identity is the refresh manifest's own digest, never a caller pin.
    assert adapter.config_hash == q.ei_refresh_config_id([manifest])
    assert adapter.config_hash != "b3cf2c9c"  # not the shared M9.6 archive hash prefix
    assert snap.config_hash == adapter.config_hash
    assert provenance[0]["config_id"] == adapter.config_hash
    assert provenance[0]["mode"] == "retrospective"
    assert provenance[0]["working_tree_clean"] is False
    assert provenance[0]["version"] == "origin-refresh-issue-145-v4"


def test_ei_refresh_adapter_rejects_ratings_sha_drift(tmp_path: Path) -> None:
    origin, _manifest_dict = _ei_origin(tmp_path)
    with (origin / "ratings.csv").open("a", encoding="utf-8") as handle:
        handle.write("2026-11-15,3,0.0,0.0,0.25,-0.25\n")
    with pytest.raises(ValueError, match="ratings.csv sha256"):
        q.ei_refresh_adapter([origin], expected_config_id=None)


def test_ei_refresh_adapter_rejects_window_last_not_before_as_of(tmp_path: Path) -> None:
    origin, _manifest_dict = _ei_origin(tmp_path, window_last="2026-11-15")
    with pytest.raises(ValueError, match="window_last"):
        q.ei_refresh_adapter([origin], expected_config_id=None)


def test_substituted_report_rejected(tmp_path: Path) -> None:
    substituted = _report()
    substituted["m11"]["heads"]["projected"]["arc"]["b"] = 5.0
    substituted["analysis"]["development"]["game_weights"]["all"] = [0.0] + [0.1] * 10
    path = tmp_path / "substituted-report.json"
    path.write_text(json.dumps(substituted))
    with pytest.raises(ValueError, match="differs from its published version"):
        q.verified_frozen_inputs(report_path=path)
    with pytest.raises(ValueError, match="differs from its published version"):
        q.load_frozen_report(path)


def test_freeze_sha256_mismatch_rejected(tmp_path: Path) -> None:
    altered = _freeze()
    altered["models"]["arc"]["config_hash"] = "0" * 64
    path = tmp_path / "altered-freeze.json"
    path.write_text(json.dumps(altered))
    with pytest.raises(ValueError, match="report and freeze manifest differ"):
        q.verified_frozen_inputs(freeze_path=path)


def test_readiness_reseal_attack_rejected(tmp_path: Path) -> None:
    _manifest_dict, output = _manifest(tmp_path)
    loaded = q.read_comparator_manifest(output)
    loaded["readiness"]["arc"]["decision"] = "prospective_ready"
    loaded.pop("manifest_sha256", None)
    loaded["manifest_sha256"] = q.records_digest(loaded)
    resealed_path = tmp_path / "resealed-readiness.json"
    resealed_path.write_text(json.dumps(loaded))
    with pytest.raises(ValueError, match="re-derived readiness"):
        q.read_comparator_manifest(resealed_path)


def test_timing_free_rehearsal_digest_ignores_wall_and_rss() -> None:
    result = _rehearse({"arm_a": _adapter(), "arm_b": _adapter("arm_b")})
    mutated = copy.deepcopy(result)
    for day in mutated["per_day"]:
        for record in day["arms"].values():
            record["attempt_wall_seconds"] = 999.0
            record["process_peak_rss_mib_at_attempt"] = 1.0
    for summary in mutated["per_arm_summary"].values():
        summary["attempt_wall_seconds_total"] = 999.0
        summary["process_peak_rss_mib_max"] = 1.0
    assert q.rehearsal_digest([mutated]) == q.rehearsal_digest([result])


def test_write_manifest_enforces_outside_repository(tmp_path: Path) -> None:
    inside = RESEARCH.parent.parent / "comparator-inside-repo.json"
    assert not inside.exists()
    with pytest.raises(ValueError, match="outside the repository"):
        q.write_comparator_manifest({}, inside)
    assert not inside.exists()
    # tmp_path is outside the repo and exclusive-create still refuses a second write.
    target = tmp_path / "ok.json"
    q.write_comparator_manifest({}, target)
    with pytest.raises(ValueError, match="Refusing to overwrite"):
        q.write_comparator_manifest({}, target)


def test_research_candidates_include_cwd_fallback(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    candidates = q._research_candidates("m11-final-freeze.json")
    assert candidates[1] == tmp_path / "docs" / "research" / "m11-final-freeze.json"
    assert candidates[0].name == "m11-final-freeze.json"


def test_default_inventory_freeze_found_report_missing(monkeypatch) -> None:
    freeze_path = q.research_file("m11-final-freeze.json")

    def fake_find(name: str) -> Path | None:
        return freeze_path if name == "m11-final-freeze.json" else None

    monkeypatch.setattr(q, "_find_research_file", fake_find)
    inventory = q._load_default_inventory()
    assert [item.arm for item in inventory] == list(q.ARMS)
    assert all(item.intercept is None for item in inventory)
    assert all(item.calibration_head_projected is None for item in inventory)


def test_live_2026_coverage_requires_real_rows() -> None:
    assert q._has_live_2026_coverage({"origins": [{"origin": "2026-11-15", "rows": 0}]}) is False
    assert q._has_live_2026_coverage({"origins": [{"origin": "2025-11-15", "rows": 10}]}) is False
    assert q._has_live_2026_coverage({"origins": [{"origin": "2026-11-15", "rows": 10}]}) is True
    assert q._has_live_2026_coverage({"origins": [{}]}) is False


def _resealed(manifest: dict, path: Path) -> Path:
    manifest.pop("manifest_sha256", None)
    manifest["manifest_sha256"] = q.records_digest(manifest)
    path.write_text(json.dumps(manifest))
    return path


def test_reseal_altered_heads_rejected(tmp_path: Path) -> None:
    _manifest_dict, output = _manifest(tmp_path)
    loaded = q.read_comparator_manifest(output)
    loaded["heads_projected"]["arc"]["b"] = 5.0
    with pytest.raises(ValueError, match="heads differ"):
        q.read_comparator_manifest(_resealed(loaded, tmp_path / "heads.json"))


def test_reseal_altered_weights_with_recomputed_sha_rejected(tmp_path: Path) -> None:
    _manifest_dict, output = _manifest(tmp_path)
    loaded = q.read_comparator_manifest(output)
    loaded["weights"]["game_weights"]["all"][0] += 0.1
    loaded["weights"]["sha256"] = q.records_digest(
        {
            "game_weights": loaded["weights"]["game_weights"],
            "possession_weights": loaded["weights"]["possession_weights"],
            "members": loaded["weights"]["members"],
        }
    )
    with pytest.raises(ValueError, match="weights/members differ"):
        q.read_comparator_manifest(_resealed(loaded, tmp_path / "weights.json"))


def test_reseal_intercepts_pace_freeze_records_and_comparator_rejected(
    tmp_path: Path,
) -> None:
    _manifest_dict, output = _manifest(tmp_path)
    pristine = q.read_comparator_manifest(output)

    def attempt(label: str, mutate) -> None:
        loaded = copy.deepcopy(pristine)
        mutate(loaded)
        with pytest.raises(ValueError, match="differ"):
            q.read_comparator_manifest(_resealed(loaded, tmp_path / f"{label}.json"))

    attempt("intercepts", lambda m: m["intercepts"].__setitem__("arc", 3.0))
    attempt("pace", lambda m: m.__setitem__("pace", 200.0))
    attempt(
        "freeze_records",
        lambda m: m.__setitem__("freeze_records_sha256", "0" * 64),
    )
    attempt(
        "comparator_claim",
        lambda m: m["comparator"]["reduced_diagnostic"].__setitem__(
            "can_support_beat_m11_ensemble_claim", True
        ),
    )
    attempt(
        "comparator_status",
        lambda m: m["comparator"].__setitem__(
            "full_reference_prospective_status", "prospective_ready"
        ),
    )
    attempt("evidence_class", lambda m: m.__setitem__("evidence_class", "fabricated"))


def test_inventory_flip_reseal_rejected(tmp_path: Path) -> None:
    _manifest_dict, output = _manifest(tmp_path)
    loaded = q.read_comparator_manifest(output)
    for record in loaded["inventory"]:
        if record["arm"] == "darko_dpm":
            record["live_producer_2026_27"] = True
    loaded["coverage"]["arms"]["darko_dpm"] = {
        "max_season": 2026,
        "live_2026_refresh": {"origins": [{"origin": "2026-11-15", "rows": 744}]},
    }
    loaded["rehearsals"].append(
        {
            "label": "fake",
            "per_day": [
                {
                    "season": 2026,
                    "day": "2026-11-15",
                    "games": ["g"],
                    "arms": {"darko_dpm": {"status": "success"}},
                }
            ],
            "per_arm_summary": {},
        }
    )
    loaded["rehearsal_digest"] = q.rehearsal_digest(loaded["rehearsals"])
    loaded["readiness"]["darko_dpm"] = {
        "decision": "prospective_ready",
        "prospective_ready": True,
        "conditionally_ready": False,
        "retrospective_ready": True,
        "reasons": [],
        "conditions": [],
        "rehearsal_attempts": 1,
        "rehearsal_successes": 1,
        "rehearsal_successes_2026": 1,
        "coverage_max_season": 2026,
        "live_2026_coverage": True,
    }
    with pytest.raises(ValueError, match="inventory differs"):
        q.read_comparator_manifest(_resealed(loaded, tmp_path / "flip.json"))


def test_ei_refresh_config_pin_matches_real_manifest_payload() -> None:
    real_payload = {
        "config": {"window": "W2", "offense_ridge": 8000.0, "defense_ridge": 8000.0},
        "parents": {
            "addendum_sha256": "1076ab0bcfd022f39b68e99eaf9398ce7bec6d99985933821bf8f8bd68762d7c",
            "spm_fit_id": "b7618cf5e4cdf8057af5543823128d87cbc57da9a7f7bdee9739b33da59f386d",
            "spm_manifest_sha256": "376d89ceb41ca8b90b1e36b3c6a6ad5d9ea09c32acd4e78114c16ec73f96786d",
        },
        "version": "origin-refresh-issue-145-v4",
    }
    assert q.ei_refresh_config_id([real_payload]) == q.EI_REFRESH_CONFIG_ID_PIN
    assert q.EI_REFRESH_CONFIG_ID_PIN == (
        "d68bcb1c345d43439be9b717af0ff9cdb88b08a6cc5fe2bc285bd2d63aa1b655"
    )


def test_ei_refresh_adapter_default_pin_rejects_synthetic_config(tmp_path: Path) -> None:
    origin, _manifest_dict = _ei_origin(tmp_path)
    with pytest.raises(ValueError, match="config identity drift"):
        q.ei_refresh_adapter([origin])


def test_ei_readiness_default_deny_provenance() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    ei_item = next(item for item in inventory if item.arm == "ei_daily")
    ei_day = {
        "season": 2026,
        "day": "2026-11-15",
        "games": ["g"],
        "arms": {"ei_daily": {"status": "success"}},
    }

    def decide(origin: dict) -> dict:
        coverage = {
            "arms": {
                "ei_daily": {
                    "max_season": 2025,
                    "live_2026_refresh": {"origins": [origin]},
                }
            }
        }
        return q.readiness_decisions([ei_item], coverage, [{"per_day": [ei_day]}])["ei_daily"]

    missing = decide({"origin": "2026-11-15", "rows": 744})
    assert "refresh_source_resolution_retrospective" in missing["reasons"]
    assert "refresh_working_tree_not_clean" in missing["reasons"]
    assert missing["decision"] == "conditionally_ready"
    clean = decide(
        {
            "origin": "2026-11-15",
            "rows": 744,
            "mode": "strict_rolling",
            "working_tree_clean": True,
        }
    )
    assert clean["reasons"] == [q.EI_REFRESH_EQUIVALENCE_REASON]
    assert clean["decision"] == "conditionally_ready"


def test_write_manifest_refuses_inside_fake_repo_from_unrelated_cwd(
    monkeypatch, tmp_path: Path
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    fake_root = tmp_path / "repo"
    marker = fake_root / "docs" / "research" / "m11-final-freeze.json"
    marker.parent.mkdir(parents=True)
    marker.write_text("{}")
    target = fake_root / "out.json"
    with pytest.raises(ValueError, match="outside the repository"):
        q.write_comparator_manifest({}, target)
    assert not target.exists()


def test_ei_refresh_adapter_rejects_duplicate_origin_dirs(tmp_path: Path) -> None:
    origin, _manifest_dict = _ei_origin(tmp_path)
    with pytest.raises(ValueError, match="Duplicate EI refresh origin"):
        q.ei_refresh_adapter([origin, origin], expected_config_id=None)


def test_ei_refresh_adapter_rejects_duplicate_as_of(tmp_path: Path) -> None:
    origin, _manifest_dict = _ei_origin(tmp_path)
    copy_dir = tmp_path / "copy"
    copy_dir.mkdir()
    for name in ("ratings.csv", "manifest.json"):
        (copy_dir / name).write_bytes((origin / name).read_bytes())
    with pytest.raises(ValueError, match="Duplicate EI refresh as_of"):
        q.ei_refresh_adapter([origin, copy_dir], expected_config_id=None)
