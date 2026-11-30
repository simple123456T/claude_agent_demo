import base64
import json
import os
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import Settings


class SecretKeyError(Exception):
    """The credential encryption key is absent, malformed or cannot decrypt the payload."""


def generate_secret_key() -> str:
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def _key(settings: Settings) -> bytes:
    if settings.datagent_secret_key is None:
        raise SecretKeyError("DATAGENT_SECRET_KEY is not configured")
    try:
        key = base64.urlsafe_b64decode(settings.datagent_secret_key.get_secret_value())
    except (ValueError, TypeError) as exc:
        raise SecretKeyError("DATAGENT_SECRET_KEY is not valid base64url") from exc
    if len(key) != 32:
        raise SecretKeyError("DATAGENT_SECRET_KEY must decode to exactly 32 bytes")
    return key


def encrypt_json(settings: Settings, payload: dict[str, Any], *, context: str) -> bytes:
    """Authenticated encryption; the record's UUID in ``context`` prevents ciphertext swapping."""

    nonce = os.urandom(12)
    plaintext = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return nonce + AESGCM(_key(settings)).encrypt(nonce, plaintext, context.encode("utf-8"))


def decrypt_json(settings: Settings, payload: bytes, *, context: str) -> dict[str, Any]:
    try:
        plaintext = AESGCM(_key(settings)).decrypt(
            payload[:12], payload[12:], context.encode("utf-8")
        )
        result = json.loads(plaintext)
    except Exception as exc:
        raise SecretKeyError("Encrypted data-source configuration cannot be decrypted") from exc
    if not isinstance(result, dict):
        raise SecretKeyError("Encrypted data-source configuration is malformed")
    return result
