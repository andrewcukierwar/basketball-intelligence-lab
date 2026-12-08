# Agent run: possession reconciliation for the published-BPM residual (#433)

- **Date:** 2026-12-08
- **Status:** Complete, pending review and merge
- **Related issues:** #433 (follow-up to #339, PR #432)
- **Branch / PR:** `claude/issue-433-bpm-possession-variant`; PR to follow

## Work completed

- `scripts/bpm_possession_variant.py` builds a private scratch rebuild of descriptive `bpm2`, using the frozen v4 SQL through `bil.models.bpm.rating` imports (the module is not edited).
  - The NBA `poss` columns are replaced by Basketball-Reference's per-game box estimate.
  - Player possessions are Poss × MP / (team MP/5).
  - Build: `data/processed/bpm-poss-variant-v1`, at `de050f2`, 23 seasons in about 6 s. Every player row received an estimate.
- `scripts/bpm_manual_audit.py`: the regressor x now uses the audited build's stint possessions. v4 output is byte-identical.
- `tests/test_bpm_possession_variant.py`: the estimator SQL, checked against a hand computation; preseason rows are ignored.
- `docs/research/bpm-possession-variant-audit-v1.json` (aggregates only) and the "Possession reconciliation (#433)" section in `bpm-validation.md`.

## Findings

- **Clean BPM agreement gets worse with B-Ref possessions:** MAE 0.37 → 0.45. B-Ref possessions are about 1.6% fewer (checked on 2016–17), so per-100 rates rise.
- **The difference becomes almost entirely the adjusted-points term:**
  - R² rises from 0.61 to 0.84 (BPM) and from 0.67 to 0.90 (OBPM).
  - BPM and OBPM imply the same ΔB, 0.066 (the S8 LeBron cell implies 0.073).
  - The residual falls to MAE 0.17, with 15% of rows above 0.3.
- **Conclusion:** after possession reconciliation, the falsification still fires, and the cause is Unknown 1 (B), not a formula defect. The ΔB is not adopted.
- **Not run:** a game-level-summed variant, which is out of scope in spec §1 and needs an amendment first.

## Verification

| Check | Result |
| --- | --- |
| `pytest -q` | 1425 passed, 4 skipped |
| `ruff check`, `ruff format --check`, `mypy src` | Pass |
| v4 audit re-run with the new regressor | Byte-identical to `bpm-manual-audit-v1.json` |
| Independent review | See PR |
