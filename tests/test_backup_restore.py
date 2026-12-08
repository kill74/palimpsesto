"""Unit tests for backup/restore helpers (no database)."""

from __future__ import annotations

from pathlib import Path

from scripts.ops.backup_restore import classify_restore_errors, pick_tenant, sha256_file


def test_sha256_file(tmp_path: Path) -> None:
    import hashlib

    path = tmp_path / "dump.bin"
    path.write_bytes(b"conteudo")
    assert sha256_file(path) == hashlib.sha256(b"conteudo").hexdigest()
    before = sha256_file(path)
    path.write_bytes(b"outro")
    assert sha256_file(path) != before


def test_classify_restore_errors_tolerates_only_known_set() -> None:
    stderr = (
        "pg_restore: error: could not execute query: ERROR:  unrecognized configuration "
        'parameter "transaction_timeout"\n'
        "Command was: SET transaction_timeout = 0;\n"
        "pg_restore: warning: errors ignored on restore: 1\n"
    )
    benign, unexpected = classify_restore_errors(stderr)
    assert benign and not unexpected


def test_pick_tenant_prefers_requested_then_largest() -> None:
    assert pick_tenant("default", ["other", "default"]) == "default"
    assert pick_tenant("benchmark", ["default", "outro"]) == "default"  # empty -> largest
    assert pick_tenant("benchmark", []) == "benchmark"  # nothing to verify against


def test_classify_restore_errors_flags_real_errors() -> None:
    stderr = (
        'pg_restore: error: could not execute query: ERROR:  relation "documents" does not exist\n'
    )
    benign, unexpected = classify_restore_errors(stderr)
    assert not benign and unexpected
