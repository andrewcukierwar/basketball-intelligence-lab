"""The replica's priors on made-up seasons (#1047)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("lightgbm")
pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_replica_prior as rp
import m15_stage2_spm as second

from bil.models import spm_1038 as sp

LAST = 2017


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Seasons whose offense follows the first box stat and rim shots, and whose defense tracking."""
    labels, out = tmp_path_factory.mktemp("labels"), tmp_path_factory.mktemp("out")
    rng = np.random.default_rng(0)
    players, n = 80, 6000
    o, d = rp.OFFENSE, rp.BOX + second.TRACK
    skill_o, skill_d = rng.normal(size=(players, o)), rng.normal(size=(players, d))
    attack, defend = 2 * skill_o[:, 0] + 1.5 * skill_o[:, -1], 2 * skill_d[:, 0] + 1.5 * skill_d[:, -1]  # fmt: skip
    for season in range(rp.FROM, LAST + 1):
        five, other = (np.argsort(rng.random((n, players)), 1)[:, :5] for _ in range(2))
        context = rng.normal(size=(n, sp.CONTEXT - 1))
        y = 110 + attack[five].sum(1) - defend[other].sum(1) + rng.normal(size=n) * 20
        w = np.ones(n)
        whole = sp.season_sums(context, np.column_stack([y] * 3), w, five, other, np.ones(n), np.arange(n))  # fmt: skip
        np.savez(labels / f"season-{season}.npz", players=whole.players, gram=whole.gram, right=whole.right)  # fmt: skip
        x = np.column_stack([np.ones(n), context, skill_o[five].sum(1), -skill_d[other].sum(1)])
        poss = np.full(players, 100.0)
        np.savez(out / f"season-{season}.npz", ids=np.arange(players), base=poss, offense=skill_o * 100, defense=skill_d * 100,
                 held=x.T @ x, right=x.T @ y, square=float(y @ y))  # fmt: skip
    return labels, out


def test_each_side_finds_its_own_stats(made: tuple[Path, Path]) -> None:
    bench = rp.Bench(*made, LAST)
    w = bench.columns(rp.Both(defense=rp.Side(blend=1.0)), LAST)
    offense, defense = w[: rp.OFFENSE, 0], w[rp.OFFENSE :, 1]
    assert set(np.argsort(-np.abs(offense))[:2]) == {0, rp.OFFENSE - 1}
    assert set(np.argsort(-np.abs(defense))[:2]) == {0, len(defense) - 1}
    assert not w[: rp.OFFENSE, 1].any() and not w[rp.OFFENSE :, 0].any()


def test_switches_leave_columns_out(made: tuple[Path, Path]) -> None:
    bench = rp.Bench(*made, LAST)
    w = bench.columns(rp.Both(defense=rp.Side(blend=0.0), rim=False), LAST)
    assert not w[rp.BOX : rp.OFFENSE, 0].any()
    assert not w[rp.OFFENSE + rp.BOX :, 1].any()
    # Tracking has two finished seasons only from 2015-16 on
    early = bench.columns(rp.Both(defense=rp.Side(blend=1.0)), rp.TRACKED + 1)
    assert not early[rp.OFFENSE + rp.BOX :, 1].any()


def test_a_season_never_sees_itself(made: tuple[Path, Path], tmp_path: Path) -> None:
    labels, out = made
    for f in out.glob("season-*.npz"):
        z = dict(np.load(f))
        if f.stem == f"season-{LAST}":
            z["right"], z["offense"] = z["right"] * 3, z["offense"][::-1]
        np.savez(tmp_path / f.name, **z)
    a, b, c = rp.Bench(labels, out, LAST), rp.Bench(labels, tmp_path, LAST), rp.Both()
    np.testing.assert_array_equal(a.columns(c, LAST), b.columns(c, LAST))
    np.testing.assert_array_equal(a.beta(c, LAST), b.beta(c, LAST))
    assert a.loss(c, (LAST,)) != b.loss(c, (LAST,))


def test_settings_survive_the_file(tmp_path: Path) -> None:
    c = rp.Both(rp.Side(window=8), rp.Side(mix=(0.5, 0.25, 0.25), blend=0.75), rim=False)
    said = {"near EPM": {"setting": rp.asdict(c)}}
    (tmp_path / "search.json").write_text(json.dumps(said))
    assert rp.setting(tmp_path, "near EPM") == c


def test_features_keep_the_order_of_stage_two() -> None:
    attack, defend = rp.columns(rp.s2.columns(2)[1].max() + 1 + rp.RIM)
    assert len(attack) == rp.OFFENSE and len(defend) == rp.BOX + second.TRACK
    assert not set(attack[-rp.RIM :]) & set(defend)


def test_a_search_can_go_on_from_the_edge_of_an_earlier_one() -> None:
    g = rp.reaching(rp.GRIDS[0], 250.0)
    assert g.values[:3] == (250.0, 500.0, 1000.0) and g.below == (125.0,)
    assert rp.reaching(rp.GRIDS[1], 10.0).values[-2:] == (3.0, 10.0)
    assert rp.reaching(rp.GRIDS[1], 0.03) == rp.GRIDS[1]
