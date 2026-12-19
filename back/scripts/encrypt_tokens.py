"""Encrypt existing plaintext OAuth tokens in the database.

Run after setting TOKEN_ENCRYPTION_KEY in your environment.
Safe to re-run (idempotent) — already-encrypted tokens are skipped.

Usage:
    cd back && python -m scripts.encrypt_tokens
"""

import sys
from pathlib import Path

# Ensure the back/ directory is on the path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text

from app.config import settings
from app.database import SessionLocal
from app.models.social_connection import SocialConnection
from app.utils.crypto import decrypt_value

COLUMNS = ("access_token", "refresh_token")
#: A Fernet token in the URL-safe base64 encoding always starts with this.
FERNET_PREFIX = "gAAAA"


def _is_encrypted(value: str) -> bool:
    """Whether the stored value is a ciphertext: one a configured key reads, or one of a key no longer held."""
    return decrypt_value(value) != value or value.startswith(FERNET_PREFIX)


def main():
    if not settings.token_encryption_key:
        print("ERROR: TOKEN_ENCRYPTION_KEY is not set. Set it in .env / .env.local first.")
        print("Generate a key with:")
        print('  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"')
        sys.exit(1)

    db = SessionLocal()
    table = SocialConnection.__table__

    try:
        # Read with text(): through the model a stored value comes back already decrypted, so every
        # row would look like plain text.
        rows = db.execute(text(f"SELECT id, {', '.join(COLUMNS)} FROM social_connections")).mappings().all()

        encrypted_count = 0
        skipped_count = 0

        for row in rows:
            plain = {column: row[column] for column in COLUMNS if row[column] and not _is_encrypted(row[column])}
            if not plain:
                skipped_count += 1
                continue
            # Written as plain text through the column's own type, which encrypts whatever it binds:
            # a value encrypted here first would be encrypted twice.
            db.execute(table.update().where(table.c.id == row["id"]).values(**plain))
            encrypted_count += 1

        db.commit()
        print(f"Done. Encrypted: {encrypted_count}, Already encrypted/skipped: {skipped_count}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
