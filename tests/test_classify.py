"""Fase 2 tests: change classification."""

from __future__ import annotations

import unicodedata

import pytest

from palimpsesto.llm.nli import FakeNLI, NLIResult
from palimpsesto.temporal.classify import (
    ChangeType,
    _canonical_number,
    _entity_tokens,
    _nfc,
    change_kind,
    classify_change,
    extract_negations,
    extract_numbers_and_dates,
    normalize_text,
    normalized_hash,
    signatures_differ,
)


def _nli_bidirectional_entail() -> FakeNLI:
    """FakeNLI that entails in both directions for any pair."""
    return FakeNLI(default=NLIResult(label="entailment", score=0.95))


class TestExtraction:
    def test_numbers_pt_comma_and_percent(self) -> None:
        toks = extract_numbers_and_dates("22 dias, 1,5 anos, 25%")
        assert "22" in toks and "1,5" in toks and "25%" in toks

    def test_dates_iso_and_dmy(self) -> None:
        toks = extract_numbers_and_dates("em 2024-09-01 e 31/12/2024")
        assert "2024-09-01" in toks
        assert "31/12/2024" in toks
        # date digits not double counted
        assert "2024" not in toks

    def test_negations_pt_and_en(self) -> None:
        assert extract_negations("não é permitido") == ["não"]
        assert "nunca" in extract_negations("nunca permitir")
        assert "not" in [n.lower() for n in extract_negations("not allowed")]
        assert extract_negations("sem restrição") == ["sem"]

    def test_normalized_hash_insensitive_to_whitespace_case(self) -> None:
        assert normalized_hash("  Olá   Mundo ") == normalized_hash("olá mundo")

    def test_signatures_differ_numbers(self) -> None:
        assert signatures_differ("22 dias", "25 dias")
        assert not signatures_differ("22 dias", "22 dias")

    def test_signatures_differ_dates(self) -> None:
        assert signatures_differ("em 2024-09-01", "em 2024-10-01")

    def test_signatures_differ_negation(self) -> None:
        assert signatures_differ("é permitido", "não é permitido")
        assert not signatures_differ("não é permitido", "não é permitido")


class TestClassifyChange:
    @pytest.mark.asyncio
    async def test_added(self) -> None:
        r = await classify_change(None, "novo texto", _nli_bidirectional_entail())
        assert r.change_type == ChangeType.ADICIONADA

    @pytest.mark.asyncio
    async def test_removed(self) -> None:
        r = await classify_change("texto antigo", None, _nli_bidirectional_entail())
        assert r.change_type == ChangeType.REMOVIDA

    @pytest.mark.asyncio
    async def test_inalterada_same_hash_no_nli(self) -> None:
        nli = FakeNLI()
        r = await classify_change("Texto igual.", "Texto   igual.", nli)
        assert r.change_type == ChangeType.INALTERADA
        assert nli.calls == []  # no NLI needed

    @pytest.mark.asyncio
    async def test_number_change_always_alterada_no_nli(self) -> None:
        # 22 -> 25 dias (secção 5 férias v1->v2)
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.99))
        r = await classify_change(
            "O período de férias corresponde a 22 dias úteis.",
            "O período de férias corresponde a 25 dias úteis.",
            nli,
        )
        assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO
        assert nli.calls == []  # regex precedence: NLI NOT called

    @pytest.mark.asyncio
    async def test_date_change_always_alterada(self) -> None:
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.99))
        r = await classify_change("válido desde 2024-09-01", "válido desde 2024-10-01", nli)
        assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO
        assert nli.calls == []

    @pytest.mark.asyncio
    async def test_negation_change_always_alterada(self) -> None:
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.99))
        r = await classify_change("é permitido faltar", "não é permitido faltar", nli)
        assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO
        assert nli.calls == []

    @pytest.mark.asyncio
    async def test_reformulated_same_meaning_nli_bidirectional(self) -> None:
        nli = _nli_bidirectional_entail()
        r = await classify_change(
            "Os trabalhadores têm direito a 22 dias.",
            "Cada trabalhador usufrui de 22 dias.",  # same number -> NLI path
            nli,
        )
        # numbers equal (22==22); negations equal; NLI bidirectional entailment
        assert r.change_type == ChangeType.REFORMULADA_MESMO_SIGNIFICADO
        assert r.nli_ab == "entailment" and r.nli_ba == "entailment"
        # NLI called both directions
        assert (nli.calls[0][1], nli.calls[1][1]) == (
            "Cada trabalhador usufrui de 22 dias.",
            "Os trabalhadores têm direito a 22 dias.",
        ) or len(nli.calls) == 2

    @pytest.mark.asyncio
    async def test_not_reformulated_if_one_direction_fails(self) -> None:
        nli = FakeNLI(default=NLIResult(label="neutral", score=0.5))
        # old->new entailment, new->old not
        nli.results[("A 22 dias.", "B 22 dias.")] = NLIResult(label="entailment", score=0.9)
        nli.results[("B 22 dias.", "A 22 dias.")] = NLIResult(label="neutral", score=0.5)
        r = await classify_change("A 22 dias.", "B 22 dias.", nli)
        assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO

    @pytest.mark.asyncio
    async def test_nli_contradiction_is_alterada(self) -> None:
        nli = FakeNLI(default=NLIResult(label="contradiction", score=0.9))
        r = await classify_change("texto X aqui", "texto Y aqui", nli)
        assert r.change_type == ChangeType.ALTERADA_NO_SIGNIFICADO

    def test_change_type_output_strings_pt(self) -> None:
        assert ChangeType.INALTERADA.value == "inalterada"
        assert ChangeType.ADICIONADA.value == "adicionada"
        assert ChangeType.REMOVIDA.value == "removida"
        assert ChangeType.ALTERADA_NO_SIGNIFICADO.value == "alterada_no_significado"
        assert ChangeType.REFORMULADA_MESMO_SIGNIFICADO.value == "reformulada_mesmo_significado"


class TestNumericReDoSSafety:
    def test_adversarial_input_is_linear(self) -> None:
        """Numeric/date extraction must not backtrack catastrophically."""
        import time

        from palimpsesto.temporal.classify import extract_numbers_and_dates

        adversarial = "1," * 50000 + "x" + "9." * 50000 + "y" + "12/12/" * 20000
        start = time.perf_counter()
        extract_numbers_and_dates(adversarial)
        elapsed = time.perf_counter() - start
        assert elapsed < 5.0, f"possible ReDoS: {elapsed:.2f}s"


class TestChangeKind:
    def test_identical_and_cosmetic(self) -> None:
        from palimpsesto.temporal.classify import change_kind

        assert change_kind("O prazo é 30 dias.", "O prazo é 30 dias.") == "identical"
        # normalization-only (markdown/whitespace/case) -> cosmetic, not semantic
        assert change_kind("O *prazo* é 30 dias.", "o prazo é 30 dias.") == "cosmetic"

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ("O prazo é de 30 dias úteis.", "O prazo é de 60 dias úteis."),  # number
            ("A reunião é em 2024-01-01.", "A reunião é em 2025-01-01."),  # date
            ("O trabalhador pode faltar.", "O trabalhador não pode faltar."),  # negation/modality
            ("A Associação decide.", "O Conselho decide."),  # entity
            ("É permitido fumar.", "É proibido fumar."),  # modality
        ],
    )
    def test_high_similarity_semantic_risk(self, old: str, new: str) -> None:
        from palimpsesto.temporal.classify import change_kind

        # near-identical strings but a real semantic change -> never identical/cosmetic
        assert change_kind(old, new) == "semantic_risk"

    def test_plain_edit_is_modified(self) -> None:
        from palimpsesto.temporal.classify import change_kind

        assert (
            change_kind(
                "Este parágrafo descreve o procedimento geral.",
                "Esta secção explica o processo administrativo comum.",
            )
            == "modified"
        )

    def test_one_sided(self) -> None:
        from palimpsesto.temporal.classify import change_kind

        assert change_kind(None, "novo") == "added"
        assert change_kind("antigo", None) == "removed"


class TestClassifyBoundaries:
    """Boundary cases for the NLI branch (mutation-hardening)."""

    async def test_both_none_is_inalterada(self) -> None:
        result = await classify_change(None, None, FakeNLI())
        assert result.change_type is ChangeType.INALTERADA

    async def test_one_direction_not_entailment_is_alterada(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        nli = FakeNLI(
            results={
                (old, new): NLIResult(label="entailment", score=0.9),
                (new, old): NLIResult(label="neutral", score=0.4),
            }
        )
        result = await classify_change(old, new, nli)
        assert result.change_type is ChangeType.ALTERADA_NO_SIGNIFICADO

    async def test_unavailable_nli_is_explicit(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        nli = FakeNLI(
            results={
                (old, new): NLIResult(label="neutral", score=0.0, nli_status="unavailable"),
                (new, old): NLIResult(label="entailment", score=0.9),
            }
        )
        result = await classify_change(old, new, nli)
        assert result.nli_available is False
        assert result.nli_status == "unavailable"
        assert result.nli_ab is None and result.nli_ba is None


class TestSignatureBoundaries:
    def test_negation_count_difference(self) -> None:
        assert signatures_differ("não pode faltar", "pode faltar") is True

    def test_same_count_different_negation(self) -> None:
        assert signatures_differ("nunca pode faltar", "jamais pode faltar") is True

    def test_distinguishing_pair_uteis_corridos(self) -> None:
        assert signatures_differ("30 dias úteis", "30 dias corridos") is True

    def test_same_signature_is_false(self) -> None:
        assert signatures_differ("30 dias úteis", "30 dias úteis") is False


class TestEntityTokenBoundaries:
    def test_sentence_initial_capital_is_skipped(self) -> None:
        assert _entity_tokens("Conselho decide.") == set()

    def test_stopword_dropped_mid_sentence_entity_kept(self) -> None:
        assert _entity_tokens("O Conselho decide") == {"Conselho"}

    def test_empty_text(self) -> None:
        assert _entity_tokens("") == set()


class TestNumberExtractionBoundaries:
    def test_empty_text(self) -> None:
        assert extract_numbers_and_dates("") == []

    def test_duplicates_removed(self) -> None:
        assert extract_numbers_and_dates("22 dias e 22 dias") == ["22"]


class TestMutationHardening:
    """Behaviour-level tests that pin the branches cosmic-ray found alive."""

    async def test_nli_mirror_direction_is_alterada(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        nli = FakeNLI(
            results={
                (old, new): NLIResult(label="neutral", score=0.4),
                (new, old): NLIResult(label="entailment", score=0.9),
            }
        )
        assert (await classify_change(old, new, nli)).change_type is (
            ChangeType.ALTERADA_NO_SIGNIFICADO
        )

    async def test_nli_unavailable_in_either_direction(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        for ab_status, ba_status in (
            ("ok", "unavailable"),
            ("unavailable", "ok"),
            ("unavailable", "unavailable"),
        ):
            nli = FakeNLI(
                results={
                    (old, new): NLIResult(label="entailment", score=0.9, nli_status=ab_status),
                    (new, old): NLIResult(label="entailment", score=0.9, nli_status=ba_status),
                }
            )
            result = await classify_change(old, new, nli)
            assert result.nli_available is False
            assert result.nli_status == "unavailable"

    async def test_bidirectional_entailment_is_reformulada(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        result = await classify_change(old, new, _nli_bidirectional_entail())
        assert result.change_type is ChangeType.REFORMULADA_MESMO_SIGNIFICADO

    def test_change_kind_all_boundaries(self) -> None:
        from palimpsesto.temporal.classify import change_kind

        assert change_kind(None, "x") == "added"
        assert change_kind("x", None) == "removed"
        assert change_kind(None, None) == "identical"
        assert change_kind("A", "A") == "identical"
        assert change_kind(" A", "A") == "cosmetic"
        assert change_kind("A", "B") == "modified"

    def test_classification_defaults(self) -> None:
        from palimpsesto.temporal.classify import ChangeClassification

        classification = ChangeClassification(ChangeType.INALTERADA)
        assert classification.output == "inalterada"
        assert classification.nli_available is True
        assert classification.nli_status == "ok"

    def test_signature_equal_lists_are_not_a_difference(self) -> None:
        assert signatures_differ("não pode", "não deve") is False

    def test_signature_negation_order_is_irrelevant(self) -> None:
        assert signatures_differ("nunca não", "não nunca") is False

    def test_signature_reverse_lexicographic_negation(self) -> None:
        assert signatures_differ("jamais pode", "nunca pode") is True

    def test_entity_tokens_boundaries(self) -> None:
        from palimpsesto.temporal.classify import _entity_tokens

        assert _entity_tokens("Conselho") == set()  # start of text
        assert _entity_tokens(". Conselho") == set()  # after a period
        assert _entity_tokens("!Conselho") == set()
        assert _entity_tokens("?   Conselho") == set()
        assert _entity_tokens("«Conselho") == {"Conselho"}
        assert _entity_tokens("O Conselho") == {"Conselho"}
        assert _entity_tokens("em Conselho") == {"Conselho"}
        assert _entity_tokens("A Associação Nacional") == {"Associação", "Nacional"}

    def test_number_words_and_dates(self) -> None:
        assert extract_numbers_and_dates("dois e três") == ["2", "3"]
        assert extract_numbers_and_dates("2024-09-01 e 2024-09-01") == ["2024-09-01"]

    def test_negations_are_lowercased(self) -> None:
        assert extract_negations("NÃO Nunca") == ["não", "nunca"]

    def test_modalities_are_sorted_and_deduplicated(self) -> None:
        from palimpsesto.temporal.classify import extract_modalities

        assert extract_modalities("pode pode deve") == ["deve", "pode"]

    def test_semantic_risk_on_modality_flip(self) -> None:
        from palimpsesto.temporal.classify import _semantic_risk

        assert _semantic_risk("é permitido", "é proibido") is True


class TestMutationHardeningRound2:
    """Pin value comparisons and both list directions."""

    async def test_unavailable_status_never_becomes_reformulada(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        nli = FakeNLI(
            results={
                (old, new): NLIResult(label="entailment", score=0.9, nli_status="ok"),
                (new, old): NLIResult(label="entailment", score=0.9, nli_status="unavailable"),
            }
        )
        result = await classify_change(old, new, nli)
        assert result.change_type is ChangeType.ALTERADA_NO_SIGNIFICADO

    async def test_contradiction_is_not_entailment_under_le(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        for ab, ba in (("contradiction", "entailment"), ("entailment", "contradiction")):
            nli = FakeNLI(
                results={
                    (old, new): NLIResult(label=ab, score=0.9),  # type: ignore[arg-type]
                    (new, old): NLIResult(label=ba, score=0.9),  # type: ignore[arg-type]
                }
            )
            result = await classify_change(old, new, nli)
            assert result.change_type is ChangeType.ALTERADA_NO_SIGNIFICADO

    async def test_reformulated_keeps_labels_and_scores(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        result = await classify_change(old, new, _nli_bidirectional_entail())
        assert result.nli_ab == "entailment" and result.nli_ba == "entailment"
        assert result.nli_ab_score is not None and result.nli_ba_score is not None

    def test_signature_descending_numbers(self) -> None:
        assert signatures_differ("60 dias", "30 dias") is True

    def test_semantic_risk_modality_both_directions(self) -> None:
        from palimpsesto.temporal.classify import _semantic_risk

        assert _semantic_risk("é permitido", "é proibido") is True
        assert _semantic_risk("é proibido", "é permitido") is True

    def test_change_kind_compares_values_not_identity(self) -> None:
        from palimpsesto.temporal.classify import change_kind

        assert change_kind("A-B".replace("-", " "), "A B") == "identical"

    def test_extractors_keep_order_and_all_matches(self) -> None:
        from palimpsesto.temporal.classify import extract_modalities

        assert extract_modalities("proibido permitido") == ["permitido", "proibido"]
        assert extract_negations("não nunca") == ["não", "nunca"]

    def test_entity_tokens_multispace_and_punctuation(self) -> None:
        from palimpsesto.temporal.classify import _entity_tokens

        assert _entity_tokens("?   Conselho") == set()
        assert _entity_tokens("Conselho   Nacional") == {"Nacional"}


class TestMutationHardeningRound3:
    """Pin the survivors that are genuinely distinguishable (not equivalent)."""

    def test_entity_after_leading_whitespace_is_sentence_initial(self) -> None:
        # The scan reaches j == 0 with text[0] whitespace: it must keep going to
        # the start of the text and skip the token (sentence-initial capital).
        assert _entity_tokens(" Conselho decide") == set()
        assert _entity_tokens("  Conselho decide") == set()

    async def test_status_compared_by_equality_not_identity(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        status = "".join(["o", "k"])  # noqa: FLY002 - equal to "ok" but deliberately not interned
        nli = FakeNLI(
            results={
                (old, new): NLIResult(label="entailment", score=0.9, nli_status=status),  # type: ignore[arg-type]
                (new, old): NLIResult(label="entailment", score=0.9, nli_status=status),  # type: ignore[arg-type]
            }
        )
        result = await classify_change(old, new, nli)
        assert result.nli_available is True
        assert result.change_type is ChangeType.REFORMULADA_MESMO_SIGNIFICADO

    async def test_labels_compared_by_equality_not_identity(self) -> None:
        old, new = "O prazo é longo.", "O prazo é extenso."
        label = "".join(["entail", "ment"])  # noqa: FLY002 - equal to "entailment" but not interned
        nli = FakeNLI(
            results={
                (old, new): NLIResult(label=label, score=0.9),  # type: ignore[arg-type]
                (new, old): NLIResult(label=label, score=0.9),  # type: ignore[arg-type]
            }
        )
        result = await classify_change(old, new, nli)
        assert result.change_type is ChangeType.REFORMULADA_MESMO_SIGNIFICADO


class TestCanonicalNumber:
    """Exact canonical forms (fast path must match Decimal semantics)."""

    @pytest.mark.parametrize(
        ("token", "expected"),
        [
            ("007", "7"),
            ("-007", "-7"),
            ("-0", "-0"),
            ("000", "0"),
            ("22.50", "22.5"),
            ("22,5", "22.5"),
            ("-0.5", "-0.5"),
            ("100.0", "100"),
            ("0.0", "0"),
            ("-0.0", "-0"),
            ("1,000", "1000"),
            ("1.000", "1000"),
            ("1.000,50", "1000.5"),
            ("1,234.50", "1234.5"),
            ("2024-9-1", "2024-09-01"),
            ("1/9/2024", "2024-09-01"),
            ("31/02/2024", "2024-02-31"),
            ("50%", "50"),
            ("22,5º", "22.5"),
            ("abc", "abc"),
            (".5", "0.5"),
            (".50", "0.5"),
            ("5.", "5"),
            ("1.2.3", "1.2.3"),
            ("007.x", "007.x"),
        ],
    )
    def test_canonical_forms(self, token: str, expected: str) -> None:
        assert _canonical_number(token) == expected


class TestClassifyHardening:
    """Boundary cases pinning negation counts, keywords, None, kind grading."""

    def test_nfc_normalizes_decomposed_text(self) -> None:
        nfd = unicodedata.normalize("NFD", "férias úteis")
        assert _nfc(nfd) == unicodedata.normalize("NFC", nfd)
        assert normalize_text(nfd) == normalize_text("férias úteis")

    def test_negation_count_differs_both_directions(self) -> None:
        assert signatures_differ("não tem não", "não tem")
        assert signatures_differ("não tem", "não tem não")
        assert signatures_differ("não tem", "nunca tem")

    def test_keyword_inside_word_does_not_fire(self) -> None:
        # "úteis" inside "inúteis" is not a whole-word keyword hit.
        assert not signatures_differ("dias inúteis de trabalho", "dias corridos de trabalho")
        assert signatures_differ("dias úteis de trabalho", "dias corridos de trabalho")

    def test_change_kind_both_none_is_identical(self) -> None:
        assert change_kind(None, None) == "identical"

    @pytest.mark.asyncio
    async def test_classify_both_none_is_inalterada(self) -> None:
        r = await classify_change(None, None, FakeNLI())
        assert r.change_type is ChangeType.INALTERADA
        assert r.change_kind == "identical"

    @pytest.mark.asyncio
    async def test_equal_but_distinct_strings_are_identical(self) -> None:
        a = (b"texto " * 1000).decode()
        b = (b"texto " * 1000).decode()
        assert a == b and a is not b
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.9))
        r = await classify_change(a, b, nli)
        assert r.change_type is ChangeType.INALTERADA
        assert r.change_kind == "identical"
        assert nli.calls == []

    @pytest.mark.asyncio
    async def test_modality_only_flip_is_semantic_risk(self) -> None:
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.9))
        r = await classify_change("Faltar é permitido aqui.", "Faltar é proibido aqui.", nli)
        assert r.change_kind == "semantic_risk"
        r2 = await classify_change("Faltar é proibido aqui.", "Faltar é permitido aqui.", nli)
        assert r2.change_kind == "semantic_risk"

    @pytest.mark.asyncio
    async def test_entity_only_flip_is_semantic_risk(self) -> None:
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.9))
        r = await classify_change("O João faltou ontem.", "O Maria faltou ontem.", nli)
        assert r.change_kind == "semantic_risk"

    @pytest.mark.asyncio
    async def test_plain_rewording_is_modified_kind(self) -> None:
        nli = FakeNLI(default=NLIResult(label="entailment", score=0.9))
        r = await classify_change(
            "O prazo é longo demais.", "O prazo é extenso demais.", nli
        )
        assert r.change_kind == "modified"
