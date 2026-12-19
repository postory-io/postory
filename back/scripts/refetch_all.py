"""
Standalone script to refetch and reanalyze all social connections.

Usage:
    # From host (via docker):
    docker compose exec back python -m scripts.refetch_all

    # Inside the container:
    python -m scripts.refetch_all
"""

import asyncio
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


async def main() -> None:
    from app.database import SessionLocal
    from app.models.social_connection import SocialConnection
    from app.services.connectors import run_threads_background_analysis

    db = SessionLocal()
    try:
        connections = (
            db.query(
                SocialConnection.id,
                SocialConnection.user_id,
                SocialConnection.platform_username,
            )
            .filter(SocialConnection.access_token.isnot(None))
            .all()
        )
    finally:
        db.close()

    if not connections:
        logger.info("No connections found with valid tokens.")
        return

    total = len(connections)
    completed = 0
    failed = 0

    logger.info("Starting refetch for %d connections...", total)

    for conn_id, user_id, username in connections:
        logger.info("[%d/%d] Processing %s...", completed + failed + 1, total, username)

        # Set processing status
        db = SessionLocal()
        try:
            connection = (
                db.query(SocialConnection)
                .filter(SocialConnection.id == conn_id)
                .first()
            )
            if connection:
                connection.processing_status = "processing"
                connection.processing_error = None
                db.commit()
        except Exception:
            logger.exception("Failed to set processing status for %s", conn_id)
        finally:
            db.close()

        # Run analysis
        try:
            await run_threads_background_analysis(user_id, conn_id)
            completed += 1
            logger.info("[%d/%d] Completed %s", completed + failed, total, username)
        except Exception:
            failed += 1
            logger.exception("[%d/%d] Failed %s", completed + failed, total, username)

    logger.info("Done! %d/%d completed, %d failed", completed, total, failed)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
