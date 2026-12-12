"""Alembic environment configuration."""

from __future__ import annotations

import logging
import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool, text

audit_logger = logging.getLogger("palimpsesto.audit")

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from palimpsesto.db.models import Base  # noqa: E402

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Resolve the migration URL: DATABASE_URL wins, then the app's own
# PALIMPSESTO_DATABASE_URL (read directly -- Settings would also work
# but importing it builds data dirs), then fail loudly. There is NO
# hardcoded credential default: silently migrating as the dev
# superuser produced tables owned by `palimpsesto` that the `app`
# role could not even read.
database_url = os.environ.get("DATABASE_URL") or os.environ.get("PALIMPSESTO_DATABASE_URL") or None
if not database_url:
    # Fall back to the app settings value (which itself defaults to
    # the documented dev URL) only when explicitly opted in for local
    # development; production-shaped runs must name a target.
    if os.environ.get("PALIMPSESTO_ALEMBIC_ALLOW_DEFAULT_URL") == "1":
        from palimpsesto.config import settings as _app_settings

        database_url = _app_settings.database_url
    else:
        raise RuntimeError(
            "Alembic: no database URL configured — set DATABASE_URL or "
            "PALIMPSESTO_DATABASE_URL (or PALIMPSESTO_ALEMBIC_ALLOW_DEFAULT_URL=1 "
            "for local dev)"
        )
# Convert async URL to sync for Alembic
sync_url = database_url.replace("+asyncpg", "+psycopg2").replace(
    "postgresql+psycopg2", "postgresql+psycopg2"
)
config.set_main_option("sqlalchemy.url", sync_url)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


# Migration-created indexes that the ORM deliberately does not declare
# (perf-tuned in migrations 001/003/006/007/008). Model-declared
# indexes (idx_dv_tenant_known_from, ix_contradictions_*) ARE compared.
_MIGRATION_ONLY_INDEXES = {
    "idx_audit_log_tenant_created",
    "idx_chunks_embedding",
    "idx_chunks_position",
    "idx_chunks_tsv",
    "idx_chunks_version_id",
    "idx_document_versions_content_hash",
    "idx_document_versions_document_id",
    "idx_document_versions_status",
    "idx_document_versions_supersedes_id",
    "idx_document_versions_valid_from",
    "idx_document_versions_valid_to",
    "idx_dv_document_valid_known",
    "idx_sync_state_tenant",
}
# Migration 003 created idx_<table>_tenant_id per tenant table.
_MIGRATION_ONLY_CONSTRAINTS = {"excl_dv_current_valid_overlap"}


def include_object(
    object: object, name: str | None, type_: str, reflected: bool, compare_to: object
) -> bool:
    """Autogenerate filter for migration-owned physical objects.

    Only the named PostgreSQL-only objects are excluded: the tsvector
    column + GiST/ivfflat indexes + exclusion constraint (maintained
    by triggers/GiST, no ORM counterpart) and the perf indexes listed
    above. Everything else -- tables, columns, types, nullability,
    declared indexes, uniques, checks, server defaults -- IS compared,
    so `alembic check` can actually see model/migration drift.

    Args:
        object: The schema object being compared.
        name: Its name (if any).
        type_: One of "table", "column", "index", ...
        reflected: Whether it came from the database.
        compare_to: The metadata counterpart, if any.

    Returns:
        True to include the object in the comparison.
    """
    del object, reflected, compare_to
    if type_ == "column" and name == "tsv":
        return False
    if name in _MIGRATION_ONLY_CONSTRAINTS:
        return False
    if type_ == "index" and (
        name in _MIGRATION_ONLY_INDEXES
        or ((name or "").startswith("idx_") and (name or "").endswith("_tenant_id"))
    ):
        return False
    return True


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    Configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        compare_check_constraints=True,
        compare_server_defaults=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        # WP1 RLS is FAIL-CLOSED: migrations must run on an explicit,
        # restricted role (`migrator`, member of `rls_bypass`). Running
        # as any other PG role makes the RLS backfill UPDATEs silently
        # match 0 rows (wrong known_from, then constraint failures) or
        # leaves tables owned by a role `app` cannot read -- so on
        # PostgreSQL this now RAISES instead of logging. Opt out only
        # for throwaway local databases via
        # PALIMPSESTO_ALEMBIC_ALLOW_NON_BYPASS=1. Audit in a dedicated
        # micro-transaction that commits BEFORE alembic's own, so no
        # extra connection-level state leaks into migration state.
        dialect = connection.dialect.name
        if dialect == "postgresql":
            with connection.begin():
                current_user = connection.execute(text("SELECT current_user")).scalar()
                bypass = connection.execute(
                    text("SELECT pg_has_role(current_user, 'rls_bypass', 'MEMBER')")
                ).scalar()
            audit_logger.warning(
                "Alembic migration role=%s rls_bypass_member=%s", current_user, bypass
            )
            if not bypass and os.environ.get("PALIMPSESTO_ALEMBIC_ALLOW_NON_BYPASS") != "1":
                raise RuntimeError(
                    f"Alembic refused: role {current_user!r} is not a member of "
                    "rls_bypass — connect as `migrator` (RLS backfills silently "
                    "match 0 rows otherwise). For a throwaway local DB set "
                    "PALIMPSESTO_ALEMBIC_ALLOW_NON_BYPASS=1."
                )
        else:
            audit_logger.warning("Alembic migration on a non-PG backend; RLS not applicable")

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            compare_check_constraints=True,
            compare_server_defaults=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
