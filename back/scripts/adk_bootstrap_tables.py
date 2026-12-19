#!/usr/bin/env python
"""Pre-create the five google-adk chat tables as the database OWNER.

Why this exists
---------------
`google.adk.sessions.DatabaseSessionService.prepare_tables()` lazily runs
`metadata.create_all()` + `Index.create(checkfirst=True)` on the *application's*
connection the first time anything touches a chat session. Those five tables
(`sessions`, `events`, `app_states`, `user_states`, `adk_internal_metadata`) are
not in Alembic — `back/alembic/env.py:ADK_MANAGED_TABLES` explicitly excludes
them from autogenerate.

That runtime DDL is the single reason the app would otherwise need `CREATE ON
SCHEMA public`. Running this script as the owner makes ADK's create_all a no-op
(checkfirst finds everything present), so the runtime role can stay CREATE-less.

Usage
-----
    # create anything missing (run as the OWNER / superuser)
    python back/scripts/adk_bootstrap_tables.py --url postgresql://owner:pw@postgres:5432/postory

    # report only; exit 1 if anything is missing (safe for the least-priv role)
    python back/scripts/adk_bootstrap_tables.py --check

`--url` defaults to $DATABASE_URL. Both sync (`postgresql://`) and async
(`postgresql+asyncpg://`) DSNs are accepted; the script converts as needed.

Run this:
  * once, before switching DATABASE_URL to the least-privileged role;
  * after every google-adk upgrade, BEFORE deploying it (an upgrade that adds a
    table or index would otherwise fail at runtime with "permission denied for
    schema public"). `back/tests/test_db_least_privilege.py` fails the test suite
    when ADK's expected schema drifts, so this is caught before deploy.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from sqlalchemy import create_engine, inspect
from sqlalchemy.pool import NullPool

# ADK's own schema definitions — imported rather than copied so this script stays
# correct across ADK upgrades.
from google.adk.sessions.migration import _schema_check_utils
from google.adk.sessions.schemas.v0 import Base as BaseV0
from google.adk.sessions.schemas.v1 import Base as BaseV1


def _to_sync_url(url: str) -> str:
    """`postgresql+asyncpg://…` -> `postgresql://…` (psycopg2)."""
    scheme, sep, rest = url.partition("://")
    if sep and "+" in scheme:
        return f"{scheme.split('+', 1)[0]}://{rest}"
    return url


def _to_async_url(url: str) -> str:
    """`postgresql://…` -> `postgresql+asyncpg://…` (what ADK requires)."""
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


def _metadata_for(sync_url: str):
    """The MetaData ADK itself would use against this database (v0 or v1)."""
    engine = create_engine(sync_url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            version = _schema_check_utils.get_db_schema_version_from_connection(conn)
    finally:
        engine.dispose()
    base = BaseV1 if version == _schema_check_utils.LATEST_SCHEMA_VERSION else BaseV0
    return version, base.metadata


def _missing(sync_url: str, metadata) -> tuple[list[str], list[str]]:
    """(missing tables, missing indexes) — exactly what ADK's create_all would emit."""
    engine = create_engine(sync_url, poolclass=NullPool)
    try:
        with engine.connect() as conn:
            insp = inspect(conn)
            existing_tables = set(insp.get_table_names())
            missing_tables = [
                t.name for t in metadata.sorted_tables if t.name not in existing_tables
            ]
            missing_indexes: list[str] = []
            for table in metadata.sorted_tables:
                if table.name not in existing_tables:
                    missing_indexes += [
                        f"{table.name}.{ix.name}" for ix in table.indexes
                    ]
                    continue
                have = {ix["name"] for ix in insp.get_indexes(table.name)}
                missing_indexes += [
                    f"{table.name}.{ix.name}"
                    for ix in table.indexes
                    if ix.name not in have
                ]
    finally:
        engine.dispose()
    return missing_tables, sorted(missing_indexes)


async def _prepare(async_url: str) -> None:
    """Let ADK create its own schema, so we are byte-identical to what it expects."""
    from google.adk.sessions import DatabaseSessionService

    service = DatabaseSessionService(async_url)
    await service.prepare_tables()
    close = getattr(getattr(service, "db_engine", None), "dispose", None)
    if close is not None:
        await close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default=os.environ.get("DATABASE_URL", ""),
        help="database DSN (default: $DATABASE_URL). Must be the OWNER unless --check.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="report missing tables/indexes and exit 1; never writes.",
    )
    args = parser.parse_args(argv)

    if not args.url:
        print("error: no --url and no DATABASE_URL in the environment", file=sys.stderr)
        return 2

    sync_url = _to_sync_url(args.url)
    version, metadata = _metadata_for(sync_url)
    expected = sorted(metadata.tables)
    print(f"adk schema version : {version}")
    print(f"expected tables    : {', '.join(expected)}")

    missing_tables, missing_indexes = _missing(sync_url, metadata)

    if args.check:
        if missing_tables or missing_indexes:
            print(f"MISSING tables     : {missing_tables or '-'}")
            print(f"MISSING indexes    : {missing_indexes or '-'}")
            print(
                "\nThe runtime role cannot create these. Re-run this script without "
                "--check using the OWNER DSN before deploying.",
                file=sys.stderr,
            )
            return 1
        print("OK — every ADK table and index already exists; create_all is a no-op.")
        return 0

    if not missing_tables and not missing_indexes:
        print("OK — nothing to create.")
        return 0

    print(f"creating tables    : {missing_tables or '-'}")
    print(f"creating indexes   : {missing_indexes or '-'}")
    asyncio.run(_prepare(_to_async_url(args.url)))

    still_missing = _missing(sync_url, metadata)
    if any(still_missing):
        print(f"FAILED — still missing: {still_missing}", file=sys.stderr)
        return 1
    print("OK — ADK schema is complete.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
