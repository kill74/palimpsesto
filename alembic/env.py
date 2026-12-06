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

# Set sqlalchemy.url from environment if not set in alembic.ini
database_url = os.environ.get(
    "DATABASE_URL", "postgresql+asyncpg://palimpsesto:palimpsesto_dev@localhost:5432/palimpsesto"
)
# Convert async URL to sync for Alembic
sync_url = database_url.replace("+asyncpg", "+psycopg2").replace("postgresql+psycopg2", "postgresql+psycopg2")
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


def include_object(object: object, name: str | None, type_: str, reflected: bool, compare_to: object) -> bool:
    """Autogenerate filter for migration-owned physical objects.

    Indexes are created/tuned by migrations (the ORM declares none) and
    `chunks.tsv` is maintained by a PostgreSQL trigger, so both are excluded
    from `alembic check`/autogenerate comparisons. Everything else (tables,
    columns, types, nullability) IS compared.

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
    if type_ == "index":
        return False
    return not (type_ == "column" and name == "tsv")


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
        # restricted role (`migrator`, member of `rls_bypass`). Audit in a
        # dedicated micro-transaction that commits BEFORE alembic's own,
        # so no extra connection-level state leaks into migration state.
        try:
            with connection.begin():
                current_user = connection.execute(text("SELECT current_user")).scalar()
                bypass = connection.execute(
                    text("SELECT pg_has_role(current_user, 'rls_bypass', 'MEMBER')")
                ).scalar()
            audit_logger.warning(
                "Alembic migration role=%s rls_bypass_member=%s", current_user, bypass
            )
        except Exception:  # noqa: BLE001 - non-PG backends have no roles/RLS
            audit_logger.warning("Alembic migration on a non-PG backend; RLS not applicable")

        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
