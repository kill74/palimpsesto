"""Ingest the fetched corpus through Palimpsesto's normal pipeline (DA1.4).

Uses `IngestionPipeline` (parsing, hashing, chunking, embeddings, version
status, tenancy) — **no direct DB inserts**. Dedicated tenant `benchmark`.
"""

from __future__ import annotations

import asyncio
import json
from datetime import date
from pathlib import Path
from typing import Any

import yaml


async def ingest(root: Path, tenant: str = "benchmark", limit: int | None = None) -> dict[str, Any]:
    """Ingest all manifest versions with the normal pipeline.

    Args:
        root: Repository root (contains `data/manifest.yaml`).
        tenant: Tenant id for the dedicated benchmark tenant.
        limit: Optional cap on versions (for smoke runs).

    Returns:
        A summary with real counts queried from the DB.
    """
    import os

    # Settings are already imported process-wide by the time this runs,
    # so mutating os.environ here would neither take effect nor be
    # undone. Save/restore around the import-time reads instead: the
    # previous value is restored even on failure.
    _previous_env = os.environ.get("PALIMPSESTO_ENVIRONMENT")
    os.environ["PALIMPSESTO_ENVIRONMENT"] = "development"
    try:
        from sqlalchemy import text

        from palimpsesto.db.session import db
        from palimpsesto.ingest.pipeline import IngestionPipeline
    finally:
        if _previous_env is None:
            os.environ.pop("PALIMPSESTO_ENVIRONMENT", None)
        else:
            os.environ["PALIMPSESTO_ENVIRONMENT"] = _previous_env

    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    entries = manifest["entries"]
    if limit is not None:
        entries = entries[:limit]

    seen: set[str] = set()
    ingested = 0
    hash_verified = 0
    async with db.session(tenant_id=tenant) as session:
        pipeline = IngestionPipeline(session)
        for entry in entries:
            path = root / entry["local_path"]
            key = (str(entry["doc_id"]), str(entry["revision_id"]))
            if key in seen:
                continue
            seen.add(key)
            version = await pipeline.ingest_document(
                path,
                entry["title"],
                date.fromisoformat(str(entry["valid_from"])[:10]),
                source_uri=entry["url"],
            )
            if version.content_hash != entry["sha256"]:
                raise RuntimeError(f"content hash drift for {entry['url']}")
            hash_verified += 1
            ingested += 1

    # The first session commits on exit; counts are read in a fresh scoped
    # session so the transaction-local RLS GUC is active for the queries.
    # Raw SQL must bind the tenant explicitly (db/session.py rule).
    async with db.session(tenant_id=tenant) as session:
        n_docs = (
            await session.execute(
                text("SELECT count(*) FROM documents WHERE tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
        n_versions = (
            await session.execute(
                text("SELECT count(*) FROM document_versions WHERE tenant_id = :t"), {"t": tenant}
            )
        ).scalar_one()
        n_chunks = (
            await session.execute(
                text(
                    "SELECT count(*) FROM chunks c JOIN document_versions v ON v.id = c.version_id "
                    "WHERE v.tenant_id = :t"
                ),
                {"t": tenant},
            )
        ).scalar_one()
        titles = [
            row[0]
            for row in (
                await session.execute(
                    text("SELECT title FROM documents WHERE tenant_id = :t ORDER BY title"),
                    {"t": tenant},
                )
            ).all()
        ]
    await db.close()
    return {
        "tenant": tenant,
        "manifest_entries": len(entries),
        "ingested": ingested,
        "hash_verified": hash_verified,
        "db_documents": int(n_docs or 0),
        "db_versions": int(n_versions or 0),
        "db_chunks": int(n_chunks or 0),
        "titles": list(titles),
    }


def main() -> None:
    """CLI entry point."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--tenant", default="benchmark")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    result = asyncio.run(ingest(Path(args.root).resolve(), args.tenant, args.limit))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
