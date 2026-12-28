"""Exercise the frozen T-0 admission rules offline, with invented historical lineups."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from bil.live.tipoff import Lineups, TipoffError, inactives, usable
from bil.models.apex.tipoff import TipoffReceipt, write_tipoff_receipt

TIP = datetime(2024, 1, 10, 22, tzinfo=UTC)
NOW = TIP - timedelta(minutes=5)
SLATE = [dict(game_id="1", home="11", away="22", tip=TIP.isoformat())]
FIVES = {"11": [1, 2, 3, 4, 5], "22": [6, 7, 8, 9, 10]}


def test_recheck_withdrawn_and_stale_lineups(tmp_path):
    path = tmp_path / "fixture.json"

    def refresh(games, age):
        path.write_text(
            json.dumps(
                dict(
                    observed_utc=(NOW - timedelta(minutes=age)).isoformat(),
                    source="synthetic",
                    games=games,
                )
            )
        )
        return Lineups.read(path)

    initial = refresh({"1": FIVES}, 20)
    take, skip = usable(SLATE, initial, NOW)
    assert not skip and "1" in take
    assert inactives({"11": [1]}, "11", "22", take["1"]) is None
    assert inactives({"11": [12], "22": [12]}, "11", "22", take["1"]) is None
    assert usable([], initial, NOW) == ({}, {})
    for age in (-1, 21):
        with pytest.raises(TipoffError):
            usable(SLATE, refresh({"1": FIVES}, age), NOW)
    for games in ({}, {"1": {**FIVES, "11": [1, 1, 2, 3, 4]}}):
        assert "1" in usable(SLATE, refresh(games, 0), NOW)[1]
    assert "1" in usable(SLATE, refresh({"1": FIVES}, 0), TIP)[1]


@pytest.fixture
def receipt():
    return TipoffReceipt(
        game_id="1",
        tip_utc=TIP.isoformat(),
        observed_utc=NOW.isoformat(),
        made_utc=NOW.isoformat(),
        lineup_source="synthetic",
        lineup_sha256="a" * 64,
        t30_h2_margin=1,
        t0_h2_margin=2,
        delta_h2_margin=1,
        t30_h2_win_prob=0.53,
        t0_h2_win_prob=0.56,
        t30_h2_total=210,
        t0_h2_total=211,
        t0_ens_v1_margin=None,
        t0_ens_v1_prob=None,
        t30_closure_err=0,
        t0_closure_err=0,
        t30_closure_err_total=0,
        t0_closure_err_total=0,
        fives=FIVES,
        inactive={},
        minutes_l1_shift=4,
    )


def test_failed_tipoff_witness_does_not_publish(tmp_path, receipt):
    with pytest.raises(ValueError, match="after tip"):
        write_tipoff_receipt(
            receipt, tmp_path, sign_rfc3161=True, witness=lambda *_: (TIP, "fake", None)
        )
    assert not list(tmp_path.iterdir())
    first, _ = write_tipoff_receipt(receipt, tmp_path)
    second, _ = write_tipoff_receipt(receipt, tmp_path)
    assert first == second and len(list(tmp_path.iterdir())) == 1
    assert "h2_total" in json.loads(first.read_text())["t0"]


@pytest.mark.parametrize("suffix", [".json", ".tsq", ".tsr"])
def test_publish_interruption_and_retry(tmp_path, receipt, suffix, monkeypatch):
    import os
    import runpy
    from pathlib import Path

    audit = runpy.run_path(str(Path(__file__).parents[1] / "scripts/m15_receipts.py"))["audit"]
    monkeypatch.setitem(audit.__globals__, "verify_receipt", lambda *_: (NOW, "fake"))
    tips = {"1": TIP}

    def witness(_, p, at=NOW):
        for ext in [".tsq", ".tsr"]:
            p.with_suffix(ext).write_bytes(b"fake")
        return at, "fake", []

    def publish(sign=witness):
        return write_tipoff_receipt(receipt, tmp_path, sign_rfc3161=True, witness=sign)

    replace = os.replace

    def interrupted(src, dest):
        if dest.suffix == suffix:
            raise OSError("interruption")
        replace(src, dest)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupted)
        with pytest.raises(OSError, match="interruption"):
            publish()
    assert audit(tmp_path, tips)["game/1"] == "no_verified_timestamp"
    before = {f: f.read_bytes() for f in tmp_path.iterdir()}
    with pytest.raises(ValueError, match="after tip"):
        publish(lambda folder, p: witness(folder, p, TIP))
    assert before == {f: f.read_bytes() for f in tmp_path.iterdir()}
    # Separate branch of the simulation where the retry completes before tip.
    p, _ = publish()
    assert audit(tmp_path, tips) == {p.stem: "timestamp_verified"}
    complete = {f: f.read_bytes() for f in tmp_path.iterdir()}
    with pytest.raises(ValueError, match="after tip"):
        publish(lambda folder, path: witness(folder, path, TIP))
    assert complete == {f: f.read_bytes() for f in tmp_path.iterdir()}
