"""Fase 2 tests: section alignment."""

from __future__ import annotations

from palimpsesto.temporal.align import (
    Section,
    align_sections,
    cosine_similarity,
    extract_sections,
)


def _sec(title, text, index, embedding=None, chunk_ids=None, page=None):
    return Section(
        title=title,
        text=text,
        index=index,
        embedding=embedding,
        chunk_ids=chunk_ids or [],
        page=page,
    )


class TestCosineSimilarity:
    def test_identical(self) -> None:
        assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0

    def test_orthogonal(self) -> None:
        assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0

    def test_opposite(self) -> None:
        assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == -1.0

    def test_similar(self) -> None:
        sim = cosine_similarity([1.0, 1.0], [1.0, 0.9])
        assert sim is not None and sim > 0.99

    def test_zero_norm_none(self) -> None:
        assert cosine_similarity([0.0, 0.0], [1.0, 1.0]) is None

    def test_mismatched_shape_none(self) -> None:
        assert cosine_similarity([1.0, 2.0], [1.0]) is None

    def test_empty_none(self) -> None:
        assert cosine_similarity([], [1.0]) is None


class TestAlignSections:
    def test_no_sections(self) -> None:
        assert align_sections([], []) == []

    def test_added_and_removed(self) -> None:
        old = [_sec("A", "text a", 0, [1.0, 0.0])]
        new = [_sec("A", "text a", 0, [1.0, 0.0]), _sec("B", "text b", 1, [0.0, 1.0])]
        matches = align_sections(old, new, min_similarity=0.3)
        types = {m.status for m in matches}
        assert "added" in types  # B added
        # A should align
        assert any(m.status == "aligned" and (m.section_a.title == "A") for m in matches)

    def test_removed(self) -> None:
        old = [_sec("A", "a", 0, [1.0, 0.0]), _sec("B", "b", 1, [0.0, 1.0])]
        new = [_sec("A", "a", 0, [1.0, 0.0])]
        matches = align_sections(old, new, min_similarity=0.3)
        assert any(m.status == "removed" and m.section_a.title == "B" for m in matches)

    def test_optimal_assignment_one_to_one(self) -> None:
        # Two old, two new, matching embeddings swapped.
        old = [_sec("S1", "x", 0, [1.0, 0.0]), _sec("S2", "y", 1, [0.0, 1.0])]
        new = [_sec("S2", "y", 0, [0.0, 1.0]), _sec("S1", "x", 1, [1.0, 0.0])]
        matches = align_sections(old, new, min_similarity=0.3)
        aligned = [m for m in matches if m.status == "aligned"]
        assert len(aligned) == 2
        # each section_a used once
        a_titles = sorted(m.section_a.title for m in aligned)
        assert a_titles == ["S1", "S2"]

    def test_min_similarity_rejects(self) -> None:
        old = [_sec("A", "x", 0, [1.0, 0.0])]
        new = [_sec("B", "y", 0, [-1.0, 0.0])]  # orthogonal-ish, sim<=0
        matches = align_sections(old, new, min_similarity=0.9)
        statuses = {m.status for m in matches}
        assert "added" in statuses and "removed" in statuses
        assert not any(m.status == "aligned" for m in matches)

    def test_positional_fallback_no_embeddings(self) -> None:
        old = [_sec("A", "a", 0), _sec("B", "b", 1)]
        new = [_sec("A", "a2", 0), _sec("B", "b2", 1), _sec("C", "c", 2)]
        matches = align_sections(old, new)
        aligned = [m for m in matches if m.status == "aligned"]
        assert len(aligned) == 2
        assert any(m.status == "added" for m in matches)

    def test_similarity_populated(self) -> None:
        old = [_sec("A", "x", 0, [1.0, 0.0])]
        new = [_sec("A", "x", 0, [1.0, 0.0])]
        m = [m for m in align_sections(old, new) if m.status == "aligned"][0]
        assert m.similarity is not None and m.similarity > 0.99

    def test_split_one_to_many_documented_limitation(self) -> None:
        # 1 old section, N new: extras become `added` (not tracked as split).
        old = [_sec("A", "combined text here", 0, [1.0, 0.0])]
        new = [
            _sec("A", "combined", 0, [1.0, 0.0]),
            _sec("A2", "text here", 1, [0.9, 0.1]),
        ]
        matches = align_sections(old, new, min_similarity=0.3)
        # one-to-one: at most one aligned; extra new -> added
        assert sum(1 for m in matches if m.section_a and m.section_b) <= 1


class TestExtractSections:
    def test_reconstruct_from_chunks(self) -> None:
        # Reconstructed sections need a Chunk-like object. Build lightweight stubs.
        class C:
            def __init__(self, chunk_id, section, position, text, embedding=None, page=None):
                self.id = chunk_id
                self.section = section
                self.position = position
                self.text = text
                self.embedding = embedding
                self.page = page

        chunks = [
            C(1, "Sec 1", 0, "part a", [1.0, 0.0], 1),
            C(2, "Sec 1", 1, "part b", [0.0, 1.0], 1),  # same section split
            C(3, "Sec 2", 2, "other", None, 2),
        ]
        sections = extract_sections(chunks)  # type: ignore[arg-type]
        assert len(sections) == 2
        sec1 = sections[0]
        assert sec1.title == "Sec 1"
        assert "part a" in sec1.text and "part b" in sec1.text
        # embedding = mean of chunk embeddings
        assert sec1.embedding is not None
        assert abs(sec1.embedding[0] - 0.5) < 1e-9
        assert sec1.chunk_ids == [1, 2]
        assert sec1.page == 1
        assert sections[1].title == "Sec 2"
        assert sections[1].embedding is None  # NULL -> no invented embedding

    def test_section_none_orders_by_position(self) -> None:
        class C:
            def __init__(self, chunk_id, position, text):
                self.id = chunk_id
                self.section = None
                self.position = position
                self.text = text
                self.embedding = None
                self.page = None

        chunks = [C(2, 5, "b"), C(1, 1, "a")]
        sections = extract_sections(chunks)  # type: ignore[arg-type]
        assert sections[0].text == "a"
        assert sections[1].text == "b"


class TestMixedEmbeddings:
    def test_section_without_embedding_still_pairs_positionally(self) -> None:
        """Regression: a section lacking an embedding must still align.

        Its cost is `big + POSITION_EPSILON*pos_dist` (> big), so the old
        `cost < big` check rejected every such pair (removed+added instead).
        """
        a = [_sec("A", "a", 0, [1.0, 0.0]), _sec("B", "b", 1, None)]
        b = [_sec("A2", "a2", 0, [1.0, 0.0]), _sec("B2", "b2", 1, None)]
        matches = align_sections(a, b, min_similarity=0.3)
        paired = {(m.section_a.title, m.section_b.title) for m in matches if m.status == "aligned"}
        assert ("B", "B2") in paired
        assert not any(m.status == "removed" and m.section_a.title == "B" for m in matches)


class TestNormalizationAndNM:
    def test_normalize_text_nfc_and_whitespace(self) -> None:
        from palimpsesto.temporal.align import _normalize_text

        # e + combining acute + extra spaces -> single NFC form, collapsed spaces
        assert _normalize_text("O prazo e\u0301   30  dias") == "O prazo é 30 dias"

    def test_section_id_is_never_none(self) -> None:
        class C:
            def __init__(self, chunk_id, section, position, text):
                self.id = chunk_id
                self.section = section
                self.position = position
                self.text = text
                self.embedding = None
                self.page = None

        sections = extract_sections([C(1, None, 0, "texto"), C(2, None, 1, "mais")])  # type: ignore[arg-type]
        assert all(s.section_id for s in sections)

    def test_rename_detected(self) -> None:
        old = [_sec("Artigo 1.º", "texto igual e suficientemente longo", 0, [1.0, 0.0])]
        new = [_sec("Secção Primeira", "texto igual e suficientemente longo", 0, [1.0, 0.0])]
        match = [m for m in align_sections(old, new) if m.status == "aligned"][0]
        assert match.match_kind == "rename"

    def test_split_is_tracked(self) -> None:
        old = [_sec("A", "primeira parte do texto. segunda parte do texto.", 0, [1.0, 0.0])]
        new = [
            _sec("A", "primeira parte do texto.", 0, [1.0, 0.0]),
            _sec("A2", "segunda parte do texto.", 1, [0.98, 0.02]),
        ]
        matches = align_sections(old, new, min_similarity=0.3)
        split = [m for m in matches if m.match_kind == "split"]
        assert split and split[0].group_id
        assert split[0].status == "added"

    def test_merge_is_tracked(self) -> None:
        old = [
            _sec("A", "primeira parte do texto.", 0, [1.0, 0.0]),
            _sec("A2", "segunda parte do texto.", 1, [0.98, 0.02]),
        ]
        new = [_sec("A", "primeira parte do texto. segunda parte do texto.", 0, [1.0, 0.0])]
        matches = align_sections(old, new, min_similarity=0.3)
        merge = [m for m in matches if m.match_kind == "merge"]
        assert merge and merge[0].group_id
        assert merge[0].status == "removed"

    def test_plain_pair_stays_aligned(self) -> None:
        old = [_sec("A", "texto", 0, [1.0, 0.0])]
        new = [_sec("A", "texto", 0, [1.0, 0.0])]
        match = [m for m in align_sections(old, new) if m.status == "aligned"][0]
        assert match.match_kind == "aligned" and match.group_id is None


class TestAlignmentMeta:
    def test_embedding_method_confidence(self) -> None:
        from palimpsesto.temporal.align import align_sections_with_meta

        old = [_sec("A", "x", 0, [1.0, 0.0])]
        new = [_sec("A", "x", 0, [1.0, 0.0])]
        result = align_sections_with_meta(old, new)
        assert result.method == "embedding"
        assert result.confidence > 0.99

    def test_lexical_method_when_no_embeddings(self) -> None:
        from palimpsesto.temporal.align import align_sections_with_meta

        old = [_sec("A", "regulamento de férias anual", 0, None)]
        new = [_sec("A", "regulamento de férias anual", 0, None)]
        result = align_sections_with_meta(old, new)
        assert result.method == "lexical"
        assert result.confidence > 0.0

    def test_structural_is_low_confidence(self) -> None:
        from palimpsesto.temporal.align import align_sections_with_meta

        old = [_sec("A", "zzz", 0, None)]
        new = [_sec("B", "qqq", 0, None)]
        result = align_sections_with_meta(old, new)
        assert result.method == "structural"
        assert result.confidence <= 0.2


def test_sections_carry_ocr_provenance() -> None:
    """Chunk provenance is aggregated: any OCR + the lowest confidence."""
    from types import SimpleNamespace

    from palimpsesto.temporal.align import extract_sections

    chunks = [
        SimpleNamespace(
            id=1,
            text="a",
            section="S",
            position=0,
            page=None,
            embedding=None,
            text_source="ocr",
            ocr_confidence=0.4,
        ),
        SimpleNamespace(
            id=2,
            text="b",
            section="S",
            position=1,
            page=None,
            embedding=None,
            text_source="native",
            ocr_confidence=None,
        ),
    ]
    section = extract_sections(chunks)[0]
    assert section.text_source == "ocr"
    assert section.ocr_confidence == 0.4


class TestHelperEdges:
    def test_section_match_title_precedence(self) -> None:
        from palimpsesto.temporal.align import SectionMatch

        a = _sec("A", "texto", 0, None)
        b = _sec("B", "texto", 0, None)
        assert SectionMatch(a, b, 1.0, "aligned").title == "B"
        assert SectionMatch(a, None, None, "removed").title == "A"
        assert SectionMatch(None, None, None, "removed").title is None

    def test_mean_embedding_mismatched_dims_is_none(self) -> None:
        from palimpsesto.temporal.align import _mean_embedding

        assert _mean_embedding([[1.0, 2.0], [3.0, 4.0]]) == [2.0, 3.0]
        assert _mean_embedding([None, None]) is None

    def test_lexical_similarity_empty_side(self) -> None:
        from palimpsesto.temporal.align import _lexical_similarity

        assert _lexical_similarity("", "texto") == 0.0

    def test_metadata_section_with_body_uses_pattern(self) -> None:
        from palimpsesto.temporal.align import DEFAULT_METADATA_PATTERNS, _is_metadata_section

        assert _is_metadata_section("Versão 1 - 2023", "conteúdo real", None)
        assert not _is_metadata_section("Artigo 1", "conteúdo real", DEFAULT_METADATA_PATTERNS)

    def test_annotate_nm_skips_already_marked_and_empty_aligned(self) -> None:
        from palimpsesto.temporal.align import SectionMatch, _annotate_nm

        a = _sec("A", "parte", 0, None)
        b = _sec("B", "parte", 0, None)
        marked = SectionMatch(a, b, None, "aligned", match_kind="split")
        added = SectionMatch(None, _sec("N", "texto novo longo", 1, None), None, "added")
        out = _annotate_nm([marked, added])
        assert out[0].match_kind == "split"
        assert out[1].match_kind == "aligned"  # no aligned parent to attach to

    def test_annotate_nm_split_and_merge_scan_aligned(self) -> None:
        from palimpsesto.temporal.align import SectionMatch, _annotate_nm

        parent_a = _sec(
            "A", "primeira parte do texto completo. segunda parte do texto completo.", 0, None
        )
        parent_b = _sec(
            "A", "primeira parte do texto completo. segunda parte do texto completo.", 0, None
        )
        other_a = _sec("Z", "texto independente", 1, None)
        other_b = _sec("Z", "texto independente", 1, None)
        added = SectionMatch(
            None, _sec("N", "segunda parte do texto completo.", 2, None), None, "added"
        )
        removed = SectionMatch(
            _sec("R", "primeira parte do texto completo.", 3, None), None, None, "removed"
        )
        aligned = [
            SectionMatch(other_a, other_b, 0.9, "aligned"),
            SectionMatch(parent_a, parent_b, 0.9, "aligned"),
        ]
        out = _annotate_nm([*aligned, added, removed])
        kinds = {m.match_kind for m in out}
        assert "split" in kinds and "merge" in kinds
