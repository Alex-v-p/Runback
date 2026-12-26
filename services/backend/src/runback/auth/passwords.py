"""Password rules and Argon2id hashing."""

import threading
import unicodedata

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError

from runback.core.errors import InvalidRequest

MIN_LENGTH = 12
# For a new password, counted after NFC (D62).
NEW_MAX_LENGTH = 200
# Far above any passphrase; only stops absurd input from reaching the hash. Higher than the limit for
# new ones, so that a longer password from before still signs in.
MAX_LENGTH = 1024

_hasher = PasswordHasher()

# One hash takes 64 MiB, and the API container has little memory: only a few may run at once.
_hashing = threading.BoundedSemaphore(2)


def require_acceptable(password: str) -> None:
    if len(_normalised(password)) > NEW_MAX_LENGTH:
        raise InvalidRequest(
            f"Choose a password of at most {NEW_MAX_LENGTH} characters.", code="password_too_long"
        )

    if len(_normalised(password)) < MIN_LENGTH:
        raise InvalidRequest(
            f"Choose a password of at least {MIN_LENGTH} characters.", code="password_too_short"
        )


def is_same_password(first: str, second: str) -> bool:
    return _normalised(first) == _normalised(second)


def hash_password(password: str) -> str:
    with _hashing:
        return _hasher.hash(_encoded(password))


def password_matches(password_hash: str, password: str) -> bool:
    with _hashing:
        try:
            return _hasher.verify(password_hash, _encoded(password))
        except VerificationError:
            return False


def _normalised(password: str) -> str:
    # Keyboards and phones may type the same accented letter in two ways.
    return unicodedata.normalize("NFC", password)


def _encoded(password: str) -> bytes:
    # surrogatepass: JSON can carry half a character, which must not end in a server error.
    return _normalised(password).encode("utf-8", "surrogatepass")
