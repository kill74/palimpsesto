"""Ingest the fetched corpus through Palimpsesto's normal pipeline (DA1.4).

Uses `IngestionPipeline` (parsing, hashing, chunking, embeddings, version
status, tenancy) — **no direct DB inserts**. Dedicated tenant `benchmark`.
"""

from __future__ import annotations

import asyncio
import json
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

    os.environ["PALIMPSESTO_ENVIRONMENT"] = "development"
    from palimpsesto.db.session import db
    from palimpsesto.ingest.pipeline import IngestionPipeline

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
            key = (entry["doc_id"], entry["revision_id"])
            if key in seen:
                continue
            seen.add(key)
            version = await pipeline.ingest_document(
                path,
                entry["title"],
                date_from(entry["valid_from"]),
                source_uri=entry["url"],
            )
            if version.content_hash != entry["sha256"]:
                raise RuntimeError(f"content hash drift for {entry['url']}")
            hash_verified += 1
            ingested += 1
        await session.commit()

        from sqlalchemy import func, select

        from palimpsesto.db.models import Chunk, Document, DocumentVersion

        n_docs = await session.scalar(select(func.count()).select_from(Document))
        n_versions = await session.scalar(select(func.count()).select_from(DocumentVersion))
        n_chunks = await session.scalar(select(func.count()).select_from(Chunk))
        titles = (await session.scalars(select(Document.title).order_by(Document.title))).all()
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


def date_from(value: str) -> Any:
    """Parse an ISO date from the manifest."""
    from datetime import date

    return date.fromisoformat(value[:10])


def main() -> None:
    """CLI entry point."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--tenant", default="benchmark")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    print(
        json.dumps(
            asyncio.run(ingest(Path(args.root).resolve(), args.tenant, args.limit)),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
