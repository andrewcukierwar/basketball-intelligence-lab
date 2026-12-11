# December 11 M12 data audit remediation

Issues #483–#488 were reopened after the independent audit of PRs #495 and
#509. Work is on `codex/m12-data-audit-remediation`, based on main at
`e7a082a`. The numbers, limitations, and reproduction commands are in the
[corrected results](../research/m12-data-remediation.md). Aggregate evidence
and artifact hashes are saved locally in
`data/processed/m12-audit-remediation-evidence`.

- Added `player_bio` and verified metadata rejection without changing the
  installed collector. The December 4 gap is documented in the health audit.
- Revalidated all 19 split ledgers against the canonical streams. The
  credited-segment comparison isolated prior intercept and attempt-selection
  effects. The stable and playoff comparisons remain inconclusive.
- Rebuilt and rehashed all 19 PBP feature seasons. The corrected two- and
  three-point expected value, foul taxonomy, and historical training
  coverage recovered lift on the exposed development folds.
- Rebuilt the matchup ledger and aligned exposure windows. The playmaking
  arm cleared the three retrospective gates. Default promotion still
  needs independent evaluation evidence.
- Rebuilt lagged tracking from the pinned archives, including all available
  player families. The first remediation pass changed the 2020 cutoff but
  still assigned the prior class to 2020. The resumed reviewer reproduced
  this from the official draft and box archives. The final build decodes
  source season end year and verifies 44 eligible pandemic-class heights.
  The rookie-only comparisons remain inconclusive.
- Rebuilt the context ledger with historic venues, revised standings bounds,
  DST and trip logic, and separate late regular-season and neutral-only
  diagnostics. Coaching, historical coordinates, crowd restrictions and
  prospective evidence remain open.

Verification included repository-wide Ruff, formatting, mypy, and pytest,
plus focused regression tests and data replays. The independent reviewer
resumed under its original ID, verified the corrected vintages, event
taxonomy, baseline and cohort definitions against the pinned artifacts,
and flagged missing schedule-manifest provenance in the 2026 height
receipt. The final lagged-tracking release pins that input and rehashes
all outputs.

Moved 20 superseded staging directories (812 MiB) to
`/private/tmp/bil-m12-superseded-78wqoq0q` for recoverable cleanup.
The original published artifacts and corrected releases remain in
`data/processed`.
