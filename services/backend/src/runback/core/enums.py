"""String enums shared by several features, and the CHECK constraint that goes with any of them.

An enum is a `Literal` alias: the same alias types the model column, the API schema and (through
`one_of`) the database constraint. A feature's own enums live in its `models.py`.
"""

from typing import Any, Literal, get_args

from sqlalchemy import CheckConstraint

ActorType = Literal["owner", "app", "connector", "ai"]
Origin = Literal["suggested", "owner"]
ReviewState = Literal["suggested", "accepted", "rejected"]
MediaKind = Literal["video", "image", "pdf", "other"]
# Whether the owner accepted what Runback had found, or chose something else.
Answer = Literal["confirmed", "chosen"]


def one_of(column: str, values: Any) -> CheckConstraint:
    """A CHECK that `column` holds one of the values of a `Literal` alias (NULL passes)."""
    allowed = ", ".join(f"'{value}'" for value in get_args(values))

    return CheckConstraint(f"{column} IN ({allowed})", name=column)
