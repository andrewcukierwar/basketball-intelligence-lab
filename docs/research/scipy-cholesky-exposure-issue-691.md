# #691 — scipy `cho_*` exposure on frozen LEBRON replays (Experimental)

**Claim labels:** replay outcomes are *Experimental* (measured here); freeze-pin
facts are *Documented* in `docs/research/lebron-freeze-v2.json` and the
`lebron-rapm-v3` build manifest.

## Question

`src/bil/models/lebron/rapm.py` (the `Normal.factor`/`Normal.solve` solver,
lines 294/315) calls `scipy.linalg.cho_factor`/`cho_solve`. With the local
macOS venv, those functions reportedly corrupt the heap on large SPD matrices
(#683 review; a 3600² stress test crashed 8/8 times, and a 150k-row ridge
returned silently wrong fits). `rapm.py` is freeze-pinned, so it cannot be
edited in place. Does a local replay of the frozen LEBRON build reproduce its
pinned outputs — under the native scipy path, and under a numpy-Cholesky
replacement?

## Frozen target (Documented)

- Freeze record: `docs/research/lebron-freeze-v2.json` (`lebron-validation-issue-392-v2`).
  Its `code_sha256` for `bil/models/lebron/rapm.py` is
  `c62d1d2ead6ff51f03dc106143ef00891bf7134da1c1835a2a1fc29ebda36bfb`, which
  matches the current file in this checkout exactly.
- Build: `data/processed/lebron-rapm-v3`, manifest SHA-256
  `c8f7217241b3d032d61d1d4d762bf3bf994e3d7a6361bfbcbe1f962eb2f44dbb`
  (the pin cited by `bil/models/lebron/validation.py:RAPM_MANIFEST_SHA256`).
  Pinned `descriptive.parquet` SHA-256
  `555bb14f8caf44f35077d3405ac0d3fcfe9f6a560a55cf872d8447180a4a29f0`
  (verified against the manifest at replay time).
- Selection alphas taken from the pinned manifest: classic 3000, 2026 3000.

## Environment (Documented, measured at replay)

- Python 3.14.3, macOS 27.0.1 arm64, numpy 2.5.5, scipy 1.18.1
  (`scipy.show_config()`: BLAS/LAPACK = Accelerate extraframeworks).
- 2 BLAS threads (`OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2 MKL_NUM_THREADS=2`),
  heavy-run slot held, peak RSS ≤ 4.2 GiB (limit 6 GiB).

## Method (Experimental design)

The full `lebron-rapm-v3` build (selection + descriptive + 19 as-of seasons)
took ~75 minutes originally and was not replayed whole. Instead the
**descriptive phase** was replayed in full: `rapm.load_rows` +
`rapm.load_priors` (both verify their input pins internally; 23 digests
recorded), then `rapm.descriptive(rows, priors, alphas)` for all 19 seasons
(2004–2025) and both configurations, with the pinned alphas. This phase
exercises `Normal.factor`/`cho_solve` 38 times (19 seasons × classic-season
and 2026-decay windows); active-column counts reached **2859** (a
2859×2859 SPD gram). Replay values were compared with the pinned
`descriptive.parquet` keyed by (season, player_id): 9,565 rows, 363,470
float cells across 38 float columns — both unrounded, and after the build's
own 8-decimal rounding (`rapm._arrays`).

Two runs, identical except for the solver path:

1. **Native:** current venv scipy, unmodified `rapm.py`.
2. **Numpy-patch:** a wrapper-only `sitecustomize` under `/tmp` (not in
   `src/`) replacing `scipy.linalg.cho_factor`/`cho_solve`/`cholesky` with
   `numpy.linalg.cholesky` + `scipy.linalg.solve_triangular`, honouring
   scipy's triangle semantics (with `lower=False`, scipy reads the upper
   triangle, so the symmetrised matrix handed to numpy is built from the
   upper triangle). The patch was smoke-tested on synthetic SPD systems
   against a direct-solve reference (residuals ≤ 2e-14 at n=2000) before use;
   the smoke test caught and fixed a solve-order bug in the first draft.

Outputs (exclusive-create, outside the repo):
`/Volumes/Mini SSD/bil-m12v2-out/691/native/` and `…/691/numpy-patch/`
(each `result.json` + `replay_rounded.npz`).

## Results (Experimental)

| | Native scipy | Numpy-patch |
| --- | --- | --- |
| Load (4,038,031 rows) | 4.5 s | 3.9 s |
| Descriptive (38 factor calls) | 18.9 s | 19.4 s |
| Peak RSS | 3.96 GiB | 4.14 GiB |
| Keys match pinned | yes (9,565 rows) | yes |
| Max \|Δ\| unrounded vs pinned | 5.0000004e-09 | 5.0000004e-09 |
| Max \|Δ\| after 8dp rounding | 0.0 | 0.0 |
| Mismatched cells after rounding | **0 / 363,470** | **0 / 363,470** |
| Bit-identical after rounding | **yes** | **yes** |

Notes:

- The worst unrounded column in both runs is a prior pass-through column
  (`classic_prior_off`, 5.0000004e-09 — exactly the pinned file's 8dp
  rounding quantum); the worst solver-affected column is `2026_C_off`
  (4.99997e-09). Possession-count columns match exactly (Δ=0).
- The two runs' rounded arrays are identical for all 40 columns. Unrounded
  native-vs-patch differences were not saved directly; bounded by the
  triangle inequality through the pinned file at ≤ 1e-8.
- No crash and no silently-wrong values were observed at gram sizes up to
  2859² on this machine/scipy build — in either path.

## Interpretation (honest bounds)

- **Does the local scipy path reproduce the pins?** For this replay — the
  full frozen descriptive build, the largest grams LEBRON's descriptive
  phase forms — **yes, bit-for-bit after the build's rounding**, under
  scipy 1.18.1/Accelerate on this Mac. The numpy path reproduces them too.
- **What this does not show:** it cannot retroactively certify every past
  local run (different scipy versions or array layouts may have behaved
  differently), it does not replay the selection phase or the as-of builds
  (same solver, smaller windows; alphas were taken from the pinned manifest,
  not re-selected), and it does not contradict the #683 evidence at 3600² —
  the corruption appears size/layout-dependent, above the 2859² exercised
  here. CI on Linux (Python 3.12; `scipy>=1.15,<2`) remains the reference
  environment and is unaffected either way.

## Recommendation

**No rebind.** The replay shows no mismatch, so there is no evidence basis
for changing the freeze-pinned solver. `rapm.py` is left byte-identical.

Preventing new exposure is handled by the additive guard test
`tests/test_no_scipy_cholesky_in_new_modules.py`: an alias-aware AST scan of
every `src/**/*.py` for `scipy.linalg.{cho_factor, cho_solve, cholesky,
cho_solve_banded, cholesky_banded}` (imports, from-imports/aliases, star
imports, attribute and bare-name uses, `getattr` forms, literal
`importlib.import_module("scipy.linalg")`/`__import__` forms including
bound aliases, and simple module-/function-level assignment aliases),
failing on any occurrence outside an exact per-(file, name) allowlist whose
only entry is
`src/bil/models/lebron/rapm.py` (`cho_factor`, `cho_solve`;
"freeze-pinned; see #691"). The test also fails if an allowlisted file stops
using a listed name, so the list cannot rot. `numpy.linalg.cholesky` remains
allowed. Residual limitation (also stated in the test docstring): fully
dynamic or computed names are not caught — e.g. attribute/module strings
built at runtime (`"cho_" + "factor"`, f-strings, variables holding computed
strings), `exec`/`eval`, `__dict__` lookups, tuple-unpacking aliases, and
names bound via parameters, `with` blocks, or loops; only literal forms are
detected. The scan found exactly one current offender file (`rapm.py`); all
other `cholesky` hits in `src/` are `numpy.linalg.cholesky` or unrelated
names/comments.

If a future replay *does* mismatch, the maintainer's options (neither
implemented here) are: (1) a version-pinned replay environment (pinned
scipy/numpy/Python, preferably the CI Linux image) for all local LEBRON
replays; or (2) an ADR-governed rebind replacing `cho_factor`/`cho_solve` in
`rapm.py` with the numpy path above, under a new freeze record — the
ADR-0074-style mechanical-rebind route. Until such a mismatch is observed,
option (0) — keep the freeze, keep the guard test — is the proportionate
choice.
