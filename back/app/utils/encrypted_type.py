"""SQLAlchemy TypeDecorator for transparent field encryption."""

from typing import Optional

from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator


class EncryptedText(TypeDecorator):
    """Transparently encrypts/decrypts text values stored in the database.

    Uses Fernet encryption from app.utils.crypto. Falls back to plaintext
    if encryption key is not configured or if the stored value is not encrypted
    (backward compatibility with existing unencrypted data).
    """

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Optional[str], dialect) -> Optional[str]:
        """Encrypt before writing to database."""
        if value is None:
            return None
        from app.utils.crypto import encrypt_value
        return encrypt_value(value)

    def process_result_value(self, value: Optional[str], dialect) -> Optional[str]:
        """Decrypt after reading from database."""
        if value is None:
            return None
        from app.utils.crypto import decrypt_value
        return decrypt_value(value)
