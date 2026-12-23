from sqlalchemy.orm import Session

from runback.sources.models import Content, Entry


def on_content_ready(db: Session, content: Content, entry: Entry) -> None:
    """Called when a stable file has a content identity. The games slice adds the
    recording and queues the game assignment here."""
