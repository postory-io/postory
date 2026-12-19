"""Re-encrypt every EncryptedText value under the CURRENT TOKEN_ENCRYPTION_KEY.

Run this after adding a new key and moving the old one to
``TOKEN_ENCRYPTION_KEY_PREVIOUS``. Until it has run, the old key is still load
bearing — removing it from the env before this finishes breaks every connection
it still owns, silently.

    docker compose run --rm --no-deps -T back \
        python -m scripts.rotate_token_encryption_key --dry-run
    docker compose run --rm --no-deps -T back \
        python -m scripts.rotate_token_encryption_key --execute

Idempotent: rows already on the current key are skipped, so re-running after an
interruption resumes rather than restarting.

**Everything here is deliberately raw SQL.** Through the ORM a rotation is a
silent no-op that still reports rows rewritten — the worst possible failure for
a rotation tool, because the operator then removes the retired key and every
connection dies. Both halves go wrong there:

- ``Table.select()`` still applies the column's ``EncryptedText`` type, so a
  "raw" read comes back **already decrypted**. ``is_current_key()`` would be
  handed plaintext, which is never a Fernet token, so every row would count as
  stale forever — the dry run could never report zero, the very signal to verify.
- ``setattr(row, col, getattr(row, col))`` assigns the *same string object* back.
  SQLAlchemy's history sees no change, emits no UPDATE, and the commit is empty.

So: read with ``text()`` (no type processing), encrypt with an explicit Fernet
built from the current key, write with an explicit UPDATE.

**One layer is read, never more.** A value still a ciphertext after one decrypt is
what was stored: an outside server names its own secrets (a Mastodon server's app
secret and tokens, a tool connector's key) and may name one of our ciphertexts.
Read further, that row would hold another row's plaintext after a rotation, and
send it to the server that named it.

The raw path also buys:

- **An optimistic-concurrency guard.** The UPDATE matches on the exact value that
  was read, so a token the app refreshed between our read and our write is never
  clobbered with a stale plaintext. Those rows are reported as ``changed under
  us`` and need no action — whatever wrote them used the current key.
"""

from __future__ import annotations

import argparse
import sys

from cryptography.fernet import Fernet
from sqlalchemy import text

import app.models  # noqa: F401  every table on the metadata, the closed half's too
from app.config import settings
from app.database import Base, SessionLocal
from app.utils.crypto import decrypt_value, is_current_key
from app.utils.encrypted_type import EncryptedText

#: A Fernet token in the URL-safe base64 encoding always starts with this.
FERNET_PREFIX = "gAAAA"


def encrypted_tables() -> dict[str, tuple[tuple[str, ...], tuple[str, ...]]]:
    """Every table with an EncryptedText column: its primary key and those columns, read from the models."""
    found = {}
    for table in Base.metadata.sorted_tables:
        columns = tuple(c.name for c in table.columns if isinstance(c.type, EncryptedText))
        if columns:
            found[table.name] = (tuple(c.name for c in table.primary_key.columns), columns)
    return found


def _current_cipher() -> Fernet:
    key = settings.token_encryption_key
    if not key:
        raise SystemExit("TOKEN_ENCRYPTION_KEY is not set — nothing to rotate to.")
    return Fernet(key.encode() if isinstance(key, str) else key)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="report only")
    group.add_argument("--execute", action="store_true", help="rewrite the rows")
    args = parser.parse_args()

    cipher = _current_cipher()
    db = SessionLocal()
    scanned = stale = rewritten = unreadable = raced = 0
    try:
        for table, (keys, encrypted) in encrypted_tables().items():
            rows = db.execute(text(f"SELECT {', '.join(keys + encrypted)} FROM {table}")).mappings().all()
            scanned += len(rows)
            for row in rows:
                needs = [c for c in encrypted if row[c] and not is_current_key(row[c])]
                if not needs:
                    continue
                stale += 1
                where = ", ".join(f"{k}={row[k]}" for k in keys)
                print(f"{table} {where}: {', '.join(needs)}")
                if not args.execute:
                    continue

                updates: dict[str, str] = {}
                for column in needs:
                    stored = row[column]
                    # decrypt_value hands back its input unchanged when no configured key reads it:
                    # plain text never encrypted, or (the prefix) a ciphertext of a key we no longer hold.
                    plaintext = decrypt_value(stored)
                    if plaintext == stored and stored.startswith(FERNET_PREFIX):
                        # Ciphertext no configured key can read. Re-encrypting it would only bury it
                        # deeper; overwriting it would destroy it. Leave it and make it loud.
                        print(f"  !! {column}: unreadable under every configured key — skipped")
                        unreadable += 1
                        continue
                    updates[column] = cipher.encrypt(plaintext.encode("utf-8")).decode("utf-8")

                if not updates:
                    continue

                assignments = ", ".join(f"{c} = :new_{c}" for c in updates)
                # Match on the exact values read, so a concurrent token refresh is never overwritten
                # with what we read a moment ago; the key columns are compared as text.
                conditions = " AND ".join(
                    [f"{k}::text = :key_{k}" for k in keys] + [f"{c} = :old_{c}" for c in updates])
                params = {f"new_{c}": v for c, v in updates.items()}
                params.update({f"old_{c}": row[c] for c in updates})
                params.update({f"key_{k}": str(row[k]) for k in keys})
                result = db.execute(text(f"UPDATE {table} SET {assignments} WHERE {conditions}"), params)
                if result.rowcount == 1:
                    rewritten += 1
                else:
                    print("  .. changed under us mid-run — left alone")
                    raced += 1

        if args.execute:
            db.commit()

        print(
            f"\n{scanned} rows scanned, {stale} on a retired key, "
            f"{rewritten} rewritten."
        )
        if raced:
            print(f"{raced} row(s) changed mid-run and were left alone — re-run to confirm.")
        if unreadable:
            print(
                f"WARNING: {unreadable} value(s) are unreadable under every configured "
                "key. Do NOT remove TOKEN_ENCRYPTION_KEY_PREVIOUS — find the key that "
                "wrote them, or those connections must be reconnected by hand."
            )
        if args.dry_run and stale:
            print("Re-run with --execute to rewrite them.")
        if args.execute and not unreadable:
            print(
                "Now re-run --dry-run: it must report 0 on a retired key. Only then "
                "can TOKEN_ENCRYPTION_KEY_PREVIOUS be removed, on the NEXT deploy."
            )
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
