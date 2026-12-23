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

# Secrets that can hide inside an ordinary value, such as an error message. The match is replaced.
SECRET_VALUE_PATTERNS = (
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
    re.compile(r"(?<=://)[^/\s:@]*:[^/\s@]+(?=@)"),
    re.compile(r"\$argon2[a-z]*\$[A-Za-z0-9$=,+/]+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*", re.DOTALL),
)
REMOVED = "[removed]"

# Room for the old and new text of the longest note (10,000 characters each).
MAX_JSON_BYTES = 128 * 1024
MAX_SUMMARY_LENGTH = 1000
MAX_TARGET_LABEL_LENGTH = 500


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


def safe_json(field: str, value: Mapping[str, Any] | None) -> Json | None:
    if value is None:
        return None

    # Turns UUIDs, dates and models into JSON first, so nested models are checked as well.
    data: Json = _checked(field, to_jsonable_python(dict(value)))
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

    return _checked(f"{path}.{key}", value)


def _without_secrets(value: str) -> str:
    for pattern in SECRET_VALUE_PATTERNS:
        value = pattern.sub(REMOVED, value)

    return value
