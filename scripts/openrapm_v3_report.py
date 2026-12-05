"""Render the OpenRAPM v3 validation report from its pinned JSON receipts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def _sequence(values: Any, digits: int = 3) -> str:
    return " → ".join(f"{value:,.{digits}f}" for value in values)


def _interval(interval: Any) -> str:
    return ", ".join(f"{value:+.3f}" for value in interval)


def render(research: Path) -> str:
    development = _read(research / "openrapm-development-v3-results.json")
    editions = [
        _read(research / name)
        for name in (
            "openrapm-validation-results.json",
            "openrapm-validation-v2-results.json",
            "openrapm-validation-v3-results.json",
        )
    ]
    agreement = [
        _read(research / name)
        for name in (
            "openrapm-agreement.json",
            "openrapm-agreement-v2.json",
            "openrapm-agreement-v3.json",
        )
    ]
    v3 = editions[-1]
    health = v3["health"]
    lines = [
        "# OpenRAPM v3 validation",
        "",
        "This historical ADR-0051 replay uses `game_date < cutoff`. Gold 2023–25 was previously inspected and its archive was captured November 23, 2026. Silver 2025–26 was development-exposed and its archive was captured November 28, 2026. [Archive receipts](openrapm-coverage.json) · [v3 freeze](openrapm-freeze-v3.json)",
        "",
        "## Pre-2023 development gate",
        "",
        "The paired control uses the same v3 fit with opening-day carry only. The candidate also carries unplayed players and limits reliance on a player's first few possessions. The inactive carry tapers from day 14 to half strength by day 45. Observed-player ratings and league scoring levels matched the same-fit control exactly from day 45 onward.",
        "",
        "| Season | Days 1–14 possessions | Control MSE | v2 MSE | v3 MSE | Day 45+ control / v2 / v3 MSE | Day 45+ v3 minus v2 (95% CI) | Max sparse first-week total |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for year, row in development["seasons"].items():
        early = row["mse"]
        late = row["day_45_plus_openrapm_mse"]
        maximum = max(d["maximum_absolute_total"] for d in row["first_week_health"].values())
        paired = row["day_45_plus_against_v2"]
        lines.append(
            f"| {year} | {row['possessions']:,} | {early['control']['openrapm']:,.3f} | {early['v2']['openrapm']:,.3f} | "
            f"{early['candidate']['openrapm']:,.3f} | {' / '.join(f'{late[k]:,.3f}' for k in ('control', 'v2', 'candidate'))} | "
            f"{paired['delta']:+.3f} ({_interval(paired['ci95_game'])}) | {maximum:.3f} |"
        )
    lines += [
        "",
        "| Season | Matched player IDs | First post-opening box SD, control → v3 | Prior RAPM SD, control → v3 | Day 2 / Day 3 observed box SD ratio |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for year, row in development["seasons"].items():
        d = row["first_post_opening"]
        ratio = row["box_sd_day2_to_day3"]
        lines.append(
            f"| {year} | {d['matched_players']} | {_sequence((d['raw_box_sd'], d['candidate_observed_box_sd']))} | "
            f"{_sequence((d['raw_prior_rapm_sd'], d['candidate_observed_prior_rapm_sd']))} | "
            f"{format(ratio, '.3f') if ratio is not None else '—'} |"
        )
    lines += [
        "",
        "[Development metrics](openrapm-development-v3-results.json)",
        "",
        "## Matched outer forecasts",
        "",
        "| Cohort | Possessions / games | Margin games | Possession MSE v1 → v2 → v3 | Margin RMSE v1 → v2 → v3 | Win log loss v1 → v2 → v3 |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    cohorts = (("Gold", "outer_gold_2023_25"), ("Silver", "silver_2025_26"))
    for name, key in cohorts:
        arms = [item["periods"][key] for item in editions]
        p, g = arms[-1]["possessions"], arms[-1]["games"]
        lines.append(
            f"| {name} | {p['rows']:,} / {p['games']:,} | {g['rows']:,} | "
            f"{_sequence(o['possessions']['mse']['openrapm'] for o in arms)} | "
            f"{_sequence(o['games']['arms']['openrapm']['margin_rmse'] for o in arms)} | "
            f"{_sequence((o['games']['arms']['openrapm']['log_loss'] for o in arms), 5)} |"
        )
    lines += [
        "",
        "Ablations compare full OpenRAPM with the paired arm that omits the named component. Negative values favor the full arm.",
        "",
        "| Cohort | Component | Possession MSE delta v1 → v2 → v3 | Margin RMSE delta v1 → v2 → v3 | v3 game-clustered 95% possession CI | v3 game-clustered 95% margin CI |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for name, key in cohorts:
        arms = [item["periods"][key] for item in editions]
        for title, arm in (("Box Adj", "prior_shrink"), ("Shrinkage", "prior_adj")):
            p = [o["possessions"]["openrapm_minus"][arm] for o in arms]
            g = [o["games"]["openrapm_minus"][arm] for o in arms]
            lines.append(
                f"| {name} | {title} | {_sequence(o['delta'] for o in p)} | "
                f"{_sequence(o['rmse_delta'] for o in g)} | {_interval(p[-1]['ci95_game'])} | {_interval(g[-1]['rmse_ci95_game'])} |"
            )
    adj = [v3["periods"][key] for _, key in cohorts]
    won = all(
        cohort["possessions"]["openrapm_minus"]["prior_shrink"]["delta"] < 0
        and cohort["games"]["openrapm_minus"]["prior_shrink"]["rmse_delta"] < 0
        for cohort in adj
    )
    lines += [
        "",
        (
            "Box Adj lowered both forecast errors in both cohorts on the point estimates."
            if won
            else "Box Adj did not lower both forecast errors in both cohorts. The frozen ablation records the remaining limitation."
        ),
        "The full result includes confidence intervals and forward diagnostics. DARKO and EI include pre-possession context terms in their native possession predictions. [Matched results](openrapm-validation-v3-results.json) · [Shared context issue](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/376)",
        "",
        "## Published agreement",
        "",
        "Pearson correlations compare BIL descriptive ratings with the published ratings by Nathan Walker. The v1 offense and defense correlations were recomputed from its frozen descriptive artifacts against the same published file.",
        "",
        "| Season | Offense v1 → v2 → v3 | Defense v1 → v2 → v3 | Total v1 → v2 → v3 |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year in ("2024", "2025", "2026"):
        values = [item["seasons"][year] for item in agreement]
        v1 = agreement[-1]["v1_legacy_component_supplement"][year]
        components = (v1, *(value["components"] for value in values[1:]))
        lines.append(
            f"| {year} | {_sequence(a['off']['pearson'] for a in components)} | "
            f"{_sequence(a['def']['pearson'] for a in components)} | "
            f"{_sequence(a['pearson'] for a in values)} |"
        )
    lines += [
        "",
        "Defense by BIL exposure provides a matched-player check on the Silver agreement drop. Counts of matching target hustle files show whether the completed-season overlay was available.",
        "",
        "| Season | Defense r below 1,000 possessions (players) | Defense r at least 1,000 possessions (players) | Target hustle files |",
        "| --- | ---: | ---: | ---: |",
    ]
    for year, item in agreement[-1]["outer_defense_by_exposure"].items():
        low, high = (
            item[key]
            for key in ("below_1000_defensive_possessions", "at_least_1000_defensive_possessions")
        )
        lines.append(
            f"| {year} | {low['pearson']:.3f} ({low['players']}) | {high['pearson']:.3f} ({high['players']}) | {len(item['target_hustle_assets'])} |"
        )
    lines += [
        "",
        "The exposure and feed checks are descriptive. They do not establish which source or model difference caused the Silver gap. [Agreement metrics and slopes](openrapm-agreement-v3.json)",
        "",
        "## Artifact health",
        "",
        "| Check | Result |",
        "| --- | ---: |",
        f"| Registered shot seasons | {len(health['shots'])} |",
        f"| Recovered stable three-point distances | {sum(r['recovered'] for r in health['shots'].values()):,} |",
        f"| Maximum missing three-point fraction | {max(r['missing'] / r['attempts'] for r in health['shots'].values()):.3%} |",
        f"| Active warm-up / line / adjusted donors | {' / '.join(str(len(health['active'][kind])) for kind in ('warmup', 'line', 'donor'))} |",
        f"| Quarantined stage receipts | {len(health['rejected'])} |",
        f"| Smallest adjusted scale among active mature donors | {min(min(r['scale']['adj']) for y, r in health['active']['donor'].items() if int(y) >= 2016):.3f} |",
        f"| Largest low-exposure first-week total across all as-of seasons | {max(p['low_exposure_maximum'] for p in health['partitions'].values() if p['low_exposure_maximum'] is not None):.3f} |",
        f"| Verified partitions | {len(health['partitions'])} |",
        f"| Verified ratings rows | {sum(p['rows'] for p in health['partitions'].values()):,} |",
        f"| Maximum team-credit residual | {max(p['credit_residual'] for p in health['partitions'].values()):.3g} |",
        "",
        "The upstream spread-held projection controls within-team width. Exact team totals are reapplied for traded players. The upstream booster parameters are pinned. BIL's shorter archive and the pinned defensive minimum leaf size limit defensive prior calibration. The health receipt records the actual donor box and adjusted scales and the pooled anchors for every rating partition.",
        "",
        "| Forward pair | Prior-season zero-exposure carry rows excluded |",
        "| --- | ---: |",
    ]
    for pair, row in v3["yoy"].items():
        lines.append(f"| {pair.replace('_to_', ' → ')} | {row['excluded_carryover']['previous']} |")
    lines += [
        "",
        "The checksum-indexed local package is at `data/processed/openrapm/v3`. Its health report verifies exact opening carries and strict played-date chronology.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--research", type=Path, default=Path("docs/research"))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    path = args.research / "openrapm-validation-v3.md"
    generated = render(args.research)
    if args.check:
        if path.read_text() != generated:
            raise SystemExit("OpenRAPM v3 Markdown differs from the machine-readable receipts")
    else:
        path.write_text(generated)


if __name__ == "__main__":
    main()
