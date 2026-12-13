# ADR 0003 — `known_as_of` on temporal reads (diff, contradictions, supersedes) + document timeline

- **Status:** accepted (swarm run, 2026-12-13)
- **Context:** ADR-0002 made version rows bitemporal (`[valid_from, valid_to)` ×
  `[known_from, known_to)`) and wired `known_as_of` into temporal *retrieval*
  (search/ask). The other temporal reads — version diff, the contradiction
  review queue, and supersedes suggestions — still resolved purely by
  current rows, so "what did the system believe on date T?" could not be
  answered consistently outside search. This ADR extends the same
  knowledge-time parameter to those reads and adds a read-only timeline
  projection, with deliberately conservative (additive, legacy-compatible)
  semantics.

## Decision

`known_as_of` is an optional knowledge-time instant (timezone-aware UTC,
never in the future; naive → 422 `known_as_of must be timezone-aware (UTC)`,
future → 422 `known_as_of must not be in the future` — identical validation
to `routes/search.py` and `schemas._validate_known_as_of`).

1. **Omitted (`None`) = legacy behavior, unchanged.** No knowledge-time
   condition is added anywhere. This is *not* "now": the omitted form does
   not filter by the belief interval at all.
2. **Supplied = belief-scoped**, per read:
   - `GET /diff` and `POST /diff` (`DiffRequest.known_as_of`): *both*
     version-number resolutions add
     `known_from <= T AND (known_to IS NULL OR T < known_to)`. If either
     version was not believed at `T`, the existing
     404 `Version not found` is returned (a not-yet-known or
     already-superseded belief is indistinguishable from an absent version).
   - `GET /contradictions` (list only): adds `created_at <= T` — the page
     shows rows *detected* by `T`. (Detection time is the only
     knowledge-time signal a contradiction row carries.)
   - `GET /supersedes/suggestions`: the analyzer still detects candidates
     over current chunk texts, then the route post-filters: a pair is kept
     only if *both* candidate version rows (`supersedes_id` = older,
     `superseded_by_id` = newer) were believed at `T`. Candidate rows are
     loaded with one `id IN (...)` select; rows that cannot be loaded
     (missing/out-of-tenant) drop the pair.
3. **Timeline:** `GET /documents/{document_id}/timeline` (reader) returns
   `TimelineResponse{document_id, title, versions[]}` with every version
   row ordered by `version_no`, carrying `version_id, version_no, status,
   valid_from, valid_to, known_from, known_to, supersedes_id, content_hash`
   verbatim. Unlike the version list, it existence-checks the document:
   absent in the caller's tenant → 404 `Document not found`.

## Inherited approximations (explicitly *not* fixed here)

- **Omitted `known_as_of` = legacy diff resolution.** With `None`, `/diff`
  resolves by `(document_id, version_no)` alone, ignoring the knowledge
  interval entirely — e.g. it can diff a version whose belief was already
  closed by a successor. Callers who want belief semantics must supply
  `known_as_of` explicitly; direct (non-HTTP) callers of the route
  functions rely on the same `None` default.
- **`revogada` status filtering is current-state.** Retrieval excludes
  `status = 'revogada'` based on the row's *current* status column, not a
  knowledge-time reconstruction of status at `T`. A version revoked after
  `T` is therefore already excluded from a `known_as_of=T` search, and one
  reactivated after `T` reappears. None of the reads in this ADR
  reconstruct historical status; the timeline likewise reports the current
  `status` value alongside the intervals.
- **Contradiction review state is current-state.** The `known_as_of` list
  filter bounds detection time (`created_at`) only; `status`,
  `reviewed_by/at`, and the `as_of` (valid-date) filter still reflect the
  row as it stands today, not as it stood at `T`.
- **Supersedes detection is current-text heuristic + post-filter.** Chunk
  texts and similarity are computed over today's rows; only the
  both-believed-at-`T` post-filter is knowledge-scoped. It answers "which
  of today's suggested pairs were already believed at `T`?", not "what
  would the detector have proposed at `T`?".
- **Boundary semantics are half-open everywhere:** believed at `T` iff
  `known_from <= T < known_to` (open when `known_to IS NULL`); detected
  iff `created_at <= T` (inclusive, since `created_at` is an instant
  detection happened *at*).

## Options considered

- Default `known_as_of = now` on these reads (as search does): rejected —
  it would silently change legacy diff/list behavior (e.g. diffing a
  superseded version would start 404ing) and break direct CLI callers.
  Omitted-means-legacy keeps every existing call shape valid.
- Filtering supersedes candidates *inside* the analyzer: rejected for this
  change — detection stays a pure current-text heuristic and the route owns
  the belief post-filter, unit-testable as a pure helper.
- A separate `GET /documents/{id}/versions` timeline flag: rejected — the
  list endpoint has pagination/no-existence-check semantics that a timeline
  (complete, ordered, existence-checked) should not inherit.

## Consequences

- Positive: "what did we believe/detect at T?" is answerable on diff, the
  contradiction queue, and supersedes suggestions under one validated
  parameter; the timeline exposes both axes for audit/UI rendering.
- Negative/limitations: the approximations above; belief-scoped diff
  requires overlapping knowledge intervals to succeed (a version closed by
  its successor cannot be diffed against anything `as known at` a later T);
  CLI/direct call sites should pass `known_as_of=None` explicitly to keep
  the legacy meaning obvious.

## Test plan

Real-SQLite-session direct route calls: diff resolution (believed vs
not-yet vs already-closed boundary instants, legacy `None`), contradiction
`created_at` filter (before/at/after detection), supersedes post-filter
(both-believed kept; either-side-not-believed and missing-row dropped,
pure-helper unit tests for each drop reason), 422 for naive/future
`known_as_of` on every new surface, timeline ordering/fields and missing
document 404, RBAC registry coverage via `tests/test_rbac.py`.
