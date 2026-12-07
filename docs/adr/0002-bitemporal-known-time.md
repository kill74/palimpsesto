# ADR 0002 — Bitemporal model: valid time + knowledge time

- **Status:** accepted (autonomous run, 2026-12-07)
- **Context:** Palimpsesto stored only *valid time* (`valid_from`/`valid_to`) and `ingested_at`. Superseding a version **closed `valid_to` in place**, destroying what the system previously believed. Users need "what did the system know on date T?" (`known_at`), distinct from "what was true on date T?" (`as_of`).

## Axes
- **Valid time** `[valid_from, valid_to)`: when a rule is true in the world. `valid_to = NULL` = open.
- **Knowledge time** `[known_from, known_to)`: when this row was the system's belief. `known_to = NULL` = current belief. Named `known_from`/`known_to` (interval), exposed as the `known_as_of` query parameter (the "known_at" concept). No duplicate `known_at` column exists in the schema.

Both bounds are half-open `[lower, upper)`, timezone-aware UTC. `known_from` defaults to `now()`; backfilled from `ingested_at`.

## Decision
1. Additive columns `known_from TIMESTAMPTZ NOT NULL DEFAULT now()`, `known_to TIMESTAMPTZ NULL` on `document_versions` (migration `006`), with `CHECK (known_to IS NULL OR known_to > known_from)` and `CHECK (valid_to IS NULL OR valid_to > valid_from)`.
2. Backfill `known_from = ingested_at`; `known_to = ` the successor version's `ingested_at` for every non-latest version of a document (only the latest row stays current belief).
3. Partial exclusion constraint on **current belief** rows, so a document can never have two simultaneously-believed overlapping valid intervals:
   `EXCLUDE USING gist (tenant_id WITH =, document_id WITH =, daterange(valid_from, valid_to, '[)') WITH &&) WHERE (known_to IS NULL)` (needs `btree_gist`, provisioned in `docker-init.sql` as `pgvector` is).
4. **Write path:** superseding sets the previous row's `known_to = now()` in the same transaction (knowledge close) while keeping today's `valid_to` close. A concurrent loser hits the exclusion constraint and gets a deterministic retryable `VersionConflictError` (never a silent violation).
5. **Read path:** `known_as_of` filter `known_from <= T AND (known_to IS NULL OR T < known_to)` in temporal retrieval; `as_of` and `known_as_of` are independent. Default `known_as_of = now` reproduces today's results exactly.
6. **Historical valid-time reconstruction:** because `valid_to` is still closed in place, a query at past `T` uses the effective upper bound `CASE WHEN known_to IS NULL OR known_to > T THEN NULL ELSE valid_to END` (at `T` the row was still open). This is exact for auto-closed rows; an *explicit* `valid_to` given at creation and later superseded is reconstructed as open for `T` before the supersede (documented limitation).

## Options considered
- Full immutable-fact store with derived current view (XTDB/Datomic style): correct but rewrites the whole temporal core; rejected as too large/risky for this run.
- Close-and-reinsert every row (duplicate chunks per correction): O(n²) storage growth; rejected.
- Additive knowledge-time layer + reconstruction (chosen): reversible, backward compatible, preserves existing `as_of` semantics.

## Failure modes / rollback
- `btree_gist` missing → migration fails loudly; `docker-init.sql` creates it.
- Overlapping current rows in old data → backfill leaves one current row per document, so none.
- Rollback: `alembic downgrade -1` drops the columns/constraint; the app defaults to `known_as_of=now` and works unchanged.

## Test plan
Migration up→down→up on seeded data; backward-compat (same `as_of` results with `known_as_of=now`); no information from the future for `known_at=T`; re-query a past `T` after a correction returns the same answer; exclusion constraint rejects overlaps; boundary semantics; two-tenant isolation + RLS; 422 for future/naive `known_as_of`.
