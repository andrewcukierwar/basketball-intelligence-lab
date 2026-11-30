"""Reproduce the archived, unfiltered #36 possession forecast anchors."""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from bil.data.pilot_sources import sha256_file
from bil.models.rapm.final_history_forecast import KEYS, MAX_SECONDS, fit_forecast
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistorySource
from bil.models.rapm.final_history_replay import verify_possession_replay
from bil.models.rapm.final_history_run import PROTOCOL, PROTOCOL_SHA256, load_priors
from bil.models.rapm.final_history_selection import FIXED_RIDGE, Specification
from bil.models.rapm.multiseason import REPO_ROOT
from bil.models.rapm.targets import verify_protocol

OUTER_ORIGINS = tuple(
    f"{season}-{block}" for season in (2023, 2024) for block in ("R1", "R2", "R3", "R4", "P")
)


def replay_incumbent_possessions(data: Path, output: Path, repo: Path = REPO_ROOT) -> str:
    """Recompute W2 with earlier inputs and compare only to the archived predictions."""
    if output.exists():
        raise FileExistsError(output)
    if repo.resolve() != REPO_ROOT.resolve():
        raise ValueError("replay receipts must identify the executing checkout")
    protocol = verify_protocol(repo / PROTOCOL, PROTOCOL_SHA256, repo)
    started = perf_counter()
    receipts = []
    peak_rss_mib = 0.0
    with TemporaryDirectory(prefix="bil-final-history-incumbent-") as temporary:
        source = HistorySource(data, Path(temporary), repo)
        for name in OUTER_ORIGINS:
            if perf_counter() - started >= MAX_SECONDS:
                raise RuntimeError("incumbent replay exceeded the registered runtime limit")
            origin = source.load_origin(name, "incumbent")
            cutoff = origin.cutoff
            spm, previous, current, _ = load_priors(data, source.registry, origin.season, cutoff)
            rows, scored = origin.assemble()
            keys = {key: origin.forecast.data[key] for key in KEYS}
            del origin
            remaining = MAX_SECONDS - (perf_counter() - started)
            if remaining <= 0:
                raise RuntimeError("incumbent replay exceeded the registered runtime limit")
            forecast = fit_forecast(
                rows,
                cutoff,
                scored,
                keys,
                spm,
                previous,
                current,
                {"ei": Specification("W2", *FIXED_RIDGE)},
                time_budget_seconds=remaining,
            )
            anchor = verify_possession_replay(
                data, name, {**forecast.keys, "ei": forecast.predictions["ei"]}
            )
            receipts.append(
                {
                    **anchor,
                    "cutoff": cutoff.isoformat(),
                    "snapshot_id": forecast.ratings["ei"].snapshot_id,
                    "w2_context": forecast.w2_context,
                    "solver": forecast.solver[0],
                }
            )
            peak_rss_mib = max(peak_rss_mib, forecast.peak_rss_mib)
            del rows, scored, forecast
    elapsed = perf_counter() - started
    if elapsed >= MAX_SECONDS:
        raise RuntimeError("incumbent replay exceeded the registered runtime limit")
    result = {
        "evidence": "archived_incumbent_possession_prediction_replay",
        "protocol": protocol,
        "inputs_sha256": REGISTRATION_SHA256,
        "anchors": receipts,
        "seconds": elapsed,
        "peak_rss_mib": peak_rss_mib,
    }
    output.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with TemporaryDirectory(prefix=".final-history-incumbent-", dir=output.parent) as temporary:
        stage = Path(temporary) / "incumbent-possession-replay.json"
        stage.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        stage.chmod(0o600)
        output.hardlink_to(stage)
    return sha256_file(output)
