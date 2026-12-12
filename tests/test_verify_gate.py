"""Tests for the human-gate verifiers (scripts/verify_gate.py).

Every verifier must be NOT_VERIFIED by default, must never PASS without a real
check, and must refuse LLM annotator ids.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verify_gate.py"

# Environment variables that would make a verifier attempt a real check.
GATE_ENV = (
    "PALIMPSESTO_DATABASE_URL",
    "PALIMPSESTO_REQUIRE_RLS",
    "PALIMPSESTO_OIDC_ISSUER",
    "PALIMPSESTO_OIDC_AUDIENCE",
    "PALIMPSESTO_OIDC_JWKS_URL",
    "PALIMPSESTO_VERIFY_TOKEN",
    "SOURCE_URL",
    "ADMIN_URL",
    "TENANT",
    "VERIFY_TLS_HOST",
    "PALIMPSESTO_GRAPH_TOKEN",
    "PALIMPSESTO_GRAPH_SITE_ID",
    "PALIMPSESTO_GRAPH_DRIVE_ID",
)


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in GATE_ENV}


def _run(gate: str, *extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), gate, *extra],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=_clean_env(),
        check=False,
    )


@pytest.mark.parametrize(
    "gate",
    [
        "b8_annotations",
        "second_reviewer",
        "question_review",
        "licences",
        "oidc_idp",
        "prod_db_role",
        "tls_domain",
        "prod_restore",
        "sharepoint",
    ],
)
def test_every_gate_is_not_verified_by_default(gate: str, tmp_path: Path) -> None:
    result = _run(gate, "--root", str(tmp_path))
    assert result.returncode == 3, result.stdout + result.stderr
    assert "[NOT_VERIFIED]" in result.stdout


def _write_state(root: Path, profile: str, annotator: str, n: int) -> None:
    path = root / f"data/annotations/state.{profile}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    reviews = {
        f"c-{i:03d}": {
            "label": "contradiction" if i % 2 else "neutral",
            "annotator": annotator,
            "date": "2026-12-08",
        }
        for i in range(n)
    }
    path.write_text(json.dumps({"profile": profile, "reviews": reviews}), encoding="utf-8")


def test_human_progress_passes_with_40_human_pairs(tmp_path: Path) -> None:
    _write_state(tmp_path, "reviewer1", "ana", 40)
    gold = tmp_path / "benchmark/data/contradiction_gold.yaml"
    gold.parent.mkdir(parents=True, exist_ok=True)
    gold.write_text(
        yaml.safe_dump(
            {
                "pairs": [
                    {
                        "id": f"c-{i:03d}",
                        "label_source": "human_verified",
                        "annotator": "ana",
                        "date": "2026-12-08",
                        "synthetic": False,
                        "text_a": "a",
                        "text_b": "b",
                        "gold_label": "contradiction" if i % 2 else "neutral",
                    }
                    for i in range(40)
                ]
            }
        ),
        encoding="utf-8",
    )
    result = _run("b8_annotations", "--root", str(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "40 human_verified" in result.stdout


def test_human_progress_refuses_llm_ids(tmp_path: Path) -> None:
    _write_state(tmp_path, "reviewer1", "llm:qwen", 40)
    result = _run("b8_annotations", "--root", str(tmp_path))
    assert result.returncode == 1
    assert "LLM ids cannot count" in result.stdout


def test_kappa_requires_two_humans_and_computes(tmp_path: Path) -> None:
    _write_state(tmp_path, "reviewer1", "ana", 4)
    _write_state(tmp_path, "reviewer2", "rui", 4)
    result = _run("second_reviewer", "--root", str(tmp_path), "--profile", "reviewer2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "kappa" in result.stdout


def test_kappa_refuses_llm_second_reviewer(tmp_path: Path) -> None:
    _write_state(tmp_path, "reviewer1", "ana", 4)
    _write_state(tmp_path, "reviewer2", "llm:qwen", 4)
    result = _run("second_reviewer", "--root", str(tmp_path), "--profile", "reviewer2")
    assert result.returncode == 1


def _draft(root: Path, n: int = 2) -> None:
    path = root / "data/benchmark/questions.draft.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(
            {
                "questions": [
                    {"id": f"q-{i}", "text": f"Pergunta {i}?", "gold_answer": str(i)}
                    for i in range(n)
                ]
            }
        ),
        encoding="utf-8",
    )


def test_question_review_needs_every_decision(tmp_path: Path) -> None:
    _draft(tmp_path)
    (tmp_path / "data/benchmark/questions.review.yaml").write_text(
        yaml.safe_dump({"decisions": {"q-0": {"decision": "accept", "reviewer": "ana"}}}),
        encoding="utf-8",
    )
    result = _run("question_review", "--root", str(tmp_path))
    assert result.returncode == 3
    assert "q-1" in result.stdout


def test_question_review_builds_only_reviewed_items(tmp_path: Path) -> None:
    _draft(tmp_path)
    (tmp_path / "data/benchmark/questions.review.yaml").write_text(
        yaml.safe_dump(
            {
                "decisions": {
                    "q-0": {"decision": "accept", "reviewer": "ana"},
                    "q-1": {"decision": "reject", "reviewer": "ana"},
                }
            }
        ),
        encoding="utf-8",
    )
    result = _run("question_review", "--root", str(tmp_path))
    assert result.returncode == 0, result.stdout + result.stderr
    built = yaml.safe_load((tmp_path / "data/benchmark/questions.yaml").read_text(encoding="utf-8"))
    assert built["n_items"] == 1
    assert built["questions"][0]["review_status"] == "human_reviewed"
    assert "human_verified" not in (tmp_path / "data/benchmark/questions.yaml").read_text(
        encoding="utf-8"
    )


def test_licence_check_enforces_evidence(tmp_path: Path) -> None:
    path = tmp_path / "docs/data/LICENCE_DECISIONS.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"sources": {"DRE": {"decision": "pending"}}}), encoding="utf-8")
    assert _run("licences", "--root", str(tmp_path)).returncode == 3
    path.write_text(yaml.safe_dump({"sources": {"DRE": {"decision": "approve"}}}), encoding="utf-8")
    assert _run("licences", "--root", str(tmp_path)).returncode == 1
    path.write_text(
        yaml.safe_dump(
            {
                "sources": {
                    "DRE": {
                        "decision": "approve",
                        "evidence_url": "https://example.org/terms",
                        "date": "2026-12-08",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    assert _run("licences", "--root", str(tmp_path)).returncode == 0


def test_unreachable_database_fails_not_skips() -> None:
    result = _run("prod_db_role", "--database-url", "postgresql+asyncpg://u:p@127.0.0.1:1/db")
    assert result.returncode == 1
    assert "[FAIL]" in result.stdout


def test_unreachable_tls_host_fails() -> None:
    result = _run("tls_domain", "--host", "127.0.0.1")
    assert result.returncode == 1
    assert "[FAIL]" in result.stdout


def test_oidc_mock_idp(monkeypatch: pytest.MonkeyPatch) -> None:
    import respx
    from httpx import Response

    monkeypatch.setenv("PALIMPSESTO_OIDC_ISSUER", "https://idp.example")
    monkeypatch.setenv("PALIMPSESTO_OIDC_AUDIENCE", "palimpsesto")
    monkeypatch.setenv("PALIMPSESTO_OIDC_JWKS_URL", "https://idp.example/jwks")
    monkeypatch.delenv("PALIMPSESTO_VERIFY_TOKEN", raising=False)
    from scripts.verify_gate import gate_oidc

    args = argparse.Namespace()
    with respx.mock:
        respx.get("https://idp.example/.well-known/openid-configuration").mock(
            return_value=Response(
                200, json={"issuer": "https://idp.example", "jwks_uri": "https://idp.example/jwks"}
            )
        )
        respx.get("https://idp.example/jwks").mock(
            return_value=Response(
                200, json={"keys": [{"kty": "RSA", "kid": "k", "n": "x", "e": "AQAB"}]}
            )
        )
        with pytest.raises(SystemExit) as exc:
            gate_oidc(args)
    # Discovery+JWKS alone no longer PASSes: without a token to check
    # claims against the gate is NOT_VERIFIED (exit 3).
    assert exc.value.code == 3
