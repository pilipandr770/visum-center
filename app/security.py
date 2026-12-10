import hmac
import secrets
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()
# Для выравнивания времени ответа, когда пользователя с таким email нет.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def csrf_token(session: dict) -> str:
    token = session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf"] = token
    return token


def csrf_valid(session: dict, supplied: str | None) -> bool:
    expected = session.get("csrf")
    return bool(expected and supplied and hmac.compare_digest(expected, supplied))


class RateLimiter:
    """Простой лимитер в памяти процесса. В продакшене с несколькими воркерами заменить на Redis."""

    def __init__(self, limit: int, window_seconds: int):
        self.limit = limit
        self.window = window_seconds
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True

    def reset(self) -> None:
        self.hits.clear()


login_limiter = RateLimiter(limit=8, window_seconds=15 * 60)
register_limiter = RateLimiter(limit=10, window_seconds=60 * 60)
public_chat_limiter = RateLimiter(limit=20, window_seconds=60)
case_chat_limiter = RateLimiter(limit=30, window_seconds=60)
upload_limiter = RateLimiter(limit=30, window_seconds=60 * 10)
ext_limiter = RateLimiter(limit=600, window_seconds=60)

ALL_LIMITERS = [login_limiter, register_limiter, public_chat_limiter, case_chat_limiter, upload_limiter, ext_limiter]
