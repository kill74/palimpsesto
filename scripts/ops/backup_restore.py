"""Backup + automated local restore drill (package 2).

Real drill: `pg_dump` -> restore into a scratch database -> verify the
Alembic head, row counts and a content-hash checksum match the source ->
verify RLS still isolates tenants -> drop the scratch DB.

Timings are labelled **local, not prod RPO/RTO**: they measure this machine,
not a production recovery objective. Production PITR/restore stays a human
gate (see docs/ops/backup-restore.md).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def _env(password: str) -> dict[str, str]:
    return {**os.environ, "PGPASSWORD": password}


def classify_restore_errors(stderr: str) -> tuple[list[str], list[str]]:
    """Split pg_restore stderr into (benign, unexpected) error lines.

    A newer client may emit SETs the server does not know (e.g.
    `transaction_timeout` on PG16); the summary line is ignored. Anything
    else is unexpected and must fail the drill.

    Args:
        stderr: pg_restore standard error.

    Returns:
        (benign_warnings, unexpected_errors)
    """
    benign: list[str] = []
    unexpected: list[str] = []
    for line in stderr.splitlines():
        low = line.lower()
        if "error" not in low:
            continue
        if (
            'unrecognized configuration parameter "transaction_timeout"' in line
            or "SET transaction_timeout" in line
        ):
            benign.append(line.strip())
            continue
        if "errors ignored on restore" in low:
            continue  # summary of the tolerated SET error
        unexpected.append(line.strip())
    return benign, unexpected


def sha256_file(path: Path) -> str:
    """SHA-256 of the dump bytes (integrity of the backup artifact)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _psql(url: str, sql: str, *, database: str | None = None) -> str:
    parts = urlsplit(url)
    password = parts.password or ""
    target = database or parts.path.lstrip("/")
    command = [
        "psql",
        "-h",
        parts.hostname or "localhost",
        "-p",
        str(parts.port or 5432),
        "-U",
        parts.username or "postgres",
        "-d",
        target,
        "-tAc",
        sql,
    ]
    result = subprocess.run(  # noqa: S603
        command, check=True, capture_output=True, text=True, env=_env(password)
    )
    return result.stdout.strip()


def _scalar(url: str, sql: str) -> Any:
    out = _psql(url, sql)
    return int(out) if out.lstrip("-").isdigit() else out


def backup(source_url: str, dump_path: Path) -> dict[str, Any]:
    """`pg_dump -Fc` the source database; return size/checksum/timing."""
    start = time.perf_counter()
    parts = urlsplit(source_url)
    dump_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # noqa: S603
        ["pg_dump", "--dbname", source_url, "-Fc", "-f", str(dump_path)],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
        env=_env(parts.password or ""),
    )
    seconds = round(time.perf_counter() - start, 2)
    return {
        "dump": str(dump_path),
        "sha256": sha256_file(dump_path),
        "bytes": dump_path.stat().st_size,
        "backup_seconds": seconds,
        "timing_note": "local machine, not prod RPO/RTO",
    }


def pick_tenant(requested: str, available: list[str]) -> str:
    """Tenant used for the RLS check: requested if it has rows, else the largest.

    Args:
        requested: Tenant passed on the command line.
        available: Tenant ids present in the restored DB, largest first.

    Returns:
        A tenant that can actually prove isolation (or `requested` if none).
    """
    return requested if requested in available else (available[0] if available else requested)


def _verify_rls(app_url_builder: Any, tenant: str, available: list[str]) -> dict[str, Any]:
    app_url = app_url_builder()
    effective = pick_tenant(tenant, available)
    quoted = effective.replace("'", "''")

    def last_int(output: str) -> int:
        lines = [line for line in output.splitlines() if line.strip()]
        return int(lines[-1]) if lines else 0

    # SET prints a command tag before the count -> take the last line.
    with_tenant = last_int(
        _psql(app_url, f"SET app.tenant_id = '{quoted}'; SELECT count(*) FROM documents;")
    )
    without = last_int(_psql(app_url, "SELECT count(*) FROM documents;"))
    return {
        "tenant": effective,
        "requested_tenant": tenant,
        "rows_with_tenant": with_tenant,
        "rows_without_tenant": without,
    }


def restore_drill(
    source_url: str,
    admin_url: str,
    app_role_url: str,
    *,
    workdir: Path,
    tenant: str = "benchmark",
) -> dict[str, Any]:
    """Run the full drill and return a report with real timings.

    Args:
        source_url: Superuser URL of the database to back up.
        admin_url: URL to `postgres` (or any DB) for CREATE/DROP DATABASE.
        app_role_url: App-role URL template with `{dbname}` for the scratch DB.
        workdir: Directory for the dump artifact.
        tenant: Tenant used for the RLS check.

    Returns:
        Report dict (never claims production RPO/RTO).
    """
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    drill_db = f"palimpsesto_drill_{stamp}"
    dump_path = workdir / f"{drill_db}.dump"
    source_parts = urlsplit(source_url)
    drill_url = source_url.rsplit("/", 1)[0] + f"/{drill_db}"

    report: dict[str, Any] = {"drill_db": drill_db, "tenant": tenant}
    report.update(backup(source_url, dump_path))

    # reference snapshot from the source
    source_docs = _scalar(source_url, "SELECT count(*) FROM documents;")
    source_versions = _scalar(source_url, "SELECT count(*) FROM document_versions;")
    source_hash = _psql(
        source_url,
        "SELECT coalesce(md5(string_agg(content_hash, '' ORDER BY id)), '') FROM document_versions;",
    )

    created = False
    try:
        _psql(admin_url, f'CREATE DATABASE "{drill_db}";', database="postgres")
        created = True
        restore_start = time.perf_counter()
        restored = subprocess.run(  # noqa: S603
            ["pg_restore", "--dbname", drill_url, "--no-owner", str(dump_path)],  # noqa: S607
            check=False,
            capture_output=True,
            text=True,
            env=_env(source_parts.password or ""),
        )
        restore_seconds = round(time.perf_counter() - restore_start, 2)
        # A newer client may emit SETs the server does not know (e.g.
        # transaction_timeout on PG16). Tolerate ONLY that known-benign case;
        # the data checks below catch any real restore error.
        restore_warnings, unexpected = classify_restore_errors(restored.stderr)
        if restored.returncode != 0 and unexpected:
            raise RuntimeError(f"pg_restore failed: {unexpected[0]}")

        verify_start = time.perf_counter()
        # 1) migrations at head
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
        head = ScriptDirectory.from_config(cfg).get_current_head()
        restored_rev = _psql(drill_url, "SELECT version_num FROM alembic_version;")
        # 2) row + hash match
        drill_docs = _scalar(drill_url, "SELECT count(*) FROM documents;")
        drill_versions = _scalar(drill_url, "SELECT count(*) FROM document_versions;")
        drill_hash = _psql(
            drill_url,
            "SELECT coalesce(md5(string_agg(content_hash, '' ORDER BY id)), '') FROM document_versions;",
        )
        # 3) RLS still effective for the app role
        _psql(drill_url, f'GRANT CONNECT ON DATABASE "{drill_db}" TO app;', database="postgres")
        _psql(
            drill_url,
            "GRANT USAGE ON SCHEMA public TO app; GRANT SELECT ON ALL TABLES IN SCHEMA public TO app;",
        )
        tenants = [
            line
            for line in _psql(
                drill_url,
                "SELECT tenant_id FROM documents GROUP BY tenant_id ORDER BY count(*) DESC;",
            ).splitlines()
            if line.strip()
        ]
        rls = _verify_rls(lambda: app_role_url.format(dbname=drill_db), tenant, tenants)
        verify_seconds = round(time.perf_counter() - verify_start, 2)

        checks = {
            "migration_head_matches": restored_rev == head,
            "documents_match": drill_docs == source_docs,
            "versions_match": drill_versions == source_versions,
            "content_hash_matches": drill_hash == source_hash,
            "rls_isolates": rls["rows_without_tenant"] == 0 and rls["rows_with_tenant"] > 0,
        }
        report.update(
            {
                "restored_revision": restored_rev,
                "expected_head": head,
                "source": {
                    "documents": source_docs,
                    "versions": source_versions,
                    "hash": source_hash,
                },
                "restored": {
                    "documents": drill_docs,
                    "versions": drill_versions,
                    "hash": drill_hash,
                },
                "rls": rls,
                "checks": checks,
                "passed": all(checks.values()),
                "restore_seconds": restore_seconds,
                "verify_seconds": verify_seconds,
                "restore_warnings": restore_warnings,
                "timing_note": "local machine, not prod RPO/RTO",
            }
        )
    finally:
        if created:
            _psql(admin_url, f'DROP DATABASE IF EXISTS "{drill_db}";', database="postgres")
    return report


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--admin-url", required=True)
    parser.add_argument(
        "--app-role-url", default="postgresql://app:app_dev@localhost:5432/{dbname}"
    )
    parser.add_argument("--workdir", default="/tmp/opencode/backup")
    parser.add_argument("--tenant", default="benchmark")
    args = parser.parse_args()
    report = restore_drill(
        args.source_url,
        args.admin_url,
        args.app_role_url,
        workdir=Path(args.workdir),
        tenant=args.tenant,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(0 if report.get("passed") else 1)


if __name__ == "__main__":
    main()
