# 2026-12-23: Explore page with charts and SQL in the browser (#890)

- **Objective.** Let readers make their own tables and charts from the site's numbers, without a database server or a hosted language model.
- **Done.** `bil.site.explore` writes seven documented flat tables with each edition. `/explore` has a builder, a SQL editor on DuckDB-WASM, six starting views, links that hold the whole view, and a button that copies the schema for an outside assistant.
- **Decisions.** The builder does not load DuckDB: 30,000 rows need no database, and most readers skip the 35 MB. Tables go in as CSV because DuckDB's JSON and Parquet readers are extensions that it would download. The stable 1.32.0 is pinned (the `latest` tag is a development build).
- **Found while testing.** `INSTALL httpfs` passes a read-only transaction, so the editor also accepts only statements that ask something. Two quick runs shared one transaction, so queries now wait for each other.
- **Found in review.** Result columns called `id` were overwritten, a stalled download blocked later queries, and hindsight could be read without its notice by building the table name. All fixed and tested. Numbers no longer offer "contains", because JavaScript and DuckDB write them differently.
- **Limits.** Links open the newest edition and not the one they were made from. In the first 30 days of a season "Young risers" has no 30-day change to show.
