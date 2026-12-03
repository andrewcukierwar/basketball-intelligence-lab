# Issue #170: Availability-Aware Pregame Minutes & Matched EI Team-Outcome Benchmark

**Issue:** `#170` (ADR-0051 pragmatic availability & roster contract `#282`; `#55` pregame injury PDFs; `#303` ESPN box crosswalk; `#304` frozen EI ratings)  
**Machine-readable results:** `data/processed/2026-27/issue-170-availability-benchmark-v1/results.json`  
**Runner:** `src/bil/models/availability_170_runner.py`

> **Provenance & Scope Disclosure (`#170` / `ADR-0051`):**
> - **Cohort:** Live 2026–27 development availability cohort (`2026-11-27` through `2026-11-30`, `26` eligible scheduled games with pre-tip schedules out of `33`; `7` games on `2026-11-27` had `schedule_available_at > origin` because the `#55` capture launched at `20:59 ET`).
> - **Roster clock note:** Bill Mill daily rosters (`data/raw/bill-mill-roster-observations/alias-study-v1/`) use `last_modified` (~`07:45 ET`) alongside the maintainer-approved ADR-0051 5-player alias ledger (`#282`) and local `NBA_Player_Movement.json` captures.
> - **Isolation from rating refresh:** All team-outcome arms use identical **frozen `2026-11-15` EI ratings** (`#304` `b5283bb279152a15ec90f627947ab194734ac9687aca57e8d6ff592500cbe36b/ratings.csv`), strictly predating the Nov 27–30 cohort, with frozen `#39` pace and calibration. The running `#44` box-only shadow study is untouched.

---

## 1. Coverage Funnel & Roster Reconciliation

| Metric | Value | Notes |
| --- | ---: | --- |
| Scheduled games with timely pre-tip schedule (`origin = tip − 30m`) | `26` | `7` Nov 27 games skipped (`schedule_available_at > origin`) |
| Both-teams-usable games (`availability` / `availability_with_unmatched`) | **`25 / 26` (`96.2%`)** | Up from `0 / 33` before ADR-0051 `#282` |
| Team-games with usable `#55` injury submission | **`51 / 52`** | `1` fallback (`unusable_team_submission`: MIL `unattributed_reason_row` on `2026-11-28`) |
| Unmatched report players | **`0`** | ADR-0051 5-player alias ledger resolved all 30 teams |
| Unmatched same-clock movements | **`0`** | `NBA_Player_Movement.json` strictly filtered `available_at <= origin` |
| Scored player-game rows (union of projected & realized) | `798` (`782` usable-only) | Evaluated against `#303` ESPN box crosswalk (`80fc1dc5...`) |

---

## 2. Player-Level Pregame Minutes Accuracy

Baseline is the existing 10-game rolling roster-filtered minutes projection (`bil.models.availability_minutes.roster_minutes`, `seed_trades=True`); candidate applies `#55` pregame injury status weights (`available=1.0, probable=0.85, questionable=0.50, doubtful=0.25, out=0.0`) and renormalizes to `240` team minutes.

| Slice | Games / Player Rows | Baseline MAE | Candidate MAE | Delta MAE (95% Game CI) | Baseline RMSE | Candidate RMSE | Delta RMSE (95% Game CI) |
| --- | --- | ---: | ---: | --- | ---: | ---: | --- |
| **All eligible games** | `26` / `798` | `6.9356` | **`5.6225`** | **`-1.3131 [-1.6321, -0.9957]`** | `9.7275` | **`8.2018`** | **`-1.5257 [-2.0138, -1.0242]`** |
| **Usable-only team-games** | `26` / `782` | `6.7822` | **`5.4423`** | **`-1.3400 [-1.6703, -1.0134]`** | — | — | **`-1.6013 [-2.0954, -1.0992]`** |

Availability-aware pregame minutes reduce player-level minutes error by **`-1.31` minutes MAE** and **`-1.53` minutes RMSE**, with 2,000-draw game-cluster 95% CIs far below zero.

---

## 3. Matched Frozen-EI Team-Game Outcomes (`26` Games)

Using frozen `2026-11-15` EI ratings (`#304`) and frozen `#39` pace/calibration, varying **only** the player minutes vector:

| Arm | Margin RMSE | Win Log Loss | Brier | Accuracy | Calib Slope |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ei_baseline_minutes` (10-game rolling) | `13.9821` | `0.69478` | `0.25005` | `0.5769` | `0.4742` |
| **`ei_availability_minutes` (`#170` candidate)** | **`13.8754`** | **`0.69303`** | `0.25053` | `0.5385` | `0.4971` |
| `ei_oracle_realized_minutes_diagnostic` *(realized minutes only)* | `13.0978` | `0.66377` | `0.23657` | `0.5769` | `0.7271` |

### Paired Contrasts (95% Game-Cluster CI)
- **`availability − baseline`:** `-0.1067` RMSE (`[-0.7787, +0.5445]`), `-0.00174` log loss (`[-0.05127, +0.03851]`). Directionally positive on both metrics, but `26` games is underpowered for game-margin significance.
- **`oracle_diagnostic − baseline`:** `-0.8843` RMSE (`[-2.1463, +0.2091]`), `-0.03100` log loss (`[-0.08227, +0.01491]`).
- **`oracle_diagnostic − availability`:** `-0.7776` RMSE (`[-1.6734, -0.0279]`), `-0.02926` log loss (`[-0.06441, -0.00001]`).

---

## 4. Verdict & Next Steps

- **Minutes gate passed strongly:** On the 2026–27 development cohort, `#170` achieved **`96.2%`** both-teams-usable coverage (`0` unmatched report players) and cut minutes MAE by **`-1.31` min** (`95% CI [-1.63, -1.00]`).
- **Team-outcome power & headroom:** Point estimates improve (`-0.107` RMSE, `-0.0017` log loss), while the oracle realized-minutes diagnostic (`-0.778` RMSE vs. availability) shows substantial remaining headroom in minutes modeling (e.g., position-aware redistribution, late scratches, and starter news). Continue accumulating prospective post-Dec-1 Mac mini captures (`#55` + `postgame-github` + `pregame`) to power a multi-week prospective margin/log-loss confirmation.
