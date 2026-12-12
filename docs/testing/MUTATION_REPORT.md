# Mutation testing report — `temporal/classify.py`

Date: 2026-12-12 · Harness: `make mutation` (cosmic-ray 8.9.0,
`mutation.toml` scope: `src/palimpsesto/temporal/classify.py`,
test command `pytest -q -x tests/test_classify.py`, timeout 20 s/mutant).

## Results

| Run | Killed | Survived | Score | Floor |
|---|---|---|---|---|
| Baseline (branch base) | 220 | 113 | **66.07%** | 77% |
| After hardening tests | 260 | 73 | **78.08%** | 77% |

## What was added (`tests/test_classify.py`)

- `TestCanonicalNumber`: 25 exact-form cases (signed zero, leading
  zeros, PT/EN thousands, unpadded ISO/DMY dates, invalid tokens,
  `.5`/`5.` fallthroughs) — kills sign/slice/comparison mutants that
  change results and the `InvalidOperation` handler mutant.
- `_nfc`/NFD normalization test (kills the `not isascii` mutant).
- Negation-count differences in both directions; whole-word keyword
  boundary (`inúteis` must not fire `úteis`).
- Both-`None` classify/change_kind; equal-but-distinct strings.
- Kind grading: modality-only flip, entity-only flip, plain
  rewording — pinning `semantic_risk` vs `modified` per signal.

## Remaining 73 survivors — all equivalent mutants

No excluded files, no weakened configuration. Classification:

- **44 signature-annotation mutants** (`str | None` → `str + None`, …):
  annotations are unevaluated strings under
  `from __future__ import annotations`; no runtime test can kill them.
- **3 `group(0) → group(1)`**: each regex wraps its alternation in a
  single capturing group, so group 1 always equals the whole match.
- **5 cache mutants** (`maxsize ±1`, decorator removal): cache size is
  not observable in behaviour.
- **1 alternation-order mutant** (number-word sort direction):
  word-boundary anchors make match order irrelevant here.
- **~20 by-construction equivalences**: the `_canonical_number` fast
  paths are pure optimizations over the Decimal fallback (verified
  equivalent by fuzzing during the perf wave), the negation-length
  check is subsumed by the following sorted-list equality check, and
  the both-`None` branches are subsumed by the downstream
  `"" == ""` normalization.

If the floor is ever raised, the honest lever is excluding
annotation-only operators in cosmic-ray config with this justification
recorded — not deleting tests or narrowing the module scope.
