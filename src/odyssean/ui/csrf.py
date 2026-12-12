"""CSRF tokens (FR-31, T-36) from the standard library only: `secrets` and `hmac`.

A token is a random nonce plus its HMAC under a per-process secret. A page on another origin
cannot read our pages, so it cannot obtain a token; a forged or stale one fails the check.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

NONCE_BYTES = 16
SECRET_BYTES = 32


class CsrfSigner:
    def __init__(self) -> None:
        self._secret = secrets.token_bytes(SECRET_BYTES)

    def _sign(self, nonce: str) -> str:
        return hmac.new(self._secret, nonce.encode("ascii"), hashlib.sha256).hexdigest()

    def issue(self) -> str:
        nonce = secrets.token_hex(NONCE_BYTES)
        return f"{nonce}.{self._sign(nonce)}"

    def verify(self, token: str | None) -> bool:
        if not token or token.count(".") != 1 or not token.isascii():
            return False
        nonce, signature = token.split(".")
        return hmac.compare_digest(signature, self._sign(nonce))
