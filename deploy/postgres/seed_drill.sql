-- Minimal synthetic rows for the nightly restore drill (NOT real data).
-- Idempotent enough for a fresh migrated database in CI.
INSERT INTO documents (title, tenant_id)
VALUES ('Drill A', 'benchmark'), ('Drill B', 'benchmark');

INSERT INTO document_versions (document_id, version_no, content_hash, valid_from, tenant_id, status)
SELECT id, 1, encode(sha256(title::bytea), 'hex'), DATE '2024-01-01', 'benchmark', 'vigente'
FROM documents WHERE title IN ('Drill A', 'Drill B');

INSERT INTO chunks (version_id, section, position, text, tenant_id)
SELECT id, 's', 1, 'texto do drill de restauro', 'benchmark'
FROM document_versions;
