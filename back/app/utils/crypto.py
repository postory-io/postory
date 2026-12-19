"""Application-level encryption for sensitive fields (OAuth tokens, etc.).

Uses Fernet symmetric encryption from the cryptography library.
Requires TOKEN_ENCRYPTION_KEY env var to be set (base64-encoded 32-byte key).
Generate a key with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Set ``TOKEN_ENCRYPTION_KEY_PREVIOUS`` (comma-separated, newest first) to keep
values written under a retired key readable while you re-encrypt. Without it the
key cannot be rotated at all: ``decrypt_value`` treats anything it cannot decrypt
as legacy plaintext and hands the raw ciphertext back, so swapping the key turns
every stored OAuth token into garbage with no error anywhere. To rotate: put the new
key in TOKEN_ENCRYPTION_KEY and the old one in TOKEN_ENCRYPTION_KEY_PREVIOUS, run
``python -m scripts.rotate_token_encryption_key --execute``, then ``--dry-run`` until it
reports nothing left under an old key, and only then drop the old key.
"""

import logging
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import settings

logger = logging.getLogger(__name__)

_fernet: Optional[MultiFernet] = None
_warned_no_key = False
_warned_undecryptable = False


def _build_fernet(key: str, retired: list[str]) -> Optional[MultiFernet]:
    """A MultiFernet that encrypts with ``key`` and decrypts with any of them.

    Always a MultiFernet, even with no retired keys, so there is exactly one
    code path — MultiFernet with a single key behaves identically to Fernet.
    """
    try:
        ciphers = [Fernet(key.encode() if isinstance(key, str) else key)]
    except Exception:
        logger.error("Invalid TOKEN_ENCRYPTION_KEY — token encryption disabled")
        return None
    for retired_key in retired:
        try:
            ciphers.append(Fernet(retired_key.encode()))
        except Exception:
            # Skip rather than disable encryption wholesale: a bad retired key
            # only costs us the ability to read what it wrote, and startup
            # validation already refuses to boot production on one.
            logger.error("Skipping an invalid TOKEN_ENCRYPTION_KEY_PREVIOUS entry")
    return MultiFernet(ciphers)


def _keyless_worker() -> bool:
    """A role that runs with no key by design (config.py's agent-worker
    validator omits TOKEN_ENCRYPTION_KEY).

    There an encrypted column reads back opaque (the stored ciphertext, no
    ERROR) and a plaintext write raises instead of storing plaintext — the
    sharp edge config.py names, closed after the 2026-11-20 13:10Z
    agent-worker draft-save alarm.
    """
    return not settings.token_encryption_key and settings.is_agent_worker


def _get_fernet() -> Optional[MultiFernet]:
    """Lazily initialize the cipher from the current + retired keys."""
    global _fernet
    if _fernet is not None:
        return _fernet
    key = settings.token_encryption_key
    if not key:
        if _keyless_worker():
            # By design (config.py): no key here, nothing here uses a token.
            logger.debug("No TOKEN_ENCRYPTION_KEY in role %s — tokens stay opaque", settings.service_role)
            return None
        # In production this branch is unreachable — config validation fails
        # startup when the key is missing. If we somehow get here, log loudly
        # (once — this runs per encrypt/decrypt): tokens are being handled in
        # PLAINTEXT.
        global _warned_no_key
        if not _warned_no_key:
            _warned_no_key = True
            logger.error(
                "TOKEN_ENCRYPTION_KEY is not set — token encryption disabled, "
                "OAuth tokens will be handled in plaintext"
            )
        return None
    _fernet = _build_fernet(key, settings.token_encryption_keys_previous)
    return _fernet


def encrypt_value(plaintext: Optional[str]) -> Optional[str]:
    """Encrypt a string value. Returns the original value if encryption is not configured.

    Whatever the value looks like: one that is itself a ciphertext under the key is encrypted
    again and reads back as that same string. Outside parties name the secrets we store and
    later send back to them (a Mastodon server's app secret and tokens, a tool connector's API
    key); passed through, a stored ciphertext named as such a secret would come back to them
    decrypted. A caller holding ciphertext writes it with raw SQL, never through this.
    """
    if plaintext is None:
        return None
    f = _get_fernet()
    if f is None:
        if _keyless_worker() and not plaintext.startswith("gAAAAA"):
            raise RuntimeError(
                f"Cannot encrypt in SERVICE_ROLE={settings.service_role}: it runs with no "
                "TOKEN_ENCRYPTION_KEY by design (config.py, the keyless worker validators), "
                "and would store plaintext. Add the key to that role first."
            )
        return plaintext  # a keyless worker's ciphertext round-trips unchanged
    return f.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def is_current_key(ciphertext: Optional[str]) -> bool:
    """True when ``ciphertext`` is already encrypted under the CURRENT key.

    A retired key's values still read (``TOKEN_ENCRYPTION_KEY_PREVIOUS``) and are
    rewritten only when their row is next saved. The rotation script uses this to
    find what still needs rewriting.
    """
    if ciphertext is None:
        return False
    key = settings.token_encryption_key
    if not key:
        return False
    try:
        Fernet(key.encode() if isinstance(key, str) else key).decrypt(
            ciphertext.encode("utf-8")
        )
        return True
    except Exception:
        return False


def decrypt_value(ciphertext: Optional[str]) -> Optional[str]:
    """Decrypt a string value. Handles unencrypted (legacy) values gracefully."""
    if ciphertext is None:
        return None
    f = _get_fernet()
    if f is None:
        return ciphertext
    try:
        return f.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except (InvalidToken, Exception):
        # Value is not encrypted (legacy plaintext) — return as-is.
        #
        # Unless it plainly IS a Fernet token ("gAAAAA" = version byte 0x80 +
        # timestamp, base64'd): then no configured key can read it, and the
        # docstring's hazard has happened for real — every OAuth token in the DB
        # is now garbage and every platform will answer 401. Without this the
        # only symptom is hundreds of unrelated "reconnect your account" errors
        # pointing at three providers instead of at one env var. Legacy
        # plaintext never carries the prefix, so it stays silent; the once-flag
        # keeps a key mismatch to one event per process instead of one per token.
        global _warned_undecryptable
        if ciphertext.startswith("gAAAAA") and not _warned_undecryptable:
            _warned_undecryptable = True
            logger.error(
                "Token decryption failed — value is a Fernet token no configured "
                "key can read (check TOKEN_ENCRYPTION_KEY / _PREVIOUS)",
                extra={"failure_kind": "token_decrypt_key_mismatch"},
            )
        return ciphertext
