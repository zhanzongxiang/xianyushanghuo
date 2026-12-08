"""Shared synchronization password verification; no administrator capabilities."""
from __future__ import annotations

from collections import OrderedDict, deque
import hashlib
import hmac
import re
import secrets
import threading
import time

PASSWORD_HASH = r"scrypt-sync\$[a-f0-9]{32}\$[a-f0-9]{128}"


def validate_sync_password(password):
    if (not isinstance(password, str) or not 12 <= len(password) <= 256
            or any(not 33 <= ord(c) <= 126 for c in password)):
        raise ValueError("同步密码须为12至256位英文字母、数字或符号，不含空格")


def hash_sync_password(password, salt=None):
    validate_sync_password(password)
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=5).hex()
    return f"scrypt-sync${salt}${digest}"


class SharedPasswordVerifier:
    """Bound expensive password checks and cache only successful hashed proofs.

    The gateway reloads enabled state/hash before every request. A new password
    hash changes the cache key, so rotation never accepts an old cached password.
    The failure budget is shared by the service, independent of untrusted proxy
    headers. Already verified passwords can continue during a guessing attack.
    """
    def __init__(self):
        self.lock = threading.Lock()
        self.proofs = OrderedDict()
        self.failures = deque()

    def check(self, password, encoded):
        validate_sync_password(password)
        if not isinstance(encoded, str) or not re.fullmatch(PASSWORD_HASH, encoded):
            raise ValueError("Invalid shared synchronization password hash")
        proof = hashlib.sha256(password.encode()).digest()
        key = (encoded, proof)
        with self.lock:
            now = time.monotonic()
            self.proofs = OrderedDict((k, expiry) for k, expiry in self.proofs.items() if expiry > now)
            if key in self.proofs:
                self.proofs.move_to_end(key)
                return 200
            while self.failures and self.failures[0] <= now - 60:
                self.failures.popleft()
            if len(self.failures) >= 30:
                return 429
            salt = encoded.split("$")[1]
            if not hmac.compare_digest(hash_sync_password(password, salt), encoded):
                self.failures.append(now)
                return 401
            self.proofs[key] = now + 300
            if len(self.proofs) > 128:
                self.proofs.popitem(last=False)
            return 200
