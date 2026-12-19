"""Export everything Postory holds about one user (GDPR Art.15 / Art.20).

Operator tool, not a self-serve endpoint — see app/services/user_export.py for
why. The table list is reflected from the live schema at runtime, so it cannot
go stale as tables are added.

Usage:
    docker compose exec back python -m scripts.export_user_data --email a@b.com
    docker compose exec back python -m scripts.export_user_data --user-id <uuid> -o /tmp/export.json

Run it BEFORE deleting the account.
"""

import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

# Ensure the back/ directory is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text

from app.database import SessionLocal
from app.services.user_export import export_user_data


def _resolve_user_id(db, email: str) -> UUID:
    row = db.execute(
        text("SELECT id FROM users WHERE lower(email) = lower(:email)"),
        {"email": email},
    ).first()
    if row is None:
        raise SystemExit(f"No user with email {email}")
    return row[0]


def main() -> None:
    parser = argparse.ArgumentParser(description="Export one user's personal data as JSON.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--email", help="Account email address")
    group.add_argument("--user-id", help="Account UUID")
    parser.add_argument(
        "-o", "--output", help="Write to this file instead of stdout"
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        user_id = UUID(args.user_id) if args.user_id else _resolve_user_id(db, args.email)
        payload = export_user_data(db, user_id)
    finally:
        db.close()

    # default=str covers the UUID / datetime / Decimal values psycopg2 returns.
    text_out = json.dumps(payload, indent=2, default=str, ensure_ascii=False)
    if args.output:
        Path(args.output).write_text(text_out, encoding="utf-8")
        rows = sum(len(v) for v in payload["tables"].values())
        print(f"Wrote {rows} rows across {len(payload['tables'])} tables to {args.output}")
    else:
        print(text_out)


if __name__ == "__main__":
    main()
