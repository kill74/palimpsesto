"""Wikipedia PT dump fetcher (DA1).

Uses only Wikimedia **bulk dumps** (robots disallows `/w/api.php` and `/api/`).
Streams `pages-meta-history` XML, keeps main-namespace articles, and selects
consecutive revisions with substantive text changes by an explicit rule:

- drop revisions whose edit summary matches revert/vandalism patterns;
- drop revisions whose text size differs by < 2% and whose summary is empty;
- keep at most `--max-revisions` per article.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from scripts.data.client import PoliteClient
from scripts.data.fetchers.base import DocumentVersion

_NS = "{http://www.mediawiki.org/xml/export-0.11/}"
_REVERT = re.compile(
    r"revert|revert(ed)?|desfazer|restaurar|vandal|revers|undid|preciso|bot",
    re.IGNORECASE,
)
# PT-BR markers: exclude articles we cannot confidently tag as PT-PT.
_PT_BR = re.compile(
    r"\b(vocês|ônibus|fone|celular|escritório|hotel|amazonas|brasil|"
    r"ação judicial|de acordo com a)\b",
    re.IGNORECASE,
)
# Conservative title filter: prefer stable factual/institutional articles and
# avoid biographies of living people / entertainment items (brief §1.3, §2.2).
_BIO_OR_ENTERTAINMENT = re.compile(
    r"\b(Greatest Hits|Álbum|Filmografia|Discografia|Ator|Atriz|Cantor|Cantora|"
    r"Músico|Futebolista|Jogador|Político|Deputado|Senador|Ministro|Biografia|"
    r"Arturo|Journey|Banda|Filme|Série de TV|Novela)\b",
    re.IGNORECASE,
)


def _text_of(element: ET.Element, tag: str) -> str:
    child = element.find(_NS + tag)
    return child.text or "" if child is not None else ""


def _iter_pages(path: Path) -> Any:
    """Yield `page` elements from a decompressed MediaWiki XML dump."""
    context = ET.iterparse(path.open("rb"), events=("end",))
    for _event, elem in context:
        if elem.tag == _NS + "page":
            yield elem
            elem.clear()


class WikipediaDumpFetcher:
    """Fetch and normalize versioned articles from a Wikipedia PT dump."""

    def __init__(
        self,
        dump_path: Path,
        *,
        source_url: str,
        dump_revision: str,
        max_revisions: int = 12,
        min_text_chars: int = 300,
        max_text_chars: int = 40000,
    ) -> None:
        """Configure the fetcher over an already-downloaded/decompressed dump.

        Args:
            dump_path: Path to the decompressed XML dump.
            source_url: URL of the compressed dump (provenance).
            dump_revision: Dump file name / date (provenance).
            max_revisions: Max selected revisions per article.
            min_text_chars: Minimum article size.
            max_text_chars: Maximum article size.
        """
        self.dump_path = dump_path
        self.source_url = source_url
        self.dump_revision = dump_revision
        self.max_revisions = max_revisions
        self.min_text_chars = min_text_chars
        self.max_text_chars = max_text_chars
        self._cache: dict[str, list[DocumentVersion]] = {}

    def list_candidates(self) -> list[dict[str, object]]:
        """List main-namespace articles that have enough substantive history.

        Returns:
            Candidate dictionaries with `doc_id`, `title`, `n_revisions`.
        """
        out: list[dict[str, object]] = []
        for page in _iter_pages(self.dump_path):
            if _text_of(page, "ns") != "0":
                continue
            title = _text_of(page, "title")
            if ":" in title or title.startswith("Usuário"):
                continue
            # Prefer stable factual/institutional articles; avoid biographies
            # of living people and entertainment items per the brief §1.3/§2.2.
            if _BIO_OR_ENTERTAINMENT.search(title) or "(" in title:
                continue
            revisions = page.findall(_NS + "revision")
            if len(revisions) < 2:
                continue
            out.append(
                {
                    "doc_id": f"wiki:{_text_of(page, 'id')}",
                    "title": title,
                    "n_revisions": len(revisions),
                }
            )
        return out

    def _substantive(self, previous: str, current: str, summary: str) -> bool:
        if _REVERT.search(summary):
            return False
        if not current.strip() or len(current) < self.min_text_chars:
            return False
        if current == previous:
            return False
        delta = abs(len(current) - len(previous))
        return not (delta < max(20, int(0.02 * len(previous))) and not summary.strip())

    def fetch_versions(self, candidate: dict[str, object]) -> list[DocumentVersion]:
        """Return selected consecutive versions of one article.

        Args:
            candidate: A dictionary from `list_candidates` with `doc_id`.

        Returns:
            A list of `DocumentVersion` in chronological order.
        """
        wanted = str(candidate["doc_id"])
        if wanted in self._cache:
            return self._cache[wanted]
        for page in _iter_pages(self.dump_path):
            if f"wiki:{_text_of(page, 'id')}" != wanted:
                continue
            title = _text_of(page, "title")
            first_rev = page.find(_NS + "revision")
            first_text = _text_of(first_rev, "text") if first_rev is not None else ""
            if _PT_BR.search(_clean_wikitext(first_text)[:4000]):
                return []  # cannot confidently tag as PT-PT
            previous = ""
            versions: list[DocumentVersion] = []
            for rev in page.findall(_NS + "revision"):
                rid = _text_of(rev, "id")
                stamp = _text_of(rev, "timestamp")
                summary = _text_of(rev, "comment")
                text = _text_of(rev, "text")
                if not self._substantive(previous, text, summary):
                    continue
                try:
                    valid_from = date.fromisoformat(stamp[:10])
                except ValueError:
                    continue
                versions.append(
                    DocumentVersion(
                        doc_id=wanted,
                        title=title,
                        revision_id=rid,
                        valid_from=valid_from,
                        text=text,
                        source_url=f"https://pt.wikipedia.org/w/index.php?title={title.replace(' ', '_')}&oldid={rid}",
                        licence="CC BY-SA 4.0",
                        attribution=f"Wikipédia, {title}, colaboradores, oldid={rid}",
                        edit_summary=summary[:400],
                    )
                )
                previous = text
                if len(versions) >= self.max_revisions:
                    break
            self._cache[wanted] = versions
            return versions
        return []

    def normalize(self, version: DocumentVersion, output_dir: Path) -> Path:
        """Write a clean markdown document for the normal ingestion pipeline.

        Args:
            version: Version to normalize.
            output_dir: Directory for the generated file.

        Returns:
            Path to the generated `.md` file.
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        target = output_dir / f"{version.doc_id.replace(':', '_')}_{version.revision_id}.md"
        target.write_text(
            f"# {version.title}\n\n{_clean_wikitext(version.text)}\n",
            encoding="utf-8",
        )
        return target


def _clean_wikitext(text: str) -> str:
    """Strip the most common wikitext markup (no external dependencies)."""
    text = re.sub(r"\{\{[^{}]*\}\}", " ", text)
    text = re.sub(r"\[\[(?:[^|\]]+\|)?([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"'''?", "", text)
    text = re.sub(r"<ref[^>]*>.*?</ref>|<ref[^>]*/>", " ", text, flags=re.DOTALL)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def download_dump(
    client: PoliteClient, url: str, target: Path, expected_sha256: str | None = None
) -> Path:
    """Stream a compressed dump to disk politely, verifying its hash.

    The body is streamed (never buffered whole in memory -- dumps are
    multi-GB) while a SHA-256 is computed; when ``expected_sha256`` is
    given a mismatch raises instead of leaving a corrupt dump behind
    to fail later at decompression time.

    Args:
        client: Configured polite HTTP client.
        url: Dump URL.
        target: Destination path (parent created if needed).
        expected_sha256: Optional hex digest the download must match.

    Returns:
        The destination path.

    Raises:
        ValueError: If the downloaded bytes do not match
            ``expected_sha256`` (the partial file is removed).
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _written, digest = client.stream_to_file(url, target)
    except BaseException:
        # Never leave a partial dump behind, whatever client is behind
        # the stream_to_file contract (callers reuse existing targets).
        target.unlink(missing_ok=True)
        raise
    if expected_sha256 is not None and digest.lower() != expected_sha256.lower():
        target.unlink(missing_ok=True)
        raise ValueError(
            f"dump sha256 mismatch for {url}: got {digest}, expected {expected_sha256.lower()}"
        )
    return target
