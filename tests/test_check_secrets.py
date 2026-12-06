"""Tests for the pattern-based secret scanner (synthetic fixtures)."""

from __future__ import annotations

from scripts.check_secrets import scan_text


def test_detects_common_secret_shapes() -> None:
    text = (
        "aws = " + "AKIA" + "IOSFODNN7EXAMPLE" + "\n"
        "gh = " + "ghp_" + "a" * 36 + "\n"
        "jwt = " + "eyJhbGciOiJIUzI1NiJ9" + "." + "eyJzdWIiOiIxIn0" + "." + "abcdefghijk" + "\n"
        "-----BEGIN RSA " + "PRIVATE KEY-----" + "\n"
    )
    kinds = {k for k, _ in scan_text(text)}
    assert {"aws_access_key", "github_token", "jwt_like", "private_key"} <= kinds


def test_clean_text_has_no_findings() -> None:
    assert scan_text("api_key = os.environ['PALIMPSESTO_API_KEY']  # from env\n") == []
    assert scan_text("PALIMPSESTO_API_KEY=abc123 (dev placeholder)\n") == []
