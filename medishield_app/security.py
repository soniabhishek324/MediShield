from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

_SECRET = os.environ.get("MEDISHIELD_TOKEN_SECRET", "change-this-development-secret").encode()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    value = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210_000)
    return f"{salt.hex()}${value.hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt, digest = stored.split("$", 1)
    return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)).split("$", 1)[1], digest)


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode().rstrip("=")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def issue_token(user_id: str, role: str) -> str:
    body = _encode(json.dumps({"sub": user_id, "role": role, "exp": int(time.time()) + 28800}).encode())
    signature = _encode(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())
    return f"{body}.{signature}"


def read_token(token: str) -> dict[str, str]:
    try:
        body, signature = token.split(".", 1)
        expected = _encode(hmac.new(_SECRET, body.encode(), hashlib.sha256).digest())
        data = json.loads(_decode(body))
        if not hmac.compare_digest(signature, expected) or int(data["exp"]) < time.time():
            raise ValueError
        return data
    except (ValueError, KeyError, json.JSONDecodeError):
        raise ValueError("invalid access token") from None
