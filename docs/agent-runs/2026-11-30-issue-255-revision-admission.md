# Agent run: #255 possession revision behavior, latency monitor, next-day admission draft

- **Date:** 2026-11-30
- **Status:** Awaiting review. Implementer run by a Claude Code subagent. No independent review has run yet.
- **Related issues:** #255; context #214, #167, #44, #55, ADR-0040, ADR-0041, ADR-0044, ADR-0047, ADR-0048 (PR #258)
- **Branch / commit / PR:** `claude/issue-255-revision-admission`, local only. Not pushed; no PR.

## Objective and authorized scope

The four acceptance criteria of #255:
1. Measure revision behavior from permitted, already-public version histories of exposed seasons.
2. Implement the approved metadata-only latency monitor, with a schedule proposal coordinated with the #55 job. Stage it but do not install it.
3. Draft a three-tier next-day admission registration, marked DRAFT — NOT REGISTERED.
4. Investigate the Bill Mill raw mirror's permitted use and its lineage limits.

**Constraints:**
- No NBA-host requests.
- About 80 bounded requests at most, each logged.
- Private data only in new `data/` directories of the main checkout.
- No edits to frozen protocols.
- No push, PR or GitHub edits.

## Work completed

- **`scripts/revision_behavior.py`** (new, offline). It compares:
  - consecutive Shufinskiy archive versions: append-only checks for V3 and liveData, and keyed shot-detail refetch diffs with age bins;
  - liveData edit lags by capture age;
  - Bill Mill raw bundles against the archive's V3, and against the later Bill Mill player logs;
  - archive liveData against Bentes `pbp`.
  - It reuses `direct_capture_crosswalk.py`.
- **`src/bil/latency_monitor.py`** (new, stdlib only).
  - 12 registered metadata targets.
  - `check_target` exposure guard: GET only for metadata documents, HEAD only for data partitions, and no NBA host.
  - Immutable hourly receipts. `capture` is idempotent, `report` is deterministic, and `targets` makes no request.
- **Staging (not run).** `scripts/launchd/com.basketball-intelligence-lab.latency-monitor.plist` (template) and `scripts/install_latency_monitor.sh`. The script stages a pinned runtime and prints the `launchctl` commands. It never loads the job.
- **Tests.** `tests/test_latency_monitor.py` has 22 tests and `tests/test_revision_behavior.py` has 8. All use synthetic fixtures.
- **Docs.**
  - `docs/research/possession-revision-behavior.md`: the report, the monitor, the schedule, the Bill Mill permitted-use section, and the request and data ledger.
  - `docs/research/next-day-admission-proposal.md`: the DRAFT.
  - A short section in `docs/refresh.md`.

## Key decisions and discoveries

- **The archive's V3 and liveData histories cannot show revisions (Documented, from `loading/utils.R`).** The loader skips per-game files it already has. All 3,908 regular-season pairs (V3 and liveData) and all 60 playoff V3 pairs were identical, as expected. **Shot detail** is refetched each update, so its history is real revision evidence.
- **Shot detail, 3,933 regular-season game pairs and 701,763 shots:**
  - 16 games and 30 shots changed. 21 shots were display-name changes only, 9 were substantive.
  - 0 score changes. 3 possession-relevant rows were added or removed.
  - Early instability: 4 of 52 pairs whose earlier capture was under 24 h old changed, against 0 of 2,529 after 30 days.
  - The latest substantive change fell between about 617 h and 975 h after the game.
- **liveData** edits stop at 2.04 h whatever the capture age. That includes 902 games captured a week or more later.
- **V3 and box.** 26 of 26 bundles equal the archive (13,262 actions), and 555 of 555 box appearances equal the later logs. In 22 games the two captures span about 1 h to 8 h–84 days after the game. The 95% upper bound on the change rate is about 14%, so the sample is small.
- **Bill Mill `meta.time` is Eastern wall-clock time despite its `Z` suffix (Inferred).** Read as UTC, it falls 2.8–4.7 h before the game ends, and the offset tracks DST. The analysis reads it as Eastern, and a unit test fixes that reading.
- **Archive liveData vs Bentes.** 60 of 555,376 non-substitution actions differ, in 27 games. No score field differs. The differences cannot be dated, because Bentes keeps no history.
- **The draft tiers.**
  - Tier 1 (`preliminary_versioned`): a capture at least 3 h after the last action plus R1–R4 and box reconciliation, at most T3. It is usable only after prospective validation V1: 300 or more games, 0 score changes and at most 1.0% possession changes.
  - Tier 2 (`reconciled`): every r4 §6 gate, with corroboration that postdates the capture. About D+1 13:00–17:00 UTC.
  - Tier 3 (`finalized`): a 45-day quiet horizon or a season-archive pin.
  - No gate is relaxed.
- **Bill Mill recommendation.**
  - Approve the current exposed-season research use.
  - Do not approve the mirror as a 2026–27 byte source until three things are in place:
    - a maintainer ruling on the IP-block routing;
    - publisher permission (the repository has no license);
    - a lineage rule under which C1 is not independent for mirror-sourced games.

## Verification performed

| Check | Actual result |
| --- | --- |
| `uv run pytest -q` | 734 passed, 3 skipped |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 438 files already formatted |
| `uv run mypy src` | Success, 91 files |
| `scripts/revision_behavior.py` on the manifest | `revision-report-r5.json`, SHA-256 `66d6a77d…ca3269` |
| One manual monitor capture, 2026-11-30 15Z | 12 of 12 targets returned 200; rerun returned `unchanged`; report SHA-256 `1d43e325…0484ea` |
| `plutil -lint` on the plist template; `bash -n` on the install script | OK. The install script was **not run** |
| Independent review | Not run. The lead arranges it |

## Requests and data

- **Requests: 73, none to NBA hosts.**
  - 11 to the GitHub API through `gh`.
  - 26 to raw.githubusercontent.com.
  - 24 to `basketball-data.billmill.org`: 23 exposed 2025–26 bundles and `robots.txt`, which returned 403.
  - 12 from the monitor capture.
  - The log is `data/raw/revision-behavior-2026-11-30/request-log.jsonl`. The monitor's receipt is its own log.
- **Data:** `data/raw/revision-behavior-2026-11-30/` (97 MB) and `data/raw/latency-monitor-255/` in the main checkout. Nothing under `data/` is committed.

## Blockers and remaining risks

- **V3 evidence is a 26-game sample.** Measuring content revisions prospectively needs a permitted repeated capture, which needs maintainer approval of a route under ADR-0048.
- **Archive times.** Tar member mtimes and commit times are unverified upper bounds on fetch time.
- **Bentes timing.** Neither the timing nor the cause of the Bentes differences can be resolved.

## Next actions

1. Independent review of the diff: monitor exposure guard, receipt immutability, report determinism, the measurement script, and the claims in the two docs.
2. **Lead.** After review, run `scripts/install_latency_monitor.sh --commit <reviewed SHA>` and load the job with the printed commands, if approved. Optionally copy the 15Z receipt into the runtime's `data/receipts/`.
3. **Maintainer.** Decide on the Bill Mill recommendation and the questions in §8 of the next-day proposal. Registration needs a frozen, reviewed version of the draft.
4. After 14 days, record the monitor report: C1 and C2 update hours and observation lags. Use it to firm up the tier-2 latency claim.
