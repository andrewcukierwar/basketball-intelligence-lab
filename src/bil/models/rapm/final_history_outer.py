"""Fit and freeze the registered outer block forecasts from the pinned inner selection."""

from __future__ import annotations

import math
from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any

from bil.data.pilot_sources import write_json
from bil.models.rapm.final_history import WINDOWS
from bil.models.rapm.final_history_forecast import KEYS, MAX_SECONDS, fit_forecast, write_forecast
from bil.models.rapm.final_history_incumbent import OUTER_ORIGINS
from bil.models.rapm.final_history_inputs import REGISTRATION_SHA256, HistoryCohort, HistorySource
from bil.models.rapm.final_history_run import (
    MAX_FITS,
    PREFLIGHT_PINS,
    PROTOCOL,
    PROTOCOL_SHA256,
    load_priors,
)
from bil.models.rapm.final_history_selection import (
    FIXED_RIDGE,
    INNER_ORIGINS,
    Specification,
    inner_grid,
)
from bil.models.rapm.multiseason import REPO_ROOT, temporal_weights
from bil.models.rapm.targets import verify_protocol
from bil.models.spm_build import checked_file, read_json

COHORTS: tuple[HistoryCohort, ...] = ("primary", "regular_19_history", "conditional_16")
HYBRIDS = {
    "hybrid-O365-D730": ("hybrid-source-H365", "hybrid-source-H730"),
    "hybrid-O730-D365": ("hybrid-source-H730", "hybrid-source-H365"),
}


def _selection(
    selection_path: Path, digest: str
) -> tuple[dict[str, Specification], str, int, float]:
    record = read_json(checked_file(selection_path, digest))
    if (
        record["scorer_protocol"]["sha256"] != PROTOCOL_SHA256
        or record["registration_sha256"] != REGISTRATION_SHA256
        or tuple(block["origin"] for block in record["blocks"]) != INNER_ORIGINS
    ):
        raise ValueError("inner scorer receipt does not match the registered comparison")
    selected = {
        name: Specification(**values) for name, values in record["selection"]["by_window"].items()
    }
    career = record["selection"]["career_window"]
    fits = record["budget"]["fits_used"]
    elapsed = float(record["budget"]["seconds_used"])
    if (
        set(selected) != set(WINDOWS)
        or any(name != spec.window or spec not in inner_grid() for name, spec in selected.items())
        or career not in ("CAREER-H365", "CAREER-H730")
        or fits != 22 + len(inner_grid()) * len(INNER_ORIGINS)
        or not math.isfinite(elapsed)
        or not 0 < elapsed < MAX_SECONDS
    ):
        raise ValueError("invalid frozen tuning choices or resource use")
    return selected, career, fits, elapsed


def _primary(
    selected: Mapping[str, Specification], career: str, scale: float
) -> dict[str, Specification]:
    if not 0 < scale <= 1:
        raise ValueError("invalid W5 to career weight ratio")
    choice = selected[career]
    capped = choice.window.replace("CAREER", "W5")
    o, d = choice.offense_ridge, choice.defense_ridge
    return {
        "W2-fixed": Specification("W2", *FIXED_RIDGE),
        "W2-tuned": selected["W2"],
        **{name: selected[name] for name in WINDOWS if name != "W2"},
        "same-penalty-W5": Specification(capped, o, d),
        "scaled-W5": Specification(capped, o * scale, d * scale),
        "hybrid-source-H365": Specification("CAREER-H365", o, d),
        "hybrid-source-H730": Specification("CAREER-H730", o, d),
    }


def fit_outer_grid(
    data: Path, output: Path, selection_path: Path, selection_pin: str, repo: Path = REPO_ROOT
) -> str:
    """Freeze all forecasts without reading scored outcomes, then replay the opening block."""
    if output.exists():
        raise FileExistsError(output)
    if repo.resolve() != REPO_ROOT.resolve():
        raise ValueError("forecast receipts must identify the current executing checkout")
    protocol = verify_protocol(repo / PROTOCOL, PROTOCOL_SHA256, repo)
    selected, career, fits, charged = _selection(selection_path, selection_pin)
    started = perf_counter()
    entries: list[dict[str, str]] = []
    previous_pin: str | None = None
    first_receipt: dict[str, Any] | None = None

    with TemporaryDirectory(prefix="bil-final-history-outer-") as temporary:
        source = HistorySource(data, Path(temporary), repo)

        def one(name: str, cohort: HistoryCohort, path: Path, *, replay: bool = False) -> str:
            nonlocal fits, previous_pin
            if perf_counter() - started + charged >= MAX_SECONDS:
                raise RuntimeError("outer run exhausted the registered time budget")
            projected = source.load_origin(name, cohort)
            spm, previous, current, prior = load_priors(
                data, source.registry, projected.season, projected.cutoff
            )
            rows, scored = projected.assemble()
            cutoff = projected.cutoff
            keys = {key: projected.forecast.data[key] for key in KEYS}
            del projected
            if cohort == "primary":
                full = temporal_weights(rows.day, cutoff, WINDOWS[career]).sum()
                capped = temporal_weights(
                    rows.day, cutoff, WINDOWS[career.replace("CAREER", "W5")]
                ).sum()
                arms, hybrids = _primary(selected, career, float(capped / full)), HYBRIDS
            else:
                arms, hybrids = {"selected-career": selected[career]}, {}
            if fits + len(set(arms.values())) > MAX_FITS:
                raise RuntimeError("outer run exhausted the registered fit budget")
            result = fit_forecast(
                rows,
                cutoff,
                scored,
                keys,
                spm,
                previous,
                current,
                arms,
                time_budget_seconds=MAX_SECONDS - charged - (perf_counter() - started),
                hybrids=hybrids,
            )
            fits += len(result.solver)

            def budget() -> dict[str, Any]:
                elapsed = charged + perf_counter() - started
                if elapsed >= MAX_SECONDS:
                    raise RuntimeError("outer run exhausted the registered time budget")
                return {"budget": {"fits_used": fits, "seconds_used": elapsed}}

            digest = write_forecast(
                path,
                name,
                cutoff,
                result,
                {
                    "protocol": protocol,
                    "registration_sha256": REGISTRATION_SHA256,
                    "preflight": PREFLIGHT_PINS,
                    "selection_sha256": selection_pin,
                    "previous_outer_receipt_sha256": previous_pin,
                    "cohort": cohort,
                    "career": career,
                    "prior": prior,
                    "hybrids": hybrids,
                    "replay": replay,
                },
                finish=budget,
            )
            if not replay:
                previous_pin = digest
            return digest

        for name in OUTER_ORIGINS:
            for cohort in COHORTS:
                folder = output / name / cohort
                digest = one(name, cohort, folder)
                entries.append({"origin": name, "cohort": cohort, "receipt_sha256": digest})
                if first_receipt is None:
                    first_receipt = read_json(checked_file(folder / "receipt.json", digest))
        replay = output / "opening-replay"
        pin = one(OUTER_ORIGINS[0], "primary", replay, replay=True)
        after = read_json(checked_file(replay / "receipt.json", pin))
        assert first_receipt is not None
        if (
            first_receipt["predictions_sha256"] != after["predictions_sha256"]
            or first_receipt["ratings"] != after["ratings"]
        ):
            raise ValueError("outer opening replay differs from frozen predictions or coefficients")

    elapsed = charged + perf_counter() - started
    if elapsed >= MAX_SECONDS:
        raise RuntimeError("outer run exhausted the registered time budget")
    index = output / "index.json"
    write_json(
        index,
        {
            "schema_version": 1,
            "protocol": protocol,
            "registration_sha256": REGISTRATION_SHA256,
            "selection_sha256": selection_pin,
            "career": career,
            "forecasts": entries,
            "opening_replay_sha256": pin,
            "budget": {"fits_used": fits, "seconds_used": elapsed},
        },
    )
    index.chmod(0o600)
    return sha256(index.read_bytes()).hexdigest()
