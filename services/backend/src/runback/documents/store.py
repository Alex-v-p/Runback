"""Thumbnails and page pictures: files in the derived store, recorded in `derived_asset`.

Never below a source root: the settings refuse stores that overlap one.
"""

import io
import os
import tempfile
from collections.abc import Mapping
from pathlib import Path
from uuid import UUID

from PIL import Image
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.config import get_settings
from runback.core.ids import new_id
from runback.core.paths import resolve_inside
from runback.media.models import AssetKind, DerivedAsset

PICTURE_MIME_TYPE = "image/webp"

# Tells these pictures apart from those of videos.
KEY_PREFIX = "documents-"
THUMBNAIL_KEY = f"{KEY_PREFIX}480"


def page_key(page_number: int) -> str:
    return f"{KEY_PREFIX}page-{page_number}"


def save_picture(db: Session, content_id: UUID, kind: AssetKind, config_key: str, image: Image.Image) -> None:
    """Writes the picture and records it as ready. Repeating it replaces both."""
    buffer = io.BytesIO()
    image.save(buffer, "WEBP", quality=82)
    data = buffer.getvalue()

    relative_path = f"documents/{content_id}/{config_key}.webp"
    _write_atomically(resolve_inside(get_settings().derived_dir, relative_path), data)

    values = {
        "state": "ready",
        "store": "derived",
        "relative_path": relative_path,
        "mime_type": PICTURE_MIME_TYPE,
        "size_bytes": len(data),
        "width": image.width,
        "height": image.height,
        "error_code": None,
        "made_at": clock.now(),
    }
    _upsert(db, content_id, kind, config_key, values)


def record_failure(db: Session, content_id: UUID, kind: AssetKind, config_key: str, code: str) -> None:
    values = {"state": "failed", "store": "derived", "relative_path": None, "error_code": code}
    _upsert(db, content_id, kind, config_key, values)


def find_picture(db: Session, content_id: UUID, kind: AssetKind, config_key: str) -> Path | None:
    """The file of a ready picture, None when there is none (yet)."""
    asset = db.scalars(
        select(DerivedAsset).where(
            DerivedAsset.content_id == content_id,
            DerivedAsset.kind == kind,
            DerivedAsset.config_key == config_key,
            DerivedAsset.state == "ready",
        )
    ).one_or_none()

    if asset is None or asset.relative_path is None:
        return None

    path = resolve_inside(get_settings().derived_dir, asset.relative_path)

    return path if path.is_file() else None


def is_made(db: Session, content_id: UUID, kind: AssetKind, config_key: str) -> bool:
    """Whether the records hold a good picture, also when its file is gone."""
    query = select(DerivedAsset.id).where(
        DerivedAsset.content_id == content_id,
        DerivedAsset.kind == kind,
        DerivedAsset.config_key == config_key,
        DerivedAsset.state == "ready",
    )

    return db.scalar(query) is not None


def has_lost_picture(db: Session, content_id: UUID) -> bool:
    """Whether a picture that was made has no file: the store was cleared, or a backup was put back."""
    relative_paths = db.scalars(
        select(DerivedAsset.relative_path).where(
            DerivedAsset.content_id == content_id,
            DerivedAsset.config_key.startswith(KEY_PREFIX),
            DerivedAsset.state == "ready",
        )
    )
    root = get_settings().derived_dir

    return any(path is not None and not resolve_inside(root, path).is_file() for path in relative_paths)


def _upsert(
    db: Session, content_id: UUID, kind: AssetKind, config_key: str, values: Mapping[str, object]
) -> None:
    statement = insert(DerivedAsset).values(
        id=new_id(), content_id=content_id, kind=kind, config_key=config_key, **values
    )
    db.execute(
        statement.on_conflict_do_update(
            index_elements=[
                DerivedAsset.content_id,
                DerivedAsset.kind,
                DerivedAsset.config_key,
                DerivedAsset.number,
            ],
            set_=dict(values),
        )
    )


def _write_atomically(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)

    # In the target folder: a rename does not work across volumes.
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, suffix=".partial")

    with os.fdopen(descriptor, "wb") as file:
        file.write(data)

    Path(temporary).replace(target)
