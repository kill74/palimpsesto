"""Tests for the independent change miner (DA2). Synthetic fixtures only."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import yaml
from scripts.data.miner import Candidate, classify, mine_pair, stratify, write_draft

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("O prazo é 30 dias.", "O prazo é 60 dias.", "numeric_change"),
        (
            "A lei entra em vigor em 1 de janeiro.",
            "A lei entra em vigor em 1 de março.",
            "date_change",
        ),
        ("O trabalhador não tem direito.", "O trabalhador tem direito.", "negation_flip"),
        ("O uso é proibido.", "O uso é permitido.", "modality_change"),
        ("A Associação decide.", "O Conselho decide.", "entity_swap"),
        ("Texto-base do artigo primeiro.", "", "deletion"),
        ("", "Texto novo adicionado ao artigo.", "addition"),
        ("O prazo é de trinta dias.", "O prazo é de trinta dias úteis.", "rewording_only"),
    ],
)
def test_classify_change_types(before: str, after: str, expected: str) -> None:
    """Each documented change type is detected with simple rules."""
    assert classify(before, after) == expected


def test_portuguese_negation_and_modality_edges() -> None:
    """PT-PT negation/modality edge cases are handled transparently."""
    assert classify("É obrigatório.", "Não é obrigatório.") == "negation_flip"
    assert classify("Pode ser requerido.", "Deve ser requerido.") == "modality_change"
    assert (
        classify(
            "É proibido fumar.",
            "É permitido fumar.",
        )
        == "modality_change"
    )
    assert classify("Nunca foi aplicado.", "Foi aplicado.") == "negation_flip"


def _long(text: str) -> str:
    return f"{text} na redação do artigo primeiro desta proposta."


def test_mine_pair_provenance_and_labels() -> None:
    """Every candidate has provenance and an unverified auto-proposed label."""
    cands = mine_pair(
        _long("O prazo é 30 dias."),
        _long("O prazo é 60 dias."),
        doc_id="wiki:1",
        old_rev="1",
        new_rev="2",
        evidence_extra={"edit_summary": "correção", "permalink": "https://x/2"},
    )
    assert cands
    cand = cands[0]
    assert cand.label_source == "auto_proposed"
    assert cand.verified is False and cand.annotator is None
    assert cand.evidence["old_revision"] == "1"
    assert cand.evidence["permalink"] == "https://x/2"
    assert cand.change_type == "numeric_change"


def test_stratify_is_deterministic() -> None:
    """Same seed -> same sample; caps honoured."""
    pool = [
        Candidate(
            f"c{i}",
            "a" * 30,
            "b" * 30,
            "wiki:1",
            ("1", "2"),
            "numeric_change" if i % 2 else "date_change",
            {"x": "y"},
            "contradiction",
        )
        for i in range(50)
    ]
    assert stratify(pool, 20, 42) == stratify(pool, 20, 42)
    assert len(stratify(pool, 20, 42)) == 20
    assert stratify(pool, 20, 43) != stratify(pool, 20, 42)


def test_draft_never_contains_human_verified(tmp_path: Path) -> None:
    """Schema-level guard: miner output cannot claim a human label."""
    cand = Candidate(
        "c1", "a" * 30, "b" * 30, "wiki:1", ("1", "2"), "date_change", {"x": "y"}, "contradiction"
    )
    path = tmp_path / "candidates.draft.yaml"
    write_draft([cand], path, seed=42, strata={"date_change": 1})
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["items"][0]["label_source"] == "auto_proposed"
    assert data["items"][0]["verified"] is False
    assert data["items"][0]["annotator"] is None
    assert "human_verified" not in path.read_text(encoding="utf-8")


def test_miner_does_not_import_project_aligner_or_nli() -> None:
    """Leakage guard: miner must not import the system under test."""
    source = (ROOT / "scripts/data/miner.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
    forbidden = {"palimpsesto.temporal.align", "palimpsesto.llm.nli", "palimpsesto.contradictions"}
    assert not (imported & forbidden), imported & forbidden
