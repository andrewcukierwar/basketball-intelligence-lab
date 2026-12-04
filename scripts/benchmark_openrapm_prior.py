"""Compare BIL's season ridge and trade-aware conservation against the source pin."""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.sparse import csr_matrix

from bil.models.openrapm import UPSTREAM_REVISION
from bil.models.openrapm.development import _source
from bil.models.openrapm.reallocation import hold_team_totals
from bil.models.openrapm.season_ridge import fit_season_ridge


def benchmark(upstream: Path) -> dict[str, float | str]:
    modules = _source(upstream)
    pd = modules["pandas"]
    prior_rapm = importlib.import_module("openrapm.prior_rapm")
    box_adj = importlib.import_module("openrapm.second_prior")
    rng = np.random.default_rng(343)
    n = 22
    rows = 400
    players = np.zeros((rows, n * 2))
    for lineup in players:
        lineup[rng.choice(n, 5, replace=False)] = 1
        lineup[n + rng.choice(n, 5, replace=False)] = 1
    matrix = csr_matrix(players)
    context = np.column_stack((np.ones(rows), rng.normal(size=(rows, 3))))
    weights = rng.uniform(0.5, 13, rows)
    points = rng.normal(115.0, 30, rows)
    ids = np.arange(n) + 100
    priors = rng.normal(size=n * 2)
    results: dict[str, float | str] = {"upstream_revision": UPSTREAM_REVISION}
    cases = (
        ("standard", context, priors),
        ("shifted", context, priors + np.repeat([100.0, -50.0], n)),
        ("aliased", np.column_stack((context, context[:, -1])), priors),
    )
    for case, trial_context, trial_prior in cases:
        design = SimpleNamespace(
            spec=SimpleNamespace(
                n_players=n,
                context_names=range(trial_context.shape[1]),
                players=pd.DataFrame({"player_id": ids}),
            ),
            X=csr_matrix(np.column_stack((players, trial_context, np.arange(rows)))),
            rows=pd.DataFrame({"poss": weights}),
            y=points,
            w=weights,
        )
        for label, held in (("free_scales", None), ("held_scales", (0.81, 1.07))):
            upstream_fit = prior_rapm.fit(
                design,
                dict(zip(ids, trial_prior[:n], strict=True)),
                dict(zip(ids, trial_prior[n:], strict=True)),
                scale=held,
            )
            bil_fit = fit_season_ridge(
                matrix, trial_context, points, weights, trial_prior, held_scales=held
            )
            upstream_players = np.concatenate(
                [upstream_fit.ratings[c].to_numpy() for c in ("offense", "defense")]
            )
            results[f"{case}_{label}_ratings_max_abs"] = float(
                np.max(np.abs(upstream_players - bil_fit.ratings))
            )
            upstream_y = (
                matrix @ upstream_players
                + trial_context @ upstream_fit.unpenalised[: trial_context.shape[1]]
            )
            bil_y = (
                matrix[:, :n] @ bil_fit.positive_good[:n]
                - matrix[:, n:] @ bil_fit.positive_good[n:]
                + trial_context @ bil_fit.context
            )
            results[f"{case}_{label}_predictions_max_abs"] = float(
                np.max(np.abs(upstream_y - bil_y))
            )

    exposure = np.array([[900.0, 200, 400, 0, 0], [0, 800, 0, 200, 900]])
    players_ids = np.arange(1, 6)
    t, p = np.nonzero(exposure)
    team_poss = pd.DataFrame({"team": t, "player_id": players_ids[p], "poss": exposure[t, p]})
    anchor = rng.normal(size=5)
    line = rng.normal(size=5)
    expected = box_adj.hold_team_totals(
        pd.Series(line, index=players_ids), pd.Series(anchor, index=players_ids), team_poss
    )
    conserved = hold_team_totals(line, anchor, exposure)
    results["reallocation_max_abs"] = float(np.max(np.abs(conserved - expected.to_numpy())))
    results["team_anchor_max_abs"] = float(np.max(np.abs(exposure @ conserved - exposure @ anchor)))
    if max(v for v in results.values() if isinstance(v, float)) > 1e-8:
        raise ValueError(f"OpenRAPM parity failed: {results}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    result = benchmark(parser.parse_args().upstream)
    print(json.dumps(result, indent=2))
