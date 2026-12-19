import json
import logging
from functools import partial
from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

logger = logging.getLogger(__name__)


# JSON serializer that preserves non-ASCII characters (Ukrainian, Chinese, etc.)
_json_serializer = partial(json.dumps, ensure_ascii=False)

# Create SQLAlchemy engine.
#
# Connection budget. This module is imported by every process that
# talks to the DB, and each one builds its own pool, so the ceiling multiplies:
#
#   back           N uvicorn workers   (4 in the production image)
#   celery-worker  1 pool per prefork child
#   celery-beat    1
#   agent-worker   1 pool per prefork child
#
# At the old pool_size=10 + max_overflow=20 that is 30 connections per process,
# i.e. 120 from the API alone against PG17's default max_connections=100. The
# failure mode is not degradation, it is total: Postgres answers
# `FATAL: sorry, too many clients already`, so the API 500s *and* every Celery
# task dies, which takes publishing, scheduling and billing sync with it.
#
# Two changes, both needed — neither is sufficient alone:
#   * max_overflow 20 -> 10, halving the per-process ceiling to 20; and
#   * `max_connections=200` on the postgres service (the production compose
#     file), which is what actually leaves room for the workers.
#
# pool_timeout=5 (SQLAlchemy's default is 30) so a saturated pool fails fast
# instead of parking requests for half a minute: under a burst, 30 s of queued
# handlers is how a pool exhaustion becomes a worker-thread exhaustion and then
# a full outage. A 5 s wait is far longer than any healthy checkout, so this
# only ever fires when the pool is genuinely gone.
#
# hide_parameters in production: SQLAlchemy renders a failed
# statement's bound values into every exception it raises ("[parameters:
# {'token_1': '…'}]"), and the unhandled-exception handler logs the untouched
# traceback to stderr, i.e. `docker logs`. A review, share or reset token bound
# in a WHERE is the whole access to what it opens, so in production the values are
# never rendered at all; dev and test keep them for debugging.
def _hide_parameters(environment: str) -> bool:
    return environment.strip().lower() in {"production", "prod"}


# The turn worker runs 16 turns on one loop, their blocking DB calls in up to 64 threads
# (run_off_loop): 8 + 16 there, 10 + 10 elsewhere. Against max_connections=200, two
# turn workers at their peak (this pool and ADK's 8 + 8, adk_session) add at most 80.
_POOL_SIZE, _MAX_OVERFLOW = (8, 16) if settings.is_agent_worker else (10, 10)

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=_POOL_SIZE,
    max_overflow=_MAX_OVERFLOW,
    pool_timeout=5,
    pool_recycle=300,
    json_serializer=_json_serializer,
    hide_parameters=_hide_parameters(settings.environment),
)

# Create session factory
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


class Base(DeclarativeBase):
    """Base class for all database models."""

    pass


def get_db() -> Generator[Session, None, None]:
    """
    Dependency that provides a database session.

    Yields:
        Session: SQLAlchemy database session.

    Example:
        @app.get("/items")
        def get_items(db: Session = Depends(get_db)):
            return db.query(Item).all()
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        try:
            db.close()
        except SQLAlchemyError:
            # The server side of this connection can die mid-request — e.g.
            # Postgres terminates all other backends during a DB restore, or the
            # DB restarts/fails over. close() then attempts a rollback on the
            # dead connection and raises "server closed the connection
            # unexpectedly". The request is already finished, and SQLAlchemy has
            # already flagged the connection as disconnected so the pool discards
            # it (pool_pre_ping hands the next request a healthy one). Surfacing
            # this teardown failure as a 500 helps no one — swallow it. Logged at
            # warning so it doesn't register as an error in product analytics tracking.
            logger.warning(
                "DB session close() failed (connection dropped mid-request); "
                "discarded, pool will reconnect",
                exc_info=True,
            )
