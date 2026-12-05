"""Tests for the Wikipedia dump fetcher (DA1). Synthetic XML only; no network."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.data.fetchers.eurlex import SourceBlockedError, is_waf_challenge
from scripts.data.fetchers.wikipedia_dump import (
    WikipediaDumpFetcher,
    _clean_wikitext,
)

_DUMP = """<?xml version="1.0"?>
<mediawiki xmlns="http://www.mediawiki.org/xml/export-0.11/" xml:lang="pt">
  <siteinfo><sitename>Wikipédia</sitename></siteinfo>
  <page>
    <title>Associação de Municípios</title><ns>0</ns><id>100</id>
    <revision><id>1</id><timestamp>2020-01-01T00:00:00Z</timestamp><comment>inicial</comment>
      <text>Associação de Municípios tem 12 associados. O presidente era João.</text></revision>
    <revision><id>2</id><timestamp>2021-01-01T00:00:00Z</timestamp><comment>correção numeric</comment>
      <text>Associação de Municípios tem 20 associados. O presidente era João.</text></revision>
    <revision><id>3</id><timestamp>2021-02-01T00:00:00Z</timestamp><comment>Revert</comment>
      <text>Associação de Municípios tem 12 associados. O presidente era João.</text></revision>
  </page>
  <page>
    <title>Usuário(a):Joao</title><ns>2</ns><id>101</id>
    <revision><id>4</id><timestamp>2020-01-01T00:00:00Z</timestamp><comment>x</comment>
      <text>Página de utilizador</text></revision>
  </page>
</mediawiki>
"""

_PTBR_DUMP = _DUMP.replace("O presidente era João.", "O ônibus era azul.")


def _dump(tmp_path: Path, content: str = _DUMP) -> Path:
    path = tmp_path / "dump.xml"
    path.write_text(content, encoding="utf-8")
    return path


def _fetcher(tmp_path: Path, content: str = _DUMP) -> WikipediaDumpFetcher:
    return WikipediaDumpFetcher(
        _dump(tmp_path, content),
        source_url="https://dumps.wikimedia.org/ptwiki/latest/example.7z",
        dump_revision="example-2026",
        min_text_chars=10,
    )


def test_list_candidates_filters_namespaces(tmp_path: Path) -> None:
    """Only main-namespace articles with >= 2 revisions are candidates."""
    candidates = _fetcher(tmp_path).list_candidates()
    assert len(candidates) == 1
    assert candidates[0]["doc_id"] == "wiki:100"
    assert candidates[0]["title"] == "Associação de Municípios"


def test_fetch_versions_drops_reverts(tmp_path: Path) -> None:
    """Revert edits are excluded; substantive versions are kept in order."""
    versions = _fetcher(tmp_path).fetch_versions({"doc_id": "wiki:100"})
    assert [v.revision_id for v in versions] == ["1", "2"]
    assert versions[0].valid_from.isoformat() == "2020-01-01"
    assert "20 associados" in versions[1].text
    assert versions[1].licence == "CC BY-SA 4.0"


def test_ptbr_articles_excluded(tmp_path: Path) -> None:
    """Articles with clear PT-BR markers cannot be tagged pt-pt."""
    fetcher = _fetcher(tmp_path, _PTBR_DUMP)
    assert fetcher.fetch_versions({"doc_id": "wiki:100"}) == []


def test_normalize_writes_markdown(tmp_path: Path) -> None:
    """Normalization produces an ingestible markdown file."""
    versions = _fetcher(tmp_path).fetch_versions({"doc_id": "wiki:100"})
    out = _fetcher(tmp_path).normalize(versions[0], tmp_path / "norm")
    assert out.exists() and out.suffix == ".md"
    assert out.read_text(encoding="utf-8").startswith("# Associação de Municípios")


def test_wikitext_cleaning() -> None:
    """Links and templates are reduced to readable text."""
    assert _clean_wikitext("[[Países do Mundo|País]]") == "País"
    assert "{{Info}}" not in _clean_wikitext("{{Info|x}} texto")


def test_waf_challenge_detected() -> None:
    """EUR-Lex challenge HTML is detected and fetching is refused."""
    assert is_waf_challenge("<script>challenge.js</script>")
    assert not is_waf_challenge("<html><body>legislation</body></html>")
    from scripts.data.fetchers.eurlex import EurlexFetcher

    with pytest.raises(SourceBlockedError, match="WAF"):
        EurlexFetcher(None).list_candidates()  # type: ignore[arg-type]
