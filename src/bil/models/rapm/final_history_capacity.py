"""Measure capacity on registered RAPM lineups with generated responses and priors."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.models.expected_impact import SpmFit
from bil.models.rapm.final_history_forecast import KEYS, MAX_SECONDS, fit_forecast
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistorySource
from bil.models.rapm.final_history_run import PROTOCOL, PROTOCOL_SHA256
from bil.models.rapm.final_history_selection import Specification
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol
from bil.models.spm import LinearPrior

SEED = 215


def measure_capacity(data: Path, output: Path, repo: Path = REPO_ROOT) -> str:
    """Probe both career weights on the largest registered design, with no archive outcomes.

    The response and prior are generated, so this measures fit resource use only. The
    exact-source incumbent replay and any archive fit's resource receipt are separate.
    """
    if output.exists():
        raise FileExistsError(output)
    if repo.resolve() != REPO_ROOT.resolve():
        raise ValueError("capacity receipts must identify the executing checkout")
    protocol = verify_protocol(repo / PROTOCOL, PROTOCOL_SHA256, repo)
    started = perf_counter()
    rng = np.random.default_rng(SEED)
    with TemporaryDirectory(prefix="bil-final-history-capacity-") as temporary:
        source = HistorySource(data, Path(temporary), repo)
        origins = source.registry["origins"]
        origin = max(origins, key=lambda name: int(origins[name]["career"]))
        archived = source.project_origin(origin)
        if any("model_points" in load.data for load in (*archived.training, archived.forecast)):
            raise ValueError("capacity projection must not contain archive outcomes")
        generated = tuple(
            replace(
                load,
                data={
                    **load.data,
                    "model_points": rng.integers(0, 4, len(load.data["game_id"])),
                },
            )
            for load in archived.training
        )
        rows, scored = replace(archived, training=generated).assemble()
        cutoff = archived.cutoff
        keys = {key: archived.forecast.data[key] for key in KEYS}
        del archived, generated

    empty = np.asarray([], dtype=np.float64)
    role = LinearPrior((), empty, empty, empty, 0.0)
    fit = SpmFit((role, role), "synthetic-capacity", f"synthetic@{cutoff - timedelta(days=1)}")
    # A split penalty exercises the solver path that makes a second weighted matrix.
    arms = {name: Specification(name, 8000, 16000) for name in ("CAREER-H365", "CAREER-H730")}
    forecast = fit_forecast(
        rows,
        cutoff,
        scored,
        keys,
        fit,
        (),
        (),
        arms,
        time_budget_seconds=MAX_SECONDS - (perf_counter() - started),
    )
    elapsed = perf_counter() - started
    if elapsed >= MAX_SECONDS:
        raise RuntimeError("capacity probe exceeded the registered runtime limit")
    receipt = {
        "evidence": "archive_design_with_synthetic_responses",
        "origin": origin,
        "cutoff": cutoff.isoformat(),
        "inputs_sha256": REGISTRATION_SHA256,
        "protocol": protocol,
        "seed": SEED,
        "training_rows": len(rows) - scored.size,
        "solver": forecast.solver,
        "seconds": elapsed,
        "peak_rss_mib": forecast.peak_rss_mib,
    }
    output.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with TemporaryDirectory(prefix=".final-history-capacity-", dir=output.parent) as temporary:
        stage = Path(temporary) / "capacity.json"
        stage.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        stage.chmod(0o600)
        output.hardlink_to(stage)
    return sha256_file(output)
