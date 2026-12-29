"""Alembic migration environment for Aegis Protocol PostgreSQL + pgvector schema."""

from __future__ import annotations

from logging.config import fileConfig
import os
from typing import Mapping, Optional

from alembic import context
from sqlalchemy import create_engine, pool

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = None


def resolve_database_url(environ: Optional[Mapping[str, str]] = None) -> str:
    """Resolve PostgreSQL DSN from env vars without storing secrets in alembic.ini."""
    env = os.environ if environ is None else environ
    raw = (
        env.get("AEGIS_POSTGRES_DSN", "").strip()
        or env.get("DATABASE_URL", "").strip()
        or env.get("AEGIS_PGVECTOR_DSN", "").strip()
    )
    if not raw:
        raise RuntimeError(
            "PostgreSQL DSN not configured. Set AEGIS_POSTGRES_DSN, DATABASE_URL, "
            "or AEGIS_PGVECTOR_DSN before running Alembic migrations."
        )
    if raw.startswith("postgres://"):
        return "postgresql://" + raw[len("postgres://"):]
    return raw


def run_migrations_offline() -> None:
    """Emit SQL migrations without opening a live database connection."""
    url = resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations against a live PostgreSQL connection."""
    url = resolve_database_url()
    connectable = create_engine(url, poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
