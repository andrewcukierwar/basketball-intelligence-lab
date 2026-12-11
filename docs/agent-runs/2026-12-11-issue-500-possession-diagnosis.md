# Accepted-game possession diagnosis for #500

Branch `codex/issue-500-possession-diagnosis` starts from `4621f0b`.
The [report](../research/2017-18-unresolved-possession-diagnosis.md) records
the pinned inputs, diagnostic and negative verdict.

The read-only script reproduces 542 unresolved rows of 207,199 in the
2017–18 #490 build and compares the clock and ownership signatures with an
exposed 2018–19 build. The owner-only screen clears local checks on one
target unresolved row and zero reference rows. A Bentes event corroborates
that one owner change, but the evidence leaves the surrounding possession
boundaries unresolved. The specific clock and order flags cover 159 of the
542 rows. Silver requires improvement on both the coverage and unresolved
gates. Future full-interval repair needs a new witness and registration.

Ruff lint and formatting passed. The diagnostic ran on both pinned builds,
and the existing #490 target build passed its 26 pilot accounting checks.
The local report receipt is `/tmp/bil-500-diagnosis-r2.json`. No parser or
production model changes are included.
