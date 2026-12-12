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
from bil.evaluation.m11_inputs import read as read_json_file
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


def test_common_projected_minutes_identical_across_arms() -> None:
    index = _index()
    first = q.common_projected_minutes(index, _game_day().games)
    second = q.common_projected_minutes(index, _game_day().games)
    assert first == second
    result = _rehearse({"arm_a": _adapter(), "arm_b": _adapter("arm_b")}, index=index)
    day = result["per_day"][0]
    assert day["common_minutes_identical"] is True
    assert result["common_minutes_identical_all_days"] is True
    assert day["minutes_digest"] == q.records_digest(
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


def test_readiness_ei_prospective_only_with_live_evidence() -> None:
    inventory = q.build_arm_inventory(_freeze(), _report())
    coverage = {
        "arms": {
            item.arm: {
                "max_season": 2026 if item.arm == "ei_daily" else 2025,
                "live_2026_refresh": {"origins": [{}]} if item.arm == "ei_daily" else {},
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
    assert decisions["ei_daily"]["decision"] == "prospective_ready"
    assert decisions["arc"]["decision"] == "retrospective_only"
    assert "no_live_2026_27_producer" in decisions["arc"]["reasons"]
    assert decisions["xpm"]["decision"] == "not_ready"


def test_ei_refresh_adapter_from_synthetic_csv(tmp_path: Path) -> None:
    origin = tmp_path / "2026-11-15" / "abc"
    origin.mkdir(parents=True)
    (origin / "ratings.csv").write_text(
        "as_of,player_id,rating_offense,rating_defense,cold_offense,cold_defense\n"
        "2026-11-15,2,1.0,-1.0,0.25,-0.25\n"
        "2026-11-15,1,2.0,-2.0,0.25,-0.25\n"
    )
    (origin / "manifest.json").write_text(
        json.dumps({"artifact_id": "abc", "origin": "2026-11-15", "config": {"window": "W2"}})
    )
    adapter, provenance = q.ei_refresh_adapter([origin], config_hash="c" * 64)
    snap = adapter.snapshot(2026, date(2026, 11, 15))
    assert snap.player_id.tolist() == [1, 2]
    assert snap.cold == (0.25, -0.25)
    assert provenance[0]["artifact_id"] == "abc"
    # The public freeze loader is exercised for parity with the synthetic path.
    assert read_json_file(RESEARCH / "m11-final-freeze.json")["issue"] == 349
