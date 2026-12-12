import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from bil.evaluation import m12_witness as witness
from bil.evaluation.m12_delivery import Evidence, counts, input_pin, make_bundle, read_delivery
from bil.evaluation.m12_rehearsal import candidate, controls_for, slate
from bil.evaluation.m12_witness import digest, encode, initialize, open_receipt, submit

START = datetime(2026, 12, 2, 23, 0, tzinfo=UTC)
PLAN = slate(START, 1)
GAME = PLAN.games[0]
KEY = GAME.game_id
TIP = GAME.scheduled_tip


def seal(root, slot, payload, at):
    # Deterministic boundary tests only. Real subprocess restart is exercised separately.
    with patch.object(witness, "datetime") as clock:
        clock.now.return_value = at
        return witness._accept(root, slot, payload)


def bundle(denom, game=GAME, generated=START, plan=PLAN):
    snap, control = controls_for(game)
    data = input_pin(game, snap, control)
    payload = make_bundle(
        plan, denom, game, snap, replace(control, generated_at=generated), candidate(control)
    )
    return payload, Evidence(game, data, TIP)


def check(public, denom, raw, evidence):
    return read_delivery(public, PLAN, denom, {KEY: [raw]}, {KEY: evidence})[KEY].reason


@pytest.fixture
def registered(tmp_path):
    root = tmp_path / "witness"
    public = initialize(root)
    denom = seal(root, "denominator", PLAN.payload(), START - timedelta(hours=1))
    return root, public, denom


def test_real_process_restart_and_conflict(tmp_path):
    root = tmp_path / "offline"
    public = initialize(root)
    before = datetime.now(UTC)
    receipt = submit(root, KEY, b'{"a":1}')
    seen, body = open_receipt(public, KEY, receipt)
    assert before <= seen <= datetime.now(UTC)
    assert body == {"a": 1}
    assert submit(root, KEY, b'{"a":1}') == receipt
    with pytest.raises(ValueError):
        submit(root, KEY, b'{"a":2}')
    assert (root / KEY).read_bytes() == receipt
    with pytest.raises(ValueError):
        open_receipt(initialize(tmp_path / "other"), KEY, receipt)


@pytest.mark.parametrize(
    "generated,frozen,actual,reason",
    [
        (0, 0, 301, "admitted"),
        (0, 300, 301, "admitted"),
        (300, 300, 301, "admitted"),
        (-1, 0, 301, "clock_order"),
        (2, 1, 301, "clock_order"),
        (1, 301, 2500, "late"),
        (1, 100, 100, "not_before_tip"),
        (0, 1, None, "unknown_tip"),
    ],
)
def test_clock_boundaries(registered, generated, frozen, actual, reason):
    root, public, denom = registered
    payload, evidence = bundle(denom, generated=START + timedelta(seconds=generated))
    raw = seal(root, KEY, payload, START + timedelta(seconds=frozen))
    tip = None if actual is None else START + timedelta(seconds=actual)
    assert check(public, denom, raw, replace(evidence, actual_tip=tip)) == reason


def test_controls_and_identifier_bindings(registered):
    root, public, denom = registered
    payload, evidence = bundle(denom)
    raw = seal(root, KEY, payload, START)
    _, body = open_receipt(public, KEY, raw)
    arms = body["arms"]
    assert len({a["id"] for a in arms.values()}) == 3
    assert {p: float(v) for p, v in arms["rolling"]["minutes"]["1"].items()} == {
        str(100 + i): 30 for i in range(8)
    }
    assert arms["proportional"]["minutes"]["1"]["101"] == pytest.approx(240 / 7)
    assert arms["fixture"]["minutes"]["1"]["101"] == pytest.approx(240 / 7 - 1)
    assert check(public, denom, raw, replace(evidence, inputs="c" * 64)) == "invalid_bundle"
    later = bundle(denom, generated=START + timedelta(seconds=1))[0]
    other = replace(PLAN, models={**PLAN.models, "fixture": "f" * 64})
    for alternative in (later, bundle(denom, plan=other)[0]):
        assert json.loads(alternative)["arms"]["fixture"]["id"] != arms["fixture"]["id"]
    assert counts(read_delivery(public, other, denom, {}, {})) == {"invalid_denominator": 1}


@pytest.mark.parametrize(
    "case", ["tamper", "time", "missing", "wrong_id", "model", "broken", "extra"]
)
def test_corrupt_or_incomplete(registered, case):
    root, public, denom = registered
    payload, evidence = bundle(denom)
    body = json.loads(payload)
    if case == "missing":
        del body["arms"]["proportional"]
    if case == "wrong_id":
        body["arms"]["fixture"]["id"] = "b" * 64
    if case == "model":
        body["arms"]["rolling"]["model"] = "a" * 64
    if case == "broken":
        body["arms"] = None
    raw = seal(root, KEY, encode(body), START)
    envelope = json.loads(raw)
    if case == "tamper":
        envelope["payload"] = "{}"
        envelope["receipt"]["sha256"] = digest(b"{}")
    if case == "time":
        envelope["receipt"]["seen"] = TIP.isoformat()
    if case == "extra":
        envelope["other"] = None
    assert check(public, denom, encode(envelope), evidence) in ("unverifiable", "invalid_bundle")


def test_expected_denominator(registered):
    root, public, denom = registered
    plan = slate(START, 3)
    for bad in (denom, None, b"{}"):
        assert counts(read_delivery(public, plan, bad, {}, {})) == {"invalid_denominator": 3}
    with pytest.raises(ValueError):
        replace(plan, games=(GAME, GAME)).payload()
    late = seal(root, KEY, bundle(denom)[0], TIP)
    assert counts(read_delivery(public, PLAN, denom, {KEY: [late, late]}, {})) == {"duplicate": 1}
    assert counts(read_delivery(public, PLAN, denom, {}, {})) == {"missing": 1}
    assert counts(read_delivery(public, PLAN, denom, {KEY: [late]}, {})) == {"missing_evidence": 1}


def test_denominator_must_precede_origin(tmp_path):
    root = tmp_path / "w"
    public = initialize(root)
    raw = seal(root, "denominator", PLAN.payload(), START)
    assert counts(read_delivery(public, PLAN, raw, {}, {})) == {"invalid_denominator": 1}


def test_partial_inputs_and_inconsistent_pins():
    snap, control = controls_for(GAME)
    partial = controls_for(GAME, partial=True)
    for inputs in (
        partial,
        (snap, replace(control, box_sha256=())),
        (snap, replace(control, pdf_sha256="b" * 64)),
    ):
        with pytest.raises(ValueError):
            input_pin(GAME, *inputs)


def test_correction_limits_and_no_refreeze(registered):
    root, public, denom = registered
    game = replace(
        GAME,
        scheduled_tip=TIP + timedelta(minutes=10),
        schedule_sha256="d" * 64,
        schedule_available_at=START - timedelta(minutes=10),
    )
    generated = START + timedelta(minutes=10)
    payload, evidence = bundle(denom, game, generated)
    raw = seal(root, KEY, payload, generated)
    assert check(public, denom, raw, evidence) == "admitted"
    later = replace(game, schedule_sha256="e" * 64, schedule_available_at=generated)
    assert check(public, denom, raw, replace(evidence, latest=later)) == "invalid_correction"
    assert check(public, denom, raw, replace(evidence, latest=GAME)) == "invalid_bundle"
    with pytest.raises(ValueError, match="conflicting"):
        seal(root, KEY, bundle(denom, later, generated)[0], generated)


def test_recover_by_slot_after_lost_ack(registered):
    root, public, denom = registered
    payload, evidence = bundle(denom)
    seal(root, KEY, payload, START)
    del payload
    raw = witness.recover(root, public, KEY)
    assert check(public, denom, raw, evidence) == "admitted"
    with pytest.raises(ValueError):
        witness.recover(root, public, "../key")
    with pytest.raises(FileNotFoundError):
        witness.recover(root, public, "0022699999")
    with pytest.raises(ValueError):
        witness.recover(root, initialize(root.parent / "other"), KEY)


def test_unexpected_keys_and_team_changes(registered):
    root, public, denom = registered
    corrected = replace(
        GAME,
        home_id=GAME.away_id,
        away_id=GAME.home_id,
        schedule_sha256="f" * 64,
        schedule_available_at=START,
    )
    payload, evidence = bundle(denom, corrected)
    raw = seal(root, KEY, payload, START)
    assert check(public, denom, raw, evidence) == "invalid_correction"
    with pytest.warns(UserWarning, match="1 unexpected"):
        assert counts(read_delivery(public, PLAN, denom, {"0022699999": [raw]}, {})) == {
            "missing": 1
        }
