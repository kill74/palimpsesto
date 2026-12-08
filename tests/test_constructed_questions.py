"""Tests for the constructed QA pipeline (DA3). Synthetic fixtures only."""

from __future__ import annotations

from pathlib import Path

import yaml
from scripts.data.build_questions import build


def test_constructed_questions_are_verifiable(tmp_path: Path) -> None:
    """Gold spans reconstruct from stored versions; unanswerable is absent."""
    root = tmp_path / "repo"
    (root / "data/normalized/wiki:1").mkdir(parents=True)
    v1 = "# Doc\nO prazo é 30 dias para todos os funcionários. Texto estável e suficiente."
    v2 = "# Doc\nO prazo é 60 dias para todos os funcionários. Texto estável e suficiente. Novo parágrafo."
    p1 = root / "data/normalized/wiki:1/v1.md"
    p2 = root / "data/normalized/wiki:1/v2.md"
    p1.write_text(v1, encoding="utf-8")
    p2.write_text(v2, encoding="utf-8")
    manifest = {
        "version": 1,
        "entries": [
            {
                "doc_id": "wiki:1",
                "revision_id": "1",
                "valid_from": "2020-01-01",
                "local_path": "data/normalized/wiki:1/v1.md",
            },
            {
                "doc_id": "wiki:1",
                "revision_id": "2",
                "valid_from": "2021-01-01",
                "local_path": "data/normalized/wiki:1/v2.md",
            },
        ],
    }
    (root / "data/manifest.yaml").write_text(yaml.safe_dump(manifest), encoding="utf-8")
    result = build(root, target=20, seed=42)
    data = yaml.safe_load(
        (root / "data/benchmark/questions.draft.yaml").read_text(encoding="utf-8")
    )
    assert data["questions"]
    assert all(q["label_source"] == "constructed" for q in data["questions"])
    assert all(q["synthetic"] is False for q in data["questions"])
    assert any(q["answerable"] is False for q in data["questions"])
    paths = {str(e["revision_id"]): root / e["local_path"] for e in manifest["entries"]}
    for q in data["questions"]:
        if q["answerable"]:
            span = q["answer_span"]
            from scripts.data.build_questions import cleaned_text

            text = cleaned_text(paths[str(span["version_id"])].read_text(encoding="utf-8"))
            assert text[int(span["start"]) : int(span["end"])] == span["text"]
    assert result["written"] <= 20


def test_never_writes_questions_yaml(tmp_path: Path) -> None:
    """Only the draft file is written; no gold questions file is produced."""
    root = tmp_path / "empty"
    (root / "data").mkdir(parents=True)
    (root / "data/manifest.yaml").write_text(
        yaml.safe_dump({"version": 1, "entries": []}), encoding="utf-8"
    )
    build(root, target=10, seed=42)
    assert not (root / "data/benchmark/questions.yaml").exists()
    assert (root / "data/benchmark/questions.draft.yaml").exists()


def _fixture(root: Path) -> None:
    (root / "data/normalized/wiki:1").mkdir(parents=True, exist_ok=True)
    versions = {
        "v1.md": "# Doc\nO prazo é 30 dias para todos os funcionários. Texto estável e suficiente.",
        "v2.md": "# Doc\nO prazo é 60 dias para todos os funcionários. Texto estável e suficiente. Novo parágrafo.",
    }
    entries = []
    for i, (name, text) in enumerate(versions.items()):
        (root / "data/normalized/wiki:1" / name).write_text(text, encoding="utf-8")
        entries.append(
            {
                "doc_id": "wiki:1",
                "revision_id": str(i + 1),
                "valid_from": f"202{i}-01-01",
                "local_path": f"data/normalized/wiki:1/{name}",
            }
        )
    (root / "data/manifest.yaml").write_text(
        yaml.safe_dump({"version": 1, "entries": entries}), encoding="utf-8"
    )


def test_mechanical_checks_hold_in_draft(tmp_path: Path) -> None:
    """No answer leakage, unique spans and a recorded deterministic summary."""
    from scripts.data.build_questions import (
        answer_leaks,
        cleaned_text,
        count_occurrences,
    )

    root = tmp_path / "repo"
    _fixture(root)
    build(root, target=20, seed=42)
    data = yaml.safe_load(
        (root / "data/benchmark/questions.draft.yaml").read_text(encoding="utf-8")
    )
    checks = data["deterministic_checks"]
    assert checks["dropped"] == sum(checks["by_reason"].values())
    manifest = yaml.safe_load((root / "data/manifest.yaml").read_text(encoding="utf-8"))
    texts = {
        str(e["revision_id"]): cleaned_text((root / e["local_path"]).read_text(encoding="utf-8"))
        for e in manifest["entries"]
    }
    for q in data["questions"]:
        assert not answer_leaks(q["text"], q["gold_answer"])
        if q["answerable"]:
            span = q["answer_span"]
            assert count_occurrences(texts[str(span["version_id"])], span["text"]) == 1


def test_build_is_deterministic_by_seed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _fixture(root)
    first = build(root, target=20, seed=7)
    draft = (root / "data/benchmark/questions.draft.yaml").read_text(encoding="utf-8")
    second = build(root, target=20, seed=7)
    assert first["written"] == second["written"]
    assert draft == (root / "data/benchmark/questions.draft.yaml").read_text(encoding="utf-8")


def test_leakage_and_masking_units() -> None:
    from scripts.data.build_questions import (
        answer_leaks,
        count_masked_occurrences,
        mask_number,
    )

    assert answer_leaks("A versão em vigor em 2019 diz …", "1962") is False
    assert answer_leaks("O total foi 1962 em …", "1962") is True
    masked = mask_number("Foi criada em 1962.", "1962")
    assert masked == "Foi criada em ____."
    assert count_masked_occurrences("Foi criada em 1962.", masked) == 1
    assert count_masked_occurrences("Foi criada em 1962. Foi criada em 1999.", masked) == 2
