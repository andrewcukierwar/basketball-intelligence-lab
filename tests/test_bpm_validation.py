"""BPM validation (#338): as-of snapshots, native predictor, pairing and the freeze check."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.evaluation.m11_ratings import canonical_parquet
from bil.models.bpm import spec
from bil.models.bpm import validation as v
from bil.models.pipm import validation as pipm_validation


def _build(tmp: Path) -> Path:
    build = tmp / "build"
    build.mkdir()
    # Cutoffs 10-22 (carry only), 10-23 and 10-25. The 10-25 row for player 1 reflects games
    # dated 10-23 and 10-24, and player 3 appears only then.
    rows = """
        (2024, DATE '2024-10-22', 1::BIGINT, 0.1, 0.1),
        (2024, DATE '2024-10-22', 2::BIGINT, 0.2, 0.2),
        (2024, DATE '2024-10-23', 1::BIGINT, 1.0, 0.5),
        (2024, DATE '2024-10-23', 2::BIGINT, -1.0, 0.0),
        (2024, DATE '2024-10-25', 1::BIGINT, 2.0, 0.5),
        (2024, DATE '2024-10-25', 3::BIGINT, 0.5, -0.5)
    """
    columns = ", ".join(f"{arm.name}_obpm, {arm.name}_dbpm" for arm in spec.ARMS)
    selects = ", ".join(
        f"o + {i} AS {arm.name}_obpm, d AS {arm.name}_dbpm" for i, arm in enumerate(spec.ARMS)
    )
    with duckdb.connect() as db:
        db.execute(f"""
            COPY (SELECT season, cutoff, player, {selects}
                  FROM (VALUES {rows}) t(season, cutoff, player, o, d))
            TO '{build / "2024-25.asof.parquet"}' (FORMAT PARQUET)""")
    assert columns  # every arm has an obpm and dbpm column
    return build


DATES = [
    (2024, date(2024, 10, 22)),
    (2024, date(2024, 10, 23)),
    (2024, date(2024, 10, 24)),  # no cutoff: the 10-23 snapshot
    (2024, date(2024, 10, 25)),
]


def _by_day(rows: list[tuple[int, date, int, float, float]]) -> dict[Any, dict[int, Any]]:
    out: dict[Any, dict[int, tuple[float, float]]] = {}
    for _, day, player, o, d in rows:
        out.setdefault(day, {})[player] = (o, d)
    return out


def test_snapshot_uses_latest_cutoff_on_or_before_the_date(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "bpm2", DATES, "a" * 64, tmp_path / "out.parquet")
    by_day = _by_day(rows)
    assert by_day[date(2024, 10, 22)] == {1: (0.1, 0.1), 2: (0.2, 0.2)}
    assert by_day[date(2024, 10, 23)] == {1: (1.0, 0.5), 2: (-1.0, 0.0)}
    assert by_day[date(2024, 10, 24)] == by_day[date(2024, 10, 23)]
    # A cutoff on the date itself applies (its rows use games strictly before the date).
    assert by_day[date(2024, 10, 25)] == {1: (2.0, 0.5), 3: (0.5, -0.5)}
    # Another arm reads its own columns.
    with duckdb.connect() as db:
        other = v.snapshots(db, build, "t_off", DATES, "a" * 64, tmp_path / "o.parquet")
    assert _by_day(other)[date(2024, 10, 23)][1] == (1.0 + 1, 0.5)
    adapter = canonical_parquet("bpm_bpm2", "a" * 64, tmp_path / "out.parquet")
    assert adapter.snapshot(2024, date(2024, 10, 24)).player_id.tolist() == [1, 2]
    # fit_through is the day before the snapshot's cutoff, not the day before the date (#414).
    fits = dict(
        duckdb.connect()
        .execute(f"SELECT DISTINCT as_of_date, fit_through FROM '{tmp_path / 'out.parquet'}'")
        .fetchall()
    )
    assert fits[date(2024, 10, 24)] == date(2024, 10, 22)  # cutoff 10-23
    assert fits[date(2024, 10, 25)] == date(2024, 10, 24)  # cutoff on the date itself
    assert all(f < d for d, f in fits.items())


def test_later_cutoff_rows_appear_only_from_their_date(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "bpm2", DATES, "a" * 64, tmp_path / "out.parquet")
    # Player 3's first row has cutoff 10-25 (games strictly before it): he is absent on every
    # earlier date and present on the 10-25 date itself, and no earlier date sees 10-25's values.
    first: dict[int, date] = {}
    for _, day, player, *_ in rows:
        first[player] = min(first.get(player, day), day)
    assert first[3] == date(2024, 10, 25)
    by_day = _by_day(rows)
    assert all(by_day[d].get(1) != (2.0, 0.5) for _, d in DATES[:3])
    assert by_day[date(2024, 10, 25)][1] == (2.0, 0.5)


def test_opening_days_must_match_the_pipm_build(tmp_path: Path) -> None:
    days = {s: date(s, 10, 20) for s in pipm_validation.SEASONS}
    pipm = tmp_path / "pipm"
    pipm.mkdir()
    manifest = {"opening_days": {str(s): d.isoformat() for s, d in days.items()}}
    (pipm / "manifest.json").write_text(json.dumps(manifest))
    v.check_opening_days({**days, 1999: date(1999, 1, 1)}, pipm)
    days[2023] = date(2023, 10, 21)
    with pytest.raises(ValueError, match="2023: BPM opening day differs"):
        v.check_opening_days(days, pipm)


def test_native_predictor_uses_level_and_replacement_cold(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "bpm2", DATES, "a" * 64, tmp_path / "out.parquet")
    levels = {key: 110.0 + i for i, key in enumerate(DATES)}
    adapter = v.native_adapter("bpm_bpm2", "a" * 64, rows, levels)
    snap = adapter.snapshot(2024, date(2024, 10, 23))
    assert snap.native_level == 111.0
    assert snap.cold == v.COLD == (-1.7, -0.3) == pipm_validation.COLD
    off, _ = snap.component(np.array([[1, 2, 99]]), 0, native=True)
    np.testing.assert_allclose(off, [[1.0, -1.0, -1.7]])
    defense, _ = snap.component(np.array([[1, 99, 2]]), 1, native=True)
    np.testing.assert_allclose(defense, [[0.5, -0.3, 0.0]])
    # Predictor arithmetic: level + sum offense OBPM - sum defense DBPM.
    predicted = snap.native_level + off.sum() - defense.sum()
    assert predicted == pytest.approx(111.0 + (1.0 - 1.0 - 1.7) - (0.5 - 0.3 + 0.0))


def test_native_adapter_requires_scored_levels(tmp_path: Path) -> None:
    build = _build(tmp_path)
    with duckdb.connect() as db:
        rows = v.snapshots(db, build, "bpm2", DATES, "a" * 64, tmp_path / "out.parquet")
    with pytest.raises(ValueError, match="No LEBRON level"):
        v.native_adapter("bpm_bpm2", "a" * 64, rows, {})


def test_snapshot_rejects_a_date_before_the_first_cutoff(tmp_path: Path) -> None:
    build = _build(tmp_path)
    early = [(2024, date(2024, 10, 21))]
    with duckdb.connect() as db, pytest.raises(ValueError, match="dates have no snapshot"):
        v.snapshots(db, build, "bpm2", early, "a" * 64, tmp_path / "x.parquet")


def test_arms_and_ablation_pairs_follow_spec_section_7() -> None:
    assert len(v.ARMS) == 9 and v.PRIMARY == ("bpm2",)
    known = {v.model_id(a) for a in v.ARMS} | set(v.COMPARATORS) | {v.STRUCTURAL}
    for a, r in [*v.ABLATIONS.values(), *v.HEAD_TO_HEAD.values()]:
        assert a in known and r in known
    against_bpm2 = {a for a, r in v.ABLATIONS.values() if r == "bpm_bpm2"}
    assert against_bpm2 == {v.model_id(a) for a in v.ARMS if a != "bpm2"}
    assert v.ABLATIONS["structural_vs_pipm_classic"] == ("bpm_bpm2", "pipm_classic")
    assert len(v.ABLATIONS) == 9


def _preds() -> tuple[Any, Any, dict[str, Any]]:
    rng = np.random.default_rng(7)
    n = 4000
    clusters = np.repeat(np.arange(n // 10), 10)
    truth = rng.normal(0, 1, n)
    y = truth + rng.normal(0, 1, n)
    preds = {
        name: truth + rng.normal(0, 2.0, n)
        for name in (*(v.model_id(a) for a in v.ARMS), v.STRUCTURAL)
    }
    preds[v.model_id("pos3")] = truth + rng.normal(0, 0.3, n)  # clearly better than bpm2
    preds["lebron"] = preds[v.STRUCTURAL]
    return y, clusters, preds


def test_pairing_is_deterministic_and_improves_only_when_interval_below_zero() -> None:
    y, clusters, preds = _preds()
    first = v._score(y, clusters, preds)
    again = v._score(y, clusters, preds)
    assert first == again
    assert first["ablations"]["position_role_fixed_3"]["verdict"] == "better"
    assert first["ablations"]["team_off"]["verdict"] != "better"
    # The pair is arm minus reference, so a better arm has a negative delta.
    pair = first["ablations"]["position_role_fixed_3"]
    assert pair["delta"] < 0
    assert first["possessions"] == y.size and first["games"] == 400
    assert set(first["head_to_head"]) == {"bpm2_vs_lebron"}  # no same-day head in preds


def test_freeze_record_is_checked_against_the_commit_and_current_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    freeze = root / "docs" / "bpm-freeze-v1.json"
    state = {"code_sha256": {"a.py": "1" * 64}, "arms": ["bpm2"]}
    freeze.write_text(json.dumps(state))
    run = lambda *args: subprocess.run(  # noqa: E731
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )
    run("init", "-q")
    monkeypatch.setattr(v, "ROOT", root)
    monkeypatch.setattr(v, "FREEZE", freeze)
    monkeypatch.setattr(v, "record", lambda *_: json.loads(json.dumps(state)))
    with pytest.raises(subprocess.CalledProcessError):  # nothing committed yet
        v.check_freeze(tmp_path, tmp_path, tmp_path)
    run("add", ".")
    run("commit", "-qm", "freeze")
    digest = v.check_freeze(tmp_path, tmp_path, tmp_path)
    assert len(digest) == 64
    # Code hashes that moved after the freeze refuse to score.
    state["code_sha256"] = {"a.py": "2" * 64}
    with pytest.raises(ValueError, match="differs from the freeze record.*code_sha256"):
        v.check_freeze(tmp_path, tmp_path, tmp_path)
    state["code_sha256"] = {"a.py": "1" * 64}
    # An edited but uncommitted record refuses to score.
    freeze.write_text(json.dumps({**state, "arms": []}))
    with pytest.raises(ValueError, match="Commit the BPM freeze record"):
        v.check_freeze(tmp_path, tmp_path, tmp_path)


V1_FREEZE_COMMIT = "ac28c26f5a0d8d65a71d40238489b32124313d7e"  # #409


def _has_commit(commit: str) -> bool:
    if not (v.ROOT / ".git").exists():
        return False
    probe = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=v.ROOT, capture_output=True
    )
    return probe.returncode == 0


@pytest.mark.skipif(
    not _has_commit(V1_FREEZE_COMMIT), reason="needs a git checkout with the v1 freeze commit"
)
def test_committed_freeze_record_matches_the_hashed_code() -> None:
    """v1 is historical since #414 (bpm-rating-v4): it must match the code at its freeze commit.

    Scoring v1 again means a clean-tree replay at that commit; the live code at HEAD is v4,
    frozen by bpm-freeze-v2 (#414).
    """
    frozen = json.loads((v.RESEARCH / "bpm-freeze-v1.json").read_text())
    assert frozen["version"] == "bpm-freeze-v1"
    for path, digest in frozen["code_sha256"].items():
        blob = subprocess.check_output(["git", "show", f"{V1_FREEZE_COMMIT}:{path}"], cwd=v.ROOT)
        assert hashlib.sha256(blob).hexdigest() == digest, path
    for module in ("rapm/context_ablation", "evaluation/eligibility", "darko/validation"):
        assert any(module in path for path in frozen["code_sha256"])
    assert frozen["bootstrap"] == {"resamples": 2000, "seed": 2023}
    assert len(frozen["rating_build_manifest_sha256"]) == 64
    assert set(frozen["ablations"]) == set(v.ABLATIONS)
    # The live code has moved on, so check_freeze refuses v1 at HEAD.
    assert frozen["code_sha256"] != v.code_hashes()


V2_FREEZE_COMMIT = "eef948c9dc1c73de5de9c8461ac64f0f469e4b20"  # #414


@pytest.mark.skipif(
    not _has_commit(V2_FREEZE_COMMIT), reason="needs a git checkout with the v2 freeze commit"
)
def test_v2_freeze_record_matches_the_code_at_its_freeze_commit() -> None:
    """v2 is historical since the #505 mechanical rebind to v3 (ADR-0071): it must still
    match the code at its own freeze commit, read by explicit path, not via the live
    ``v.FREEZE`` pointer (which now binds v3)."""
    frozen = json.loads((v.RESEARCH / "bpm-freeze-v2.json").read_text())
    assert frozen["version"] == "bpm-freeze-v2"
    assert v.VERSION == "bpm-freeze-v3"
    assert frozen["rating_contract"] == "bpm-rating-issue-414-v4"
    for path, digest in frozen["code_sha256"].items():
        blob = subprocess.check_output(["git", "show", f"{V2_FREEZE_COMMIT}:{path}"], cwd=v.ROOT)
        assert hashlib.sha256(blob).hexdigest() == digest, path
    # Live code has moved on (pilot_sources pins, #491), which is why v3 rebinds it.
    assert frozen["code_sha256"] != v.code_hashes()


def test_live_v3_freeze_record_matches_head_code_and_repo_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Live-HEAD regression (#505): the binding freeze must match the checked-out tree,
    with no git-history or private-build dependency (unlike the historical pins above).

    Paths derive from the test file, not the installed package: in CI the wheel installs
    ``bil`` into site-packages, where ``v.ROOT``/``v.RESEARCH`` point outside the checkout
    (the EPM live test uses the same convention).
    """
    root = Path(__file__).resolve().parents[1]
    research = root / "docs" / "research"
    monkeypatch.setattr(v, "ROOT", root)
    frozen = json.loads((research / v.FREEZE.name).read_text())
    assert frozen["version"] == v.VERSION == "bpm-freeze-v3"
    assert frozen["code_sha256"] == v.code_hashes()
    assert frozen["code_closure_roots"] == list(v.ROOTS)
    repo_inputs = {
        "bpm_methodology": "bpm-methodology.md",
        "bpm_rating_summary": "bpm-rating-v4.json",
        "pipm_freeze": "pipm-freeze-v1.json",
        "m11_context_freeze": "m11-context-freeze.json",
        "m11_protocol": "m11-benchmark-protocol.md",
        "lebron_freeze": "lebron-freeze-v2.json",
        "expected_impact_outer_addendum": "expected-impact-outer-addendum.md",
    }
    for key, name in repo_inputs.items():
        assert frozen["inputs_sha256"][key] == v.sha256_file(research / name), key
    # The rebind is mechanical: only the two expected code hashes and the provenance
    # fields differ from v2; model, configuration and results fields are identical.
    v2 = json.loads((research / "bpm-freeze-v2.json").read_text())
    assert set(frozen) - set(v2) == {"mechanical_rebind"}
    changed = {k for k in v2 if frozen[k] != v2[k]}
    assert changed == {"version", "supersedes", "spec_amendment", "code_sha256"}
    code_changed = {
        p for p in v2["code_sha256"] if frozen["code_sha256"][p] != v2["code_sha256"][p]
    }
    assert code_changed == {
        "src/bil/data/pilot_sources.py",
        "src/bil/models/bpm/validation.py",
    }
    assert frozen["predictor"] == v2["predictor"]
    assert frozen["predictor"]["cold_prior"] == list(v.COLD)
    assert "pilot_sources" in frozen["mechanical_rebind"]


def test_closure_follows_imports_transitively(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src" / "bil"
    (src / "sub").mkdir(parents=True)
    (src / "__init__.py").write_text("")
    (src / "sub" / "__init__.py").write_text("")
    (src / "root.py").write_text("from bil.sub import leaf\n")
    (src / "sub" / "leaf.py").write_text("def f():\n    from bil import deep\n")
    (src / "deep.py").write_text("import json\n")
    monkeypatch.setattr(v, "ROOT", tmp_path)
    assert v.import_closure(("bil.root",)) == [
        "src/bil/__init__.py",
        "src/bil/deep.py",
        "src/bil/root.py",
        "src/bil/sub/__init__.py",
        "src/bil/sub/leaf.py",
    ]


def test_check_freeze_recomputes_the_real_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bil.models.bpm import rating

    root = tmp_path / "repo"
    research = root / "docs" / "research"
    research.mkdir(parents=True)
    (root / "src" / "bil").mkdir(parents=True)
    code = root / "src" / "bil" / "fake.py"
    code.write_text("X = 1\n")
    for name in (
        "pipm-freeze-v1.json",
        "m11-context-freeze.json",
        "m11-benchmark-protocol.md",
        "lebron-freeze-v2.json",
        "expected-impact-outer-addendum.md",
        "bpm-methodology.md",
        "bpm-rating-v4.json",
    ):
        (research / name).write_text(name)
    builds = {}
    for label in ("bpm", "pipm"):
        build = tmp_path / label
        build.mkdir()
        (build / "a.parquet").write_text(label)
        manifest = {
            "contract": rating.CONTRACT,
            "code_sha256": {},
            "git_commit": "c" * 40,
            "b_fit": 1.0,
            "b_fit_seasons": [2003, 2015],
            "arms": [],
            "outputs": {"a.parquet": v.sha256_file(build / "a.parquet")},
        }
        (build / "manifest.json").write_text(json.dumps(manifest))
        builds[label] = build
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "rating-cache.json").write_text("{}")
    (cache / "replay.duckdb").write_text("db")
    monkeypatch.setattr(v, "ROOT", root)
    monkeypatch.setattr(v, "RESEARCH", research)
    monkeypatch.setattr(v, "FREEZE", research / "bpm-freeze-v3.json")
    monkeypatch.setattr(v, "ROOTS", ("bil.fake",))
    args = (builds["bpm"], builds["pipm"], cache)
    v.FREEZE.write_text(json.dumps(v.record(*args)))

    def git(*a: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *a],
            cwd=root,
            check=True,
            capture_output=True,
        )

    git("init", "-q")
    git("add", ".")
    git("commit", "-qm", "freeze")
    assert len(v.check_freeze(*args)) == 64
    # A changed code file refuses.
    code.write_text("X = 2\n")
    with pytest.raises(ValueError, match="code_sha256"):
        v.check_freeze(*args)
    code.write_text("X = 1\n")
    # A new module in the import closure refuses.
    code.write_text("import bil.extra\nX = 1\n")
    (root / "src" / "bil" / "extra.py").write_text("")
    with pytest.raises(ValueError, match="code_sha256"):
        v.check_freeze(*args)
    code.write_text("X = 1\n")
    # A changed build manifest refuses.
    manifest = json.loads((builds["bpm"] / "manifest.json").read_text())
    manifest["b_fit"] = 2.0
    (builds["bpm"] / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="differs from the freeze record"):
        v.check_freeze(*args)
