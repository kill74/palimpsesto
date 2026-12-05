"""Tests for the data-acquisition layer (DA0/DA1). No live network in CI."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from scripts.data.build_corpus import verify
from scripts.data.client import PoliteClient, PoliteClientError
from scripts.data.manifest import (
    REQUIRED_FIELDS,
    ManifestError,
    validate_entry,
    validate_manifest,
)
from scripts.data.pii import scan_pii
from scripts.data.selection import select_documents


def _entry(**overrides: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "source": "eurlex",
        "url": "https://eur-lex.europa.eu/legal-content/PT/TXT/?uri=CELEX:32016R0679",
        "revision_id": "02016R0679-20160504",
        "retrieved_at": datetime.now(UTC).isoformat(),
        "licence": "CC BY 4.0",
        "attribution": "European Union, EUR-Lex, CELEX:32016R0679",
        "sha256": hashlib.sha256(b"x").hexdigest(),
        "language_variant": "pt-pt",
        "pii_scan": {"clean": True, "flags": 0},
    }
    entry.update(overrides)
    return entry


def test_valid_entry_passes() -> None:
    """A complete entry is accepted."""
    assert validate_entry(_entry()) is None


@pytest.mark.parametrize("field", sorted(REQUIRED_FIELDS))
def test_missing_field_rejected(field: str) -> None:
    """Every required field is enforced."""
    entry = _entry()
    del entry[field]
    with pytest.raises(ManifestError, match=field):
        validate_entry(entry)


def test_bad_sha256_rejected() -> None:
    """`sha256` must be a 64-char hex digest."""
    with pytest.raises(ManifestError, match="sha256"):
        validate_entry(_entry(sha256="not-a-hash"))


def test_bad_variant_rejected() -> None:
    """Only tagged PT-PT data is allowed into the corpus."""
    with pytest.raises(ManifestError, match="language_variant"):
        validate_entry(_entry(language_variant="pt-br"))


def test_manifest_requires_version_and_entries() -> None:
    """Manifest-level validation enforces `version` and a non-empty list."""
    with pytest.raises(ManifestError):
        validate_manifest({"entries": []})
    assert validate_manifest({"version": 1, "entries": [_entry()]}) is None


# ---------- PII scanner ----------


def test_pii_email_and_phone_detected() -> None:
    """Synthetic e-mail and phone number are flagged."""
    text = "Contacte os recursos humanos: rh@example.com ou +351 912 345 678."
    flags = scan_pii(text)
    assert any(f.kind == "email" for f in flags)
    assert any(f.kind == "phone" for f in flags)


def test_pii_nif_checksum() -> None:
    """Only a 9-digit NIF with a valid checksum is flagged."""
    # 123456789: check digit = (9*2+8*3+7*4+6*5+5*6+4*7+3*8+2*9) % 11 = 3 -> valid
    assert any(f.kind == "nif" for f in scan_pii("NIF 123456789."))
    # 123456780 fails the checksum -> not a NIF (still a plain 9-digit number, ignored)
    assert not any(f.kind == "nif" for f in scan_pii("NIF 123456780."))


def test_pii_iban_detected() -> None:
    """A synthetic PT IBAN is flagged; clean legislation text is not."""
    assert any(f.kind == "iban" for f in scan_pii("IBAN PT50 0002 0123 1234 5678 9015 4."))
    assert scan_pii("Todo o trabalhador tem direito a férias anuais.") == []


# ---------- deterministic seeded selection ----------


def test_seeded_selection_is_deterministic() -> None:
    """Same seed + same candidates -> same selection; bounded by n."""
    candidates = [{"id": f"doc-{i}", "source": "eurlex", "amendments": i % 5} for i in range(40)]
    a = select_documents(candidates, n=10, seed=42)
    b = select_documents(candidates, n=10, seed=42)
    assert a == b
    assert len(a) == 10
    assert len({d["id"] for d in a}) == 10
    assert select_documents(candidates, n=10, seed=43) != a


def test_verify_detects_drift_and_is_idempotent(tmp_path: Path) -> None:
    """Hash match => no-op; changed/missing content => explicit error."""
    import hashlib

    import yaml

    root = tmp_path
    target = root / "data/normalized/doc.md"
    target.parent.mkdir(parents=True)
    target.write_text("conteúdo", encoding="utf-8")
    (root / "data/manifest.yaml").write_text(
        yaml.safe_dump(
            {
                "version": 1,
                "entries": [
                    {
                        "local_path": "data/normalized/doc.md",
                        "sha256": hashlib.sha256("conteúdo".encode()).hexdigest(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    assert verify(root)["status"] == "no-op"
    target.write_text("conteúdo alterado", encoding="utf-8")
    with pytest.raises(RuntimeError, match="drift"):
        verify(root)


# ---------- polite HTTP client ----------


def _client(**kwargs: object) -> PoliteClient:
    options: dict[str, object] = {
        "contact": "test@example.invalid",
        "min_interval": 0.0,
        "max_retries": 2,
        "backoff_base": 0.0,
        "cache_dir": None,
    }
    options.update(kwargs)
    return PoliteClient(
        contact=str(options["contact"]),
        min_interval=float(options["min_interval"]),
        max_retries=int(options["max_retries"]),
        backoff_base=float(options["backoff_base"]),
        cache_dir=options["cache_dir"],  # type: ignore[arg-type]
    )


@respx.mock
def test_client_sets_identifying_user_agent() -> None:
    """Every request carries the configured identifying User-Agent."""
    route = respx.get("https://eur-lex.europa.eu/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *")
    )
    with _client() as client:
        client.get("https://eur-lex.europa.eu/robots.txt")
    request = route.calls[0].request
    assert "Palimpsesto-DataFetch" in request.headers["user-agent"]
    assert "test@example.invalid" in request.headers["user-agent"]


@respx.mock
def test_client_honors_retry_after() -> None:
    """A 429 with Retry-After is retried; no exception is suppressed."""
    route = respx.get("https://example.org/x").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, text="ok"),
        ]
    )
    with _client() as client:
        response = client.get("https://example.org/x")
    assert response.text == "ok"
    assert route.call_count == 2


@respx.mock
def test_client_retries_5xx_then_raises() -> None:
    """Persistent server errors raise a real error (never `|| true`)."""
    respx.get("https://example.org/x").mock(return_value=httpx.Response(503))
    with _client() as client, pytest.raises(PoliteClientError):
        client.get("https://example.org/x")


@respx.mock
def test_client_etag_cache_avoids_second_fetch(tmp_path: Path) -> None:
    """A 304 reuses the cached body and records the revision id."""
    route = respx.get("https://example.org/x").mock(
        side_effect=[
            httpx.Response(200, text="body", headers={"ETag": '"abc"'}),
            httpx.Response(304, headers={"ETag": '"abc"'}),
        ]
    )
    with _client(cache_dir=tmp_path) as client:
        assert client.get("https://example.org/x").text == "body"
        assert client.get("https://example.org/x").text == "body"
    assert route.call_count == 2
