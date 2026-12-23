"""What may be written into history: no credentials or raw prompts, and nothing large.

History cannot be edited afterwards, so this is checked before the insert.
"""

import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic_core import to_jsonable_python

from runback.core.db import Json

# Compared with the letters of a key only, so `api_key`, `apiKey` and `API-Key` all match.
SENSITIVE_KEY_PARTS = (
    "password",
    "passphrase",
    "token",
    "cookie",
    "authorization",
    "credential",
    "privatekey",
    "prompt",
    "secret",
    "apikey",
)

REMOVED = "[removed]"

# Secrets that can hide inside an ordinary value, such as an error message, and what replaces them.
# The patterns also catch some innocent text ("Token: 5 gold"). That is the safer mistake, because an
# entry cannot be cleaned afterwards. Repeats are bounded, so a long text cannot make them slow.
_SECRET_PATTERNS = (
    # Header values run to the end of the line.
    (r"((?:cookies?|authorization)[\"']?\s{0,5}[:=]\s{0,5})[^\r\n]+", rf"\1{REMOVED}"),
    # `password=x`, `"api_key": "x"`, `RUNBACK_SETUP_TOKEN=x`
    (
        r"((?:password|passwd|passphrase|pwd|token|secret|api[_-]?key)[\w-]{0,40}[\"']?\s{0,5}[:=]\s{0,5})"
        r"(?:\[removed\]|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\S+)",
        rf"\1{REMOVED}",
    ),
    (r"\bBearer\s{1,5}[A-Za-z0-9._~+/=-]{16,}", REMOVED),
    # The name and password in a URL. The password may hold a slash or an at sign.
    (r"(?<=://)[^/\s:@]{0,200}:\S{1,500}(?=@)", REMOVED),
    (r"\$argon2[a-z]*\$[A-Za-z0-9$=,+/]+", REMOVED),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", REMOVED),
)
SECRET_PATTERNS = tuple(
    (re.compile(pattern, re.IGNORECASE | re.DOTALL), replacement) for pattern, replacement in _SECRET_PATTERNS
)

# Set on a field change whose `before` or `after` is not the real value any more, because a secret was
# removed from it. Such a change is never undone: that would write the altered text over the owner's.
NOT_KEPT = "not_kept"

# Room for the old and new text of the longest note (10,000 characters each).
MAX_JSON_BYTES = 128 * 1024
MAX_SUMMARY_LENGTH = 1000
MAX_TARGET_LABEL_LENGTH = 500
MAX_SHORT_LABEL_LENGTH = 200


class SensitiveActivityData(ValueError):
    """A programming error: history must never hold credentials or raw prompts."""


class ActivityDataTooLarge(ValueError):
    """A programming error: record ids and field changes, and put the items of a bulk change in parts."""


def safe_text(value: str, max_length: int) -> str:
    """A display text: secrets replaced, and cut off when it is too long to show."""
    value = _without_secrets(value)

    if len(value) <= max_length:
        return value

    return value[: max_length - 1] + "…"


def safe_identifier(field: str, value: str) -> str:
    """An id or a key must stay exact, so one that holds a secret is refused instead of altered."""
    if _without_secrets(value) != value:
        raise SensitiveActivityData(f"{field} looks like it holds a credential")

    return value


def safe_json(field: str, value: Mapping[str, Any] | None) -> Json | None:
    """The value as JSON, with secrets replaced. A field change that this altered gets `NOT_KEPT`."""
    if value is None:
        return None

    # Turns UUIDs, dates and models into JSON first, so nested models are checked as well.
    original: Json = to_jsonable_python(dict(value))
    data: Json = _checked(field, original)

    for name, change in data.items():
        if isinstance(change, dict) and {"before", "after"} <= set(change) and change != original[name]:
            change[NOT_KEPT] = True

    size = len(json.dumps(data, ensure_ascii=False).encode("utf-8", errors="replace"))

    if size > MAX_JSON_BYTES:
        raise ActivityDataTooLarge(f"{field} takes {size} bytes, more than {MAX_JSON_BYTES}")

    return data


def _checked(path: str, value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _checked_entry(path, key, nested) for key, nested in value.items()}

    if isinstance(value, list):
        return [_checked(path, nested) for nested in value]

    if isinstance(value, str):
        return _without_secrets(value)

    return value


def _checked_entry(path: str, key: str, value: Any) -> Any:
    letters = "".join(character for character in key.casefold() if character.isalpha())

    if any(part in letters for part in SENSITIVE_KEY_PARTS):
        raise SensitiveActivityData(f"{path}.{key} looks like a credential or a raw prompt")

    safe_identifier(f"A key in {path}", key)

    return _checked(f"{path}.{key}", value)


def _without_secrets(value: str) -> str:
    for pattern, replacement in SECRET_PATTERNS:
        value = pattern.sub(replacement, value)

    return value
