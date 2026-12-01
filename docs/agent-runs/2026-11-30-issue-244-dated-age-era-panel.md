# Dated age and era features for #244

The reviewed preparation run verified the #217 age ledger and seven frozen box seasons, built 726,405 player origins and 21,658 league opportunity records, and pinned both Parquets in a private manifest. The published method explains the rookie-history proxy, missing ID handling and chosen exposed dates. [Feature scope, coverage and receipt hashes](../research/skill-age-era-panel.md)

The first run stopped when the older #30 loader enforced its training boundary on 2023–24. The rerun used the already pinned #36 outer loader for the two exposed modern seasons. A second attempt found that DuckDB reserves the SQL field name `window`. The correction names the field `history_window` and tests the whole Parquet export. Both fixes cleared focused independent review before the final build.

Run `bil.models.skill_age_panel.build_age_era_panel(data, new_output)` from the clean execution commit recorded in the report. The output must be a new private directory. Validation independently checked both hashes, unique keys, age null status and strict prior league dates. The same-day and future poisoning, age ledger and export tests passed in the 32-test focused suite. #243 can use the pinned panel to register the paired next-game age and league-era comparison.
