"""Indexes that the lists of the library need on tables of other features.

They live here because only the library reads those tables page by page in these orders.
"""

from sqlalchemy import Index, text

from runback.documents.models import DocumentPage
from runback.sources.models import Entry

SHOWN = text("presence = 'present' AND hidden_at IS NULL")

# One folder in natural order, folders first.
Index("ix_entry_folder_order", Entry.parent_id, Entry.kind, Entry.sort_key, Entry.id)

# The whole library by name, and what was added last.
Index("ix_entry_shown_name", Entry.sort_key, Entry.id, postgresql_where=SHOWN)
Index("ix_entry_shown_added", Entry.first_seen_at, Entry.id, postgresql_where=SHOWN)

# Everything below a folder. The operator class lets LIKE 'folder/%' use it in any collation.
Index(
    "ix_entry_path_prefix",
    Entry.source_id,
    Entry.relative_path,
    postgresql_ops={"relative_path": "text_pattern_ops"},
)

# The few files that the owner hid.
Index("ix_entry_hidden", Entry.sort_key, Entry.id, postgresql_where=text("hidden_at IS NOT NULL"))

# Parts of words in the text of pages; `ix_document_page_search` finds whole words.
Index(
    "ix_document_page_text_trigram",
    DocumentPage.text,
    postgresql_using="gin",
    postgresql_ops={"text": "gin_trgm_ops"},
)
