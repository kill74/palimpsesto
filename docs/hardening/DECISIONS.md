# DECISIONS (mini-ADRs for the autonomous run)

Format: context · options · choice · why · how to reverse · date.

_(first entry added with P1)_

## OCR engine and SharePoint assumption (2026-12-07)
- **Context:** P6 asks for OCR (opt-in) and SharePoint v2. No tesseract/poppler in this environment; no live SharePoint tenant.
- **Options:** (a) wire OCR into chunking with a DB `text_source` column; (b) opt-in OCR module + fake-engine tests, mark real OCR NOT VERIFIED; SharePoint connector + mocked Graph tests.
- **Choice:** (b). `[ocr]` extra + `Dockerfile.ocr`; `connectors/graph.py` + `sharepoint.py` with an allow-listed Graph client, delta sync, idempotency and a RLS sync-state table (migration 008).
- **Why:** reversible, verifiable where possible, no fabricated OCR accuracy or live-tenant claims.
- **Reverse:** drop `ingest/ocr.py` + extra; drop connector + migration 008.
- **Assumption to confirm:** SharePoint uses Graph delta sync + drive-item version history (documented in `sharepoint.py` and `HUMAN_TODO`).

## P7 folded into run/06 (2026-12-07)
- **Context:** P7 docs commits were made on run/06 before cutting run/07; the branch was pushed, so rewriting it would need a force-push (forbidden).
- **Choice:** keep run/06 as P6+P7 and record it; create no run/07. No later branch builds on a wrong base.
- **Reverse:** merge sequence handles run/06 as one PR; nothing depends on the split.

## Extended ruff rule set not adopted (2026-12-07, S1)
- **Context:** the scan ran `--select B,S,C4,PERF,SIM,RET,ASYNC,TRY,RUF,DTZ,PIE,G,LOG,PLE,PLW,ARG`; 269 hits.
- **Options:** enable permanently in CI, or fix the meaningful codes and keep the project's configured set.
- **Choice:** keep the configured set; fix B904/ASYNC240/PLW2901/S101/RUF059/RUF021. Many hits are rules the project already ignores on purpose (TRY003, B008, DTZ011, G004) or non-issues (S311 non-crypto jitter).
- **Why:** enabling a noisy set would train people to ignore lint. **Reverse:** add the selects to `[tool.ruff.lint]`.

## Readiness pages and matrix are generated from sources (2026-12-08, E0)
- **Context:** `PRODUCTION_READINESS.md`, `docs/PRODUCTION_READINESS.md`, `READINESS_MATRIX.md` and `HUMAN_TODO.md` were hand-maintained and stale (known_at/N-M/retention were done but still listed as open).
- **Options:** keep hand-editing; or render everything from `gates.yaml` + `READINESS_MATRIX.yaml` + a recorded gate status.
- **Choice:** `scripts/readiness.py --record` runs the gates and stores statuses (bound to the git tree hash) in `docs/hardening/gate_status.yaml`; `--write` renders both readiness pages from that record without re-running. `gen_readiness_matrix.py` renders the matrix (owner column) and `gen_human_todo.py` renders the human todo. `make docs-check` fails on drift.
- **Why:** docs cannot silently go stale and no status is invented. **Reverse:** delete the generators and restore hand-written files.
- **Note:** `make readiness` = record + write + regenerate matrix/todo.

## Verifiers never PASS by default (2026-12-08, §5)
- **Context:** 10 gates need a human/external input; they must become one-command verifiers.
- **Choice:** `scripts/verify_gate.py <gate>` with the contract PASS=0 only after a real check, FAIL=1 on a wrong/unreachable target, NOT_VERIFIED=3 (listing the exact missing inputs) when the input is absent. LLM annotator ids are refused for B8/kappa.
- **Why:** a missing input must never look like success. **Reverse:** remove the script + Makefile targets.

## Mutation testing parked again (2026-12-08, E4)
- **Context:** `mutmut` 3.10 is installed (Python 3.15.2, pytest 9.2.0). A scoped config (`source_paths=["src/palimpsesto/temporal/classify.py"]`, `pytest_add_cli_args_test_selection=["tests/test_classify.py"]`, `max_children=4`) generated mutants, but stats collection aborts with `BadTestExecutionCommandsException` (pytest exit 4) although the exact pytest command passes when run by hand in `mutants/`; mutmut runs pytest in-process twice, which pytest 9 does not tolerate.
- **Options:** pin an older pytest in a separate venv for mutmut; try cosmic-ray; park.
- **Choice:** park with the exact repro; no mutation score is claimed. **Reverse:** install mutmut + pytest<9 in a dedicated venv and rerun.

## Mutation testing unparked with cosmic-ray (2026-12-08, E4)
- **Context:** mutmut 3.10 aborts its stats run (pytest exit 4) with pytest 9 and also with pytest 8.4.2 in a dedicated venv; the exact pytest command passes by hand. The brief's fallback is cosmic-ray.
- **Choice:** cosmic-ray 8.9, scoped to `temporal/classify.py` with `tests/test_classify.py` (`mutation.toml`). Real baseline: 271 mutants, 156 killed = **57.56%**. After 12 targeted boundary tests: 178 killed = **65.68%**. `make mutation` runs it and enforces a floor of 65 (`scripts/mutation_score.py`).
- **Why:** a measured score with a ratchet, not an estimate. **Not** 80% yet: ~44 survivors are equivalent mutants (`|` in postponed annotations), the rest need more tests.
- **Reverse:** delete `mutation.toml`, `scripts/mutation_score.py`, the Make target and the extra tests.

## Mutation ratchet raised to 71 (2026-12-08, E4 follow-up)
- **Context:** after the first 12 targeted tests the score was 65.68%; 49 non-BitOr survivors remained.
- **Choice:** 13 more behaviour-level tests (NLI mirror/unavailable, change_kind boundaries, signature list equality/order, entity-token scanning, number words, modality flip) → 194 killed / 77 survived = **71.59%**. `make mutation` floor is now **71**.
- **Why:** each test pins a real branch; the score is measured, never estimated. **Still short of 80%**; ~44 survivors are equivalent annotation-union mutants.
- **Reverse:** lower the floor and drop the tests.

## Mutation ratchet raised to 74 (2026-12-08, E4 round 2)
- **Context:** 71.59% after round 1; survivors concentrated in value-vs-identity comparisons, list directions and entity scanning.
- **Choice:** 8 more tests (unavailable status never reformulada, contradiction under `<=`, labels/scores kept, descending numbers, modality both directions, value equality, extractor order, multi-space entities) → **201 killed / 70 survived = 74.17%**. Floor now **74**.
- **Why not 80%:** the remaining survivors are mostly equivalent mutants (annotation unions) or mutations of code whose outcome is identical (defensive branches). No test is written just to kill a mutant.
- **Reverse:** lower the floor and drop the tests.

## Annotation-only mutants are excluded by a mechanical proof (2026-12-09, E4)
- **Context:** 44 of 62 surviving cosmic-ray mutants are `|` -> other operators inside `str | None` annotations. With `from __future__ import annotations` they are inert at runtime; `mutmut`'s `type_check_command` route is unavailable because this run uses cosmic-ray.
- **Rule (fixed before recomputing):** exclude a survivor only when its mutated span is fully contained in a type-annotation AST node (`arg.annotation`, `returns`, `AnnAssign.annotation`). Anything else stays in the denominator.
- **Proof:** `scripts/annotation_mutants.py` reads the session SQLite, parses the module AST and prints each exclusion with its enclosing annotation node; output committed at `docs/hardening/mutation_annotation_proof.json`. Result: 209 killed, 62 survived, 44 excluded, adjusted 209/227 = **92.07%** (raw 77.12%).
- **Why:** a rule with a proof is auditable; hand-picking survivors is not. **Reverse:** delete the script/proof and lower the mutation floor.

## Coverage ratchet raised to 90 with branch measurement (2026-12-09, E4)
- **Context:** branch coverage was 85.18% (measured ad hoc with `--cov-branch`); the gate only enforced line coverage 85.
- **Choice:** add more tests (CLI, data lifecycle, auth/JWKS failures, session edges, routes, retrieval backends, temporal/contradiction edges) -> **94.06% branch coverage**; enable `branch = true` and `fail_under = 90` in `pyproject.toml`; CI unit step now `--cov-branch --cov-fail-under=90`.
- **Why:** the target is branch coverage, so the gate must measure branches; a ratchet at the achieved value prevents regression. **Reverse:** revert the config and drop the tests.
