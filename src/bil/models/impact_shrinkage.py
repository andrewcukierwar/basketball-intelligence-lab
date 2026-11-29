"""Post-fit interventions for the #218 Expected Impact development experiment."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np
from numpy.typing import NDArray

from bil.models.expected_impact import WINDOW, FloatArray, Prepared, cold_prior
from bil.models.rapm.multiseason import Analysis, PlayerFit

SHRINK_BELOW = 1_000
SHRINK_FACTOR = 0.5
PEER_EXPOSURE_LIMIT = 250
MIN_PEERS_PER_ROLE = 20


@dataclass(frozen=True)
class ColdReplacement:
    """Adjusted possession priors and the same cold values for an as-of ratings export."""

    prepared: Prepared
    prior: FloatArray
    peer_counts: tuple[int, int]
    treated_players: NDArray[np.bool_]  # design order, absent from the as-of roster

    @property
    def supported(self) -> bool:
        return min(self.peer_counts) >= MIN_PEERS_PER_ROLE

    def treated_slots(self, analysis: Analysis, scored: NDArray[np.int64]) -> NDArray[np.int64]:
        """Report the number of treated offense and defense slots in each forecast."""
        players = np.asarray(analysis.design.player_ids, dtype=np.int64)
        offense = np.searchsorted(players, analysis.rows.offense[scored])
        defense = np.searchsorted(players, analysis.rows.defense[scored])
        return np.column_stack(
            (
                self.treated_players[offense].sum(axis=1),
                self.treated_players[defense].sum(axis=1),
            )
        )


@dataclass(frozen=True)
class ShrinkageArms:
    """The two interventions from one incumbent fit, with unweighted per-role counts."""

    role_exposure: FloatArray  # rows follow the sparse design, offense then defense columns
    low_exposure: PlayerFit
    cold: ColdReplacement


def _shrink_deviations(
    analysis: Analysis, prepared: Prepared, fit: PlayerFit, role_exposure: FloatArray
) -> PlayerFit:
    eligible = (role_exposure > 0) & (role_exposure < SHRINK_BELOW)
    effects = np.where(eligible.T.ravel(), fit.effects * SHRINK_FACTOR, fit.effects)
    if np.array_equal(effects, fit.effects):
        return fit
    index = prepared.index
    residual = analysis.rows.y[index] - analysis.rows.context[index] @ prepared.gamma
    residual -= prepared.offset[index] + analysis.design.players[index] @ effects
    intercept = float(np.average(residual, weights=prepared.weights))
    return replace(fit, intercept=intercept, effects=effects)


def _replace_cold_prior(
    analysis: Analysis, prepared: Prepared, role_exposure: FloatArray
) -> ColdReplacement:
    size = analysis.design.size
    has_box = prepared.box_history[:size]
    peers = has_box[:, None] & (role_exposure > 0) & (role_exposure < PEER_EXPOSURE_LIMIT)
    peer_counts = (int(peers[:, 0].sum()), int(peers[:, 1].sum()))
    if min(peer_counts) < MIN_PEERS_PER_ROLE:
        return ColdReplacement(
            prepared, cold_prior(prepared.spm), peer_counts, np.zeros(size, dtype=np.bool_)
        )

    prior = np.asarray([prepared.priors[:size, role][peers[:, role]].mean() for role in (0, 1)])
    treated_players = ~has_box & ~role_exposure.any(axis=1)
    priors = prepared.priors.copy()
    delta = np.zeros((size, 2), dtype=np.float64)
    indices = np.flatnonzero(treated_players)
    delta[indices] = prior - priors[indices]
    priors[indices] = prior
    offset = prepared.offset + analysis.design.players @ delta.T.ravel()
    return ColdReplacement(
        replace(prepared, priors=priors, offset=offset), prior, peer_counts, treated_players
    )


def shrinkage_arms(analysis: Analysis, prepared: Prepared, incumbent: PlayerFit) -> ShrinkageArms:
    """Build separate candidates from the incumbent and its verified W2 cutoff inputs.

    Reuse the returned low-exposure fit with the incumbent preparation. For the cold
    arm use its adjusted preparation with the incumbent fit, and pass its explicit
    pair as ``cold`` to ``as_of_ratings`` when exporting.
    """
    index, weights = analysis.window(prepared.cutoff, WINDOW)
    size = analysis.design.size
    if (
        not index.size
        or not np.array_equal(prepared.index, index)
        or not np.array_equal(prepared.weights, weights)
        or not np.array_equal(prepared.player_ids[:size], analysis.design.player_ids)
    ):
        raise ValueError("shrinkage needs prepared inputs from the same W2 cutoff and design")
    role_exposure = np.asarray(analysis.design.on_court[index].sum(axis=0)).reshape(2, size).T
    if not np.array_equal(role_exposure.sum(axis=1), incumbent.exposure):
        raise ValueError("incumbent exposure does not match the prepared W2 window")
    return ShrinkageArms(
        role_exposure,
        _shrink_deviations(analysis, prepared, incumbent, role_exposure),
        _replace_cold_prior(analysis, prepared, role_exposure),
    )
