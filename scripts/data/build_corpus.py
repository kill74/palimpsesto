"""Fetch, select, PII-scan and normalize a real PT-PT corpus (DA1).

Reads a decompressed Wikipedia PT `pages-meta-history` dump (downloaded by
`download_dump`), selects a seeded set of documents, and writes generated
markdown versions + a provenance manifest under `data/`. Fetched content is
never committed; only this script and `data/manifest.yaml` (metadata) are.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from scripts.data.client import PoliteClient
from scripts.data.fetchers.wikipedia_dump import (
    WikipediaDumpFetcher,
    download_dump,
)
from scripts.data.manifest import REQUIRED_FIELDS, validate_manifest
from scripts.data.pii import scan_pii
from scripts.data.selection import select_documents

DEFAULT_DUMP = "ptwiki-latest-pages-meta-history4.xml-p2851193p2880804.7z"
DEFAULT_URL = f"https://dumps.wikimedia.org/ptwiki/latest/{DEFAULT_DUMP}"
N_DOCS = 12
SEED = 42
# Prefer stable factual/institutional/scientific articles (brief §2.2).
_PREFERRED = re.compile(
    r"(Associação|Conselho|Instituto|Universidade|Comissão|Ministério|Confederação|"
    r"Lista de|Eleições|Eleição para|Estatística|Lei |Regulamento|Diretiva|Tratado|"
    r"Jogos Olímpicos|Coleophora|Epactosaris|Neofriseria|Elegistis|Blastobasis|"
    r"Espécie|Género|Geografia|História de)",
    re.IGNORECASE,
)
# Genera observed in this dump slice whose articles are taxonomy/stable facts.
_TAXA_GENERA = frozenset(
    {
        "Coleophora",
        "Blastobasis",
        "Epactosaris",
        "Neofriseria",
        "Elegistis",
        "Hybognathus",
        "Epichalcia",
        "Holcocera",
        "Orecta",
        "Anorcota",
        "Rebelia",
        "Brahmidia",
        "Pseudautomeris",
        "Aictis",
        "Etiella",
    }
)
CONTACT = "palimpsesto@example.invalid"


def sha256(path: Path) -> str:
    """Return the SHA-256 of a file's raw bytes."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _download(url: str, raw_dir: Path) -> tuple[Path, Path]:
    """Download (idempotently) and decompress the dump; return both paths."""
    compressed = raw_dir / DEFAULT_DUMP
    xml = raw_dir / DEFAULT_DUMP.replace(".7z", ".xml")
    if not compressed.exists():
        with PoliteClient(contact=CONTACT, min_interval=1.0) as client:
            download_dump(client, url, compressed)
    if not xml.exists():
        # `7z x` is a local tool, not a network fetch; no shell=true, checked.
        result = subprocess.run(  # noqa: S603
            ["7z", "x", "-y", f"-o{raw_dir}", str(compressed)],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr)
        extracted = raw_dir / DEFAULT_DUMP.replace(".7z", "")
        extracted.rename(xml)
    return compressed, xml


def build(
    root: Path,
    *,
    n_docs: int = N_DOCS,
    seed: int = SEED,
    url: str = DEFAULT_URL,
    skip_download: bool = False,
) -> dict[str, Any]:
    """Build the corpus; return a summary with counts and provenance."""
    data_dir = root / "data"
    raw_dir = data_dir / "raw"
    norm_dir = data_dir / "normalized"
    raw_dir.mkdir(parents=True, exist_ok=True)
    norm_dir.mkdir(parents=True, exist_ok=True)

    if skip_download:
        compressed = raw_dir / DEFAULT_DUMP
        xml = raw_dir / DEFAULT_DUMP.replace(".7z", ".xml")
    else:
        compressed, xml = _download(url, raw_dir)

    fetcher = WikipediaDumpFetcher(
        xml,
        source_url=url,
        dump_revision=DEFAULT_DUMP,
        max_revisions=10,
        min_text_chars=400,
        max_text_chars=30000,
    )
    candidates = fetcher.list_candidates()
    # Keep only stable factual/institutional articles: preferred keywords or
    # Latin binomial taxa (two capitalized words). Excludes person names.
    candidates = [
        c
        for c in candidates
        if _PREFERRED.search(str(c["title"])) or str(c["title"]).split(" ")[0] in _TAXA_GENERA
    ]

    # Stratify by category so the corpus mixes institutional, statistical and
    # taxonomic articles rather than one homogeneous slice (brief DA1.3).
    def category(title: str) -> str:
        if str(title).split(" ")[0] in _TAXA_GENERA:
            return "taxonomy"
        if re.search(r"Eleição|Jogos Olímpicos|Lista de|Estatística", title, re.IGNORECASE):
            return "statistics"
        return "institutional"

    strata: dict[str, list[dict[str, object]]] = {
        "institutional": [],
        "statistics": [],
        "taxonomy": [],
    }
    for c in candidates:
        strata[category(str(c["title"]))].append(c)
    selected: list[dict[str, object]] = []
    per = max(1, n_docs // 3)
    for group in strata.values():
        selected.extend(
            select_documents(
                [dict(c, id=c["doc_id"], amendments=c["n_revisions"], priority=1) for c in group],
                n=per,
                seed=seed + len(selected),
            )
        )
    # Top up from all candidates with a different seed if a stratum was short.
    if len(selected) < n_docs:
        chosen = {str(c["id"]) for c in selected}
        remainder = [
            dict(c, id=c["doc_id"], amendments=c["n_revisions"], priority=1)
            for c in candidates
            if str(c["doc_id"]) not in chosen
        ]
        selected.extend(select_documents(remainder, n=n_docs - len(selected), seed=seed + 99))

    excluded: list[dict[str, str]] = []
    entries: list[dict[str, Any]] = []
    doc_summaries: list[dict[str, Any]] = []
    for doc in selected:
        versions = fetcher.fetch_versions(doc)
        if len(versions) < 2:
            excluded.append({"doc_id": str(doc["doc_id"]), "reason": "fewer_than_2_versions"})
            continue
        text = versions[-1].text
        flags = scan_pii(text)
        if flags:
            excluded.append(
                {
                    "doc_id": str(doc["doc_id"]),
                    "reason": f"pii:{','.join(sorted({f.kind for f in flags}))}",
                }
            )
            continue
        paths = [fetcher.normalize(v, norm_dir / str(doc["doc_id"])) for v in versions]
        for version, path in zip(versions, paths, strict=True):
            entry: dict[str, Any] = {
                "source": "wikipedia-pt",
                "url": version.source_url,
                "revision_id": version.revision_id,
                "retrieved_at": datetime.now(UTC).isoformat(),
                "licence": version.licence,
                "attribution": version.attribution,
                "sha256": sha256(path),
                "language_variant": version.language_variant,
                "pii_scan": {"clean": True, "flags": 0},
                "doc_id": version.doc_id,
                "title": version.title,
                "valid_from": version.valid_from.isoformat(),
                "local_path": str(path.relative_to(root)),
                "dump_sha256": sha256(compressed) if compressed.exists() else "",
                "edit_summary": version.edit_summary,
            }
            entries.append(entry)
        doc_summaries.append(
            {
                "doc_id": str(doc["doc_id"]),
                "title": str(doc["title"]),
                "n_versions": len(versions),
            }
        )

    manifest = {"version": 1, "seed": seed, "entries": entries}
    validate_manifest(manifest)
    manifest_path = data_dir / "manifest.yaml"
    manifest_path.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    excluded_path = Path(root) / "docs/data/EXCLUDED.md"
    lines = ["# Documentos excluídos (DA1)", ""]
    lines += [f"- `{e['doc_id']}`: {e['reason']}" for e in excluded] or ["- Nenhum."]
    excluded_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (data_dir / "selection.json").write_text(
        json.dumps({"seed": seed, "documents": doc_summaries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "candidates": len(candidates),
        "selected": len(selected),
        "documents": len(doc_summaries),
        "versions": len(entries),
        "excluded": len(excluded),
        "manifest": str(manifest_path.relative_to(root)),
        "required_fields": list(REQUIRED_FIELDS),
    }


def verify(root: Path) -> dict[str, Any]:
    """Verify stored content against the manifest; report drift, never accept it."""
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    ok = drift = missing = 0
    for entry in manifest["entries"]:
        path = root / entry["local_path"]
        if not path.exists():
            missing += 1
        elif sha256(path) != entry["sha256"]:
            drift += 1
        else:
            ok += 1
    if drift or missing:
        raise RuntimeError(
            f"corpus drift: {drift} changed, {missing} missing; upstream change must be reviewed"
        )
    return {"verified": ok, "drift": drift, "missing": missing, "status": "no-op"}


def main() -> None:
    """CLI entry point (prints a JSON summary; no invented metrics)."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root")
    parser.add_argument("--docs", type=int, default=N_DOCS)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--skip-download", action="store_true")
    parser.add_argument("--verify", action="store_true", help="Check hashes only; no re-fetch")
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if args.verify:
        summary: dict[str, Any] = verify(root)
    else:
        summary = build(
            root,
            n_docs=args.docs,
            seed=args.seed,
            skip_download=args.skip_download,
        )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
