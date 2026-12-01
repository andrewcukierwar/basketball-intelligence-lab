# Next-game age and era Skills inner fit for #243

The [comparison protocol](../research/skill-age-era-protocol.md) freezes the five forecast arms, two inner seasons, two outer seasons, missing-feature fallback, and paired advancement rules. The #148 bundle parent hashes match the #244 panel sources for all four seasons.

The independently reviewed clean commit `0431c97961eeb537f5624e1a68ecb4328b96cf41` ran the 2021–22 and 2022–23 regular-season fit. The incremental day, game and possession clocks matched the archived snapshot method on the first, middle and last regular-season dates in each season at relative tolerance `1e-10` and absolute tolerance `1e-12`. The fit used 630,340 statistic-opportunities across 13 statistics and froze 52 correction fits. Every coefficient was finite and within the registered bounds. Seven focused pytest tests, Ruff lint and format, and mypy passed.

The private `data/processed/skill-age-era/issue-243-v1/inner.json` receipt has SHA-256 `e038556c8dbc68bca7108cbb802d257b91bd589772a7e225aed37c9d09554cea`. The protocol hash is `34068c1ce4e254be6aa5f6de192cbbca0e48e83101eb189eeae781f9905d4fe4`. The inner command calls `skill_age_era_fit.fit_inner(data, output, protocol_pin)` on a clean executing checkout.

The outer forecast freezer must preserve the original baseline when a player-date is absent from the panel and apply individual fallbacks when only the age or league feature is missing. The 2023–24 and 2024–25 target outcomes remain unopened for this experiment. The outer forecast freeze, independently reviewed scorer, and advancement decision are still pending.

## Completed outer run

The subsequent reviewed forecast runner froze 414 days and repeated baseline parity at six outer dates. The independent scorer first checked both outer seasons' exact target keys and dates and only then measured losses. The initial score review found that targets were being validated a season at a time inside measurement and that the receipt lacked the decision gates. The score-only correction validates both seasons before losses and emits all registered gates. The focused re-review approved that correction before real scoring.

The era adjustment passed direction and interval checks but failed the practical gain floor. All five contrasts failed to advance. Keep frozen Skills. The final score and forecast-index hashes, archive counts, intervals and limits are recorded in the [outer results](../research/skill-age-era-results.md).
