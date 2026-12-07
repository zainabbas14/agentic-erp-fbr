"""Encryption for secrets stored in the database (PRAL tokens).

A token is encrypted with Fernet (AES-128-CBC + HMAC) using a key that lives only in the
environment, so a database dump alone doesn't leak a business's FBR credentials. The API
returns only a hint (last 4 characters), never the token.
"""

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


def _fernet() -> Fernet:
    return Fernet(get_settings().fbr_token_key.encode())


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise ValueError("Stored secret can't be decrypted; was FBR_TOKEN_KEY changed?") from None


def hint(secret: str) -> str:
    return f"…{secret[-4:]}" if len(secret) > 4 else "…"
