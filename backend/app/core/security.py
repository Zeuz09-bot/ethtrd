"""Security helpers: authentication, session tokens, encryption, HMAC verification, rate limiting."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


def hash_password(password: str, salt: Optional[str] = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 with a random salt."""
    salt_bytes = bytes.fromhex(salt) if salt else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, 260_000)
    return f"{salt_bytes.hex()}:{dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of a password against a stored PBKDF2 hash."""
    try:
        salt_hex, hash_hex = stored_hash.split(":", 1)
    except ValueError:
        return False
    candidate = hash_password(password, salt=salt_hex).split(":", 1)[1]
    return hmac.compare_digest(candidate, hash_hex)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def create_session_token(username: str, ttl_minutes: Optional[int] = None) -> str:
    """Create a signed HMAC-SHA256 session token (JWT-like, zero external dependency)."""
    settings = get_settings()
    ttl = ttl_minutes or settings.session_expire_minutes
    now = int(time.time())
    payload = {
        "sub": username,
        "iat": now,
        "exp": now + ttl * 60,
        "jti": secrets.token_hex(8),
    }
    header = {"alg": "HS256", "typ": "JWT"}
    h_enc = _b64url_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p_enc = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{h_enc}.{p_enc}".encode("ascii")
    sig = hmac.new(settings.app_secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{h_enc}.{p_enc}.{_b64url_encode(sig)}"


def verify_session_token(token: str) -> Optional[Dict[str, object]]:
    """Verify HMAC signature and expiry of a session token."""
    settings = get_settings()
    try:
        h_enc, p_enc, s_enc = token.split(".")
        signing_input = f"{h_enc}.{p_enc}".encode("ascii")
        expected_sig = hmac.new(settings.app_secret_key.encode("utf-8"), signing_input, hashlib.sha256).digest()
        if not hmac.compare_digest(expected_sig, _b64url_decode(s_enc)):
            return None
        payload = json.loads(_b64url_decode(p_enc).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def verify_hmac_sha256_signature(raw_body: bytes, signature_header: str, secret: str) -> bool:
    """Verify webhook payload signature (supports 'sha256=<hex>' or raw '<hex>')."""
    if not secret or not signature_header:
        return False
    provided = signature_header.strip()
    if provided.startswith("sha256="):
        provided = provided[len("sha256="):]
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, provided)


def verify_telegram_secret(header_value: str, expected_secret: str) -> bool:
    """Verify Telegram X-Telegram-Bot-Api-Secret-Token header."""
    if not expected_secret:
        return False
    return hmac.compare_digest(header_value or "", expected_secret)


class CredentialCipher:
    """Optional Fernet encryption for storing sensitive tokens at rest."""

    def __init__(self, key: str = "") -> None:
        self._fernet: Optional[Fernet] = None
        if key:
            try:
                self._fernet = Fernet(key.encode("utf-8"))
            except Exception:
                self._fernet = None

    @property
    def enabled(self) -> bool:
        return self._fernet is not None

    def encrypt(self, plaintext: str) -> str:
        if not plaintext or not self._fernet:
            return plaintext
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        if not ciphertext or not self._fernet:
            return ciphertext
        try:
            return self._fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken:
            return ""


class SlidingWindowRateLimiter:
    """Simple thread-safe-enough in-memory sliding-window rate limiter per client key."""

    def __init__(self, max_requests: int, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        q = self._buckets[key]
        while q and q[0] < cutoff:
            q.popleft()
        if len(q) >= self.max_requests:
            return False
        q.append(now)
        return True
