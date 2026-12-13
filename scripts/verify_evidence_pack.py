"""Offline verifier for evidence packs produced by ``POST /evidence``.

Reads a pack JSON file, recomputes its ``pack_sha256`` seal (the same
canonicalization defined in ``palimpsesto.api.routes.evidence``), and
checks every sealed source against the live database: the chunk row
must exist and hash to ``chunk_sha256``, its version row must exist
and carry the sealed ``content_hash``, and -- when the version has a
retained raw snapshot -- the snapshot bytes must hash to that same
``content_hash``.

Verdicts are dicts ``{"chunk_id": ..., "status": ..., "detail": ...}``
with ``status`` one of ``PASS``/``FAIL``/``SKIP``. The first verdict is
always pack-level (``chunk_id is None``, detail about ``pack_sha256``);
one verdict per source follows, in pack order. Per source the first
failing check wins (chunk missing, chunk hash, version missing,
content hash, snapshot hash); a source that passes every database
check but whose snapshot is absent (``SKIP``/``snapshot missing``) or
was never retained (``SKIP``/``no snapshot``) is ``SKIP``, not ``PASS``,
because the snapshot leg of the chain could not be checked. ``SKIP``
never fails the CLI exit code; any ``FAIL`` does.

Usage::

    python scripts/verify_evidence_pack.py pack.json

Exit code is 1 when any verdict is ``FAIL``, else 0.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from palimpsesto.api.routes.evidence import compute_pack_sha256
from palimpsesto.db.models import Chunk, DocumentVersion
from palimpsesto.db.session import db
from palimpsesto.ingest.hash import compute_file_hash


def _verdict(chunk_id: int | None, status: str, detail: str) -> dict[str, Any]:
    """Build one verdict dict.

    Args:
        chunk_id: Source chunk id, or None for the pack-level verdict.
        status: ``PASS``, ``FAIL`` or ``SKIP``.
        detail: Short human-readable reason for the status.

    Returns:
        ``{"chunk_id": ..., "status": ..., "detail": ...}``.
    """
    return {"chunk_id": chunk_id, "status": status, "detail": detail}


def _iso(value: Any) -> str | None:
    """Render a pack date/datetime field as its canonical ISO string.

    Packs loaded from JSON already carry ISO strings; packs built in
    memory via ``model_dump()`` carry ``date``/``datetime`` objects.
    Both must seal identically, so non-strings go through
    ``isoformat()``.

    Args:
        value: ISO string, date/datetime object, or None.

    Returns:
        The ISO string, or None when ``value`` is None.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value.isoformat())


async def verify_pack(session: AsyncSession, pack: dict[str, Any]) -> list[dict[str, Any]]:
    """Verify one evidence pack against the database behind ``session``.

    Args:
        session: Tenant-scoped session; all chunk/version loads go
            through it, so a chunk belonging to another tenant reads as
            missing rather than leaking.
        pack: Pack mapping as produced by ``POST /evidence`` (JSON file
            contents, or an equivalent in-memory dict). Required keys:
            ``question``, ``as_of``, ``known_as_of``, ``sources`` (each
            with ``chunk_id``, ``version_id``, ``chunk_sha256`` and
            ``content_hash``) and ``pack_sha256``.

    Returns:
        Verdicts in pack order: first the pack-level ``pack_sha256``
        verdict (``chunk_id`` None), then one verdict per source. A
        pack-seal mismatch does not stop per-source checks -- every
        source is still verified against the database.
    """
    sources: list[dict[str, Any]] = pack.get("sources", [])
    expected_pack_sha256 = compute_pack_sha256(
        question=pack["question"],
        as_of_iso=_iso(pack["as_of"]) or "",
        known_as_of_iso=_iso(pack.get("known_as_of")),
        source_hashes=[
            {
                "chunk_id": source["chunk_id"],
                "version_id": source["version_id"],
                "chunk_sha256": source["chunk_sha256"],
                "content_hash": source["content_hash"],
            }
            for source in sources
        ],
    )
    if expected_pack_sha256 == pack.get("pack_sha256"):
        verdicts = [_verdict(None, "PASS", "pack_sha256 matches")]
    else:
        verdicts = [_verdict(None, "FAIL", "pack_sha256 mismatch")]

    for source in sources:
        chunk_id = int(source["chunk_id"])
        chunk_result = await session.execute(select(Chunk).where(Chunk.id == chunk_id))
        chunk = chunk_result.scalar_one_or_none()
        if chunk is None:
            verdicts.append(_verdict(chunk_id, "FAIL", "chunk missing"))
            continue
        if hashlib.sha256(chunk.text.encode("utf-8")).hexdigest() != source["chunk_sha256"]:
            verdicts.append(_verdict(chunk_id, "FAIL", "chunk_sha256 mismatch"))
            continue

        version_id = int(source["version_id"])
        version_result = await session.execute(
            select(DocumentVersion).where(DocumentVersion.id == version_id)
        )
        version = version_result.scalar_one_or_none()
        if version is None:
            verdicts.append(_verdict(chunk_id, "FAIL", "version missing"))
            continue
        if version.content_hash != source["content_hash"]:
            verdicts.append(_verdict(chunk_id, "FAIL", "content_hash mismatch"))
            continue

        if version.raw_path is None:
            verdicts.append(_verdict(chunk_id, "SKIP", "no snapshot"))
            continue
        snapshot_path = Path(version.raw_path)
        if not snapshot_path.exists():
            verdicts.append(_verdict(chunk_id, "SKIP", "snapshot missing"))
            continue
        if await asyncio.to_thread(compute_file_hash, snapshot_path) != version.content_hash:
            verdicts.append(_verdict(chunk_id, "FAIL", "snapshot content_hash mismatch"))
            continue
        verdicts.append(_verdict(chunk_id, "PASS", "ok; snapshot verified"))

    return verdicts


async def _verify_with_db(pack: dict[str, Any]) -> list[dict[str, Any]]:
    """Verify ``pack`` on a fresh tenant-scoped session from the global ``db``.

    Args:
        pack: Pack mapping (see ``verify_pack``).

    Returns:
        The verdicts produced by ``verify_pack``.
    """
    async with db.session() as session:
        return await verify_pack(session, pack)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: verify the pack JSON file named on the command line.

    Args:
        argv: Argument list without the program name; None reads
            ``sys.argv[1:]`` (argparse default).

    Returns:
        1 when any verdict is ``FAIL``, else 0. One line per verdict is
        printed, followed by a PASS/FAIL/SKIP summary line.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pack", help="Path to an evidence pack JSON file")
    args = parser.parse_args(argv)
    pack: dict[str, Any] = json.loads(Path(args.pack).read_text(encoding="utf-8"))
    verdicts = asyncio.run(_verify_with_db(pack))
    counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for verdict in verdicts:
        counts[verdict["status"]] = counts[verdict["status"]] + 1
        print(f"{verdict['chunk_id']}: {verdict['status']} {verdict['detail']}")
    print(f"summary: PASS={counts['PASS']} FAIL={counts['FAIL']} SKIP={counts['SKIP']}")
    return 1 if counts["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
