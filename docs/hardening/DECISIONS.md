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
