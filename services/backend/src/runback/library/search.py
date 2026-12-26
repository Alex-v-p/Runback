"""Search without AI, over names, games, page text and the owner's own words.

Results come in groups, because a file name, a page of a PDF and a note are different kinds of
answers. Search words are never stored or logged here; see docs/architecture/data-safety.md.
"""

from collections.abc import Callable, Sequence
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, Integer, case, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from runback.core.names import name_key, natural_sort_key
from runback.core.pagination import Page
from runback.documents.models import DocumentPage, TextSource
from runback.games.models import Game, GameAlias, Recording, Rendition
from runback.library.availability import is_shown
from runback.library.bookmarks import (
    LibraryBookmark,
    MarkedPlace,
    load_bookmarks,
    select_bookmarks,
)
from runback.library.filters import (
    ItemFilters,
    SortDirection,
    SortKey,
    entry_ids_that_match,
    filter_conditions,
    join_library_facts,
    sort_columns,
)
from runback.library.game_titles import current_games
from runback.library.games import LibraryGame, find_shown_games, load_games
from runback.library.inputs import SearchText
from runback.library.items import LibraryItem, count_items, load_items, page_of_ids
from runback.library.models import Bookmark, Note, SavedSearch
from runback.library.notes import LibraryNote, load_notes
from runback.library.paging import (
    SortColumn,
    after,
    make_cursor,
    ordering,
    read_cursor,
    read_cursor_values,
    read_instant,
    read_integer,
    read_text,
)
from runback.library.search_words import (
    NO_MATCH,
    SearchWords,
    Snippet,
    make_snippet,
    name_matches,
    name_rank,
    page_matches,
    rank_of,
    read_words,
    text_matches,
)
from runback.moments.models import Moment
from runback.sources.models import Entry

SearchGroupName = Literal["games", "names", "text", "bookmarks", "notes"]
HitKind = Literal["game", "folder", "file", "page", "image_text", "bookmark", "note"]
QuickOpenKind = Literal["game", "folder", "recording", "saved_search"]

SEARCH_GROUPS: tuple[SearchGroupName, ...] = ("games", "names", "text", "bookmarks", "notes")

# The owner writes these by hand. More matches than this need better search words, not more pages.
MAX_OWN_WORDS = 2000


# ---------------------------------------------------------------- what the API takes and returns


class SearchFilters(ItemFilters):
    q: SearchText = Field("", description="Taken literally. Without words, the filters alone decide.")
    sort: SortKey | None = Field(None, description="For names; left out, the best match comes first.")
    direction: SortDirection = "asc"


class SearchQuery(SearchFilters):
    group_limit: Annotated[int, Field(ge=1, le=50)] = 10


class SearchGroupQuery(SearchFilters):
    limit: Annotated[int, Field(ge=1, le=200)] = 50
    cursor: Annotated[str | None, Field(max_length=8192)] = None


class SearchHit(BaseModel):
    """`item` is the file or folder to open or to show in its folder; its `parent_id` is that folder."""

    kind: HitKind
    item: LibraryItem | None = None
    game: LibraryGame | None = None
    matched_name: str | None = Field(
        None,
        description="What matched instead of the shown name: an alias, a merged title, or the title "
        "that the owner gave the recording.",
    )
    page_number: int | None = Field(None, description="The page of a PDF, from 1.")
    text_source: TextSource | None = Field(
        None, description="`embedded` text of the file, or `ocr`: recognised by the app."
    )
    snippet: Snippet | None = None
    bookmark: LibraryBookmark | None = None
    note: LibraryNote | None = None


class SearchHitPage(Page[SearchHit]):
    pass


class SearchGroup(BaseModel):
    group: SearchGroupName
    hits: list[SearchHit]
    total: int
    next_cursor: str | None


class SearchResults(BaseModel):
    groups: list[SearchGroup]


class QuickOpenHit(BaseModel):
    kind: QuickOpenKind
    id: UUID = Field(description="Of the game, folder, recording or saved search.")
    title: str
    path: str | None
    source_name: str | None


# ---------------------------------------------------------------- search


def search(db: Session, query: SearchQuery) -> SearchResults:
    """The first hits of every group."""
    groups = []

    for name in SEARCH_GROUPS:
        page = search_group(db, name, query, limit=query.group_limit, cursor=None)
        groups.append(
            SearchGroup(group=name, hits=page.items, total=page.total or 0, next_cursor=page.next_cursor)
        )

    return SearchResults(groups=groups)


def search_group(
    db: Session, group: SearchGroupName, query: SearchFilters, *, limit: int, cursor: str | None
) -> SearchHitPage:
    words = read_words(query.q)

    if words.is_empty and group != "names":
        return SearchHitPage(items=[], total=0)

    return GROUP_SEARCHES[group](db, words, query, limit, cursor)


def _search_names(
    db: Session, words: SearchWords, query: SearchFilters, limit: int, cursor: str | None
) -> SearchHitPage:
    """Files and folders by name, and recordings by the title that the owner gave them."""
    conditions = filter_conditions(db, query)
    titled = _find_titled_contents(db, words)

    if not words.is_empty:
        by_name = name_matches(Entry.name_key, words)
        conditions.append(or_(by_name, Entry.content_id.in_(titled)) if titled else by_name)

    if query.sort is None and not words.is_empty:
        best_first = SortColumn(_best_rank(words, titled), read_integer)
        columns = [best_first, *sort_columns("name", "asc")]
    else:
        columns = sort_columns(query.sort or "name", query.direction)

    list_name = f"names:{query.sort}:{query.direction}"
    ids, next_cursor = page_of_ids(db, conditions, columns, list_name, limit, cursor)
    hits = []

    for item in load_items(db, ids):
        title = titled.get(item.content_id) if item.content_id else None
        name_matched = title is None or rank_of(name_key(item.name), words) < NO_MATCH
        hits.append(
            SearchHit(
                kind="folder" if item.kind == "directory" else "file",
                item=item,
                matched_name=None if name_matched else title,
            )
        )

    return SearchHitPage(items=hits, next_cursor=next_cursor, total=count_items(db, conditions))


def _find_titled_contents(db: Session, words: SearchWords) -> dict[UUID, str]:
    """The videos whose recording has a matching title, with that title.

    Read first: a condition over both tables at once could not use the index on names.
    The database only makes a first selection; a title then has to match the way a name does, so
    "session 2" does not find "Session 12".
    """
    rows = db.execute(
        select(Rendition.content_id, Recording.title)
        .join(Recording, Recording.id == Rendition.recording_id)
        .where(Recording.title.is_not(None), text_matches(Recording.title, words))
        .order_by(Recording.id, Rendition.content_id)
        .limit(MAX_OWN_WORDS)
    )

    return {
        content_id: title
        for content_id, title in rows
        if title is not None and rank_of(name_key(title), words) < NO_MATCH
    }


def _best_rank(words: SearchWords, titled: dict[UUID, str]) -> ColumnElement[int]:
    """The rank of the name or of the title, whichever matches better."""
    by_name = name_rank(Entry.name_key, words)
    contents_by_rank: dict[int, list[UUID]] = {}

    for content_id, title in titled.items():
        contents_by_rank.setdefault(rank_of(name_key(title), words), []).append(content_id)

    if not contents_by_rank:
        return by_name

    by_title = case(
        *((Entry.content_id.in_(ids), rank) for rank, ids in contents_by_rank.items()), else_=NO_MATCH
    )

    return func.least(by_name, by_title, type_=Integer)


def _search_text(
    db: Session, words: SearchWords, query: SearchFilters, limit: int, cursor: str | None
) -> SearchHitPage:
    """One hit per page of a content, however many copies of the file there are.

    A page can have embedded and recognised text. When both match, the embedded text is shown.
    """
    hits = (
        join_library_facts(
            select(
                DocumentPage.id.label("page_id"),
                DocumentPage.page_number,
                Entry.id.label("entry_id"),
                Entry.sort_key,
            )
        )
        .join(DocumentPage, DocumentPage.content_id == Entry.content_id)
        .where(page_matches(DocumentPage.search, DocumentPage.text, words), *filter_conditions(db, query))
        .ext(distinct_on(DocumentPage.content_id, DocumentPage.page_number))
        .order_by(
            DocumentPage.content_id,
            DocumentPage.page_number,
            case((DocumentPage.text_source == "embedded", 0), else_=1),
            Entry.sort_key,
            Entry.id,
        )
        .subquery()
    )
    columns = [
        SortColumn(hits.c.sort_key, read_text),
        SortColumn(hits.c.entry_id, UUID),
        SortColumn(hits.c.page_number, read_integer),
    ]
    statement = select(hits.c.sort_key, hits.c.entry_id, hits.c.page_number, hits.c.page_id)
    total = db.scalar(select(func.count()).select_from(hits))

    if cursor is not None:
        statement = statement.where(after(columns, read_cursor("text", columns, cursor)))

    rows = db.execute(statement.order_by(*ordering(columns)).limit(limit + 1)).all()
    page = rows[:limit]
    items = {item.id: item for item in load_items(db, [row.entry_id for row in page])}
    pages = {
        found.id: found
        for found in db.scalars(
            select(DocumentPage).where(DocumentPage.id.in_([row.page_id for row in page]))
        )
    }
    result = []

    for row in page:
        found = pages[row.page_id]
        item = items[row.entry_id]
        is_image = item.media_kind == "image"
        result.append(
            SearchHit(
                kind="image_text" if is_image else "page",
                item=item,
                page_number=None if is_image else found.page_number,
                text_source=found.text_source,
                snippet=make_snippet(found.text, words),
            )
        )

    next_cursor = make_cursor("text", list(page[-1])[:3]) if len(rows) > limit else None

    return SearchHitPage(items=result, next_cursor=next_cursor, total=total)


def _search_games(
    db: Session, words: SearchWords, query: SearchFilters, limit: int, cursor: str | None
) -> SearchHitPage:
    """Filters are about files, so they do not apply to games. A game itself is never hidden."""
    if query.hidden_only:
        return SearchHitPage(items=[], total=0)

    ranked = _rank_games(db, words)
    games = find_shown_games(db, [game_id for game_id, _, _ in ranked])
    hits = [hit for hit in ranked if hit[0] in games]

    def order(hit: tuple[UUID, int, str | None]) -> tuple[int, str, str]:
        game_id, rank, _ = hit

        return rank, natural_sort_key(games[game_id].title), str(game_id)

    hits.sort(key=order)
    total = len(hits)

    if cursor is not None:
        last = tuple(read_cursor_values("games", [read_integer, read_text, read_text], cursor))
        hits = [hit for hit in hits if order(hit) > last]

    page = hits[:limit]
    views = load_games(db, [game_id for game_id, _, _ in page])

    return SearchHitPage(
        items=[
            SearchHit(kind="game", game=views[game_id], matched_name=matched_name)
            for game_id, _, matched_name in page
        ],
        next_cursor=make_cursor("games", order(page[-1])) if len(hits) > limit else None,
        total=total,
    )


def _rank_games(db: Session, words: SearchWords) -> list[tuple[UUID, int, str | None]]:
    """Current game, how well it matches, and the other name that did, when it was not the title."""
    matches: list[tuple[UUID, int, str | None]] = [
        (game.id, rank_of(game.title_key, words), None if game.merged_into_id is None else game.title)
        for game in db.scalars(select(Game).where(name_matches(Game.title_key, words)))
    ]
    aliases = db.scalars(
        select(GameAlias).where(GameAlias.state != "rejected", name_matches(GameAlias.alias_key, words))
    )
    matches += [(alias.game_id, rank_of(alias.alias_key, words), alias.alias) for alias in aliases]
    current = current_games(db, [game_id for game_id, _, _ in matches])
    best: dict[UUID, tuple[UUID, int, str | None]] = {}

    # The title before another name that matches equally well.
    for game_id, rank, matched_name in sorted(
        matches, key=lambda match: (match[1], match[2] is not None, match[2] or "")
    ):
        best.setdefault(current[game_id].id, (current[game_id].id, rank, matched_name))

    return list(best.values())


def _search_bookmarks(
    db: Session, words: SearchWords, query: SearchFilters, limit: int, cursor: str | None
) -> SearchHitPage:
    # One text, so that words can be spread over the name and the note.
    own_words = func.concat_ws(" ", Bookmark.title, Bookmark.note, Moment.title, Moment.note)
    rows = db.execute(select_bookmarks().where(text_matches(own_words, words)).limit(MAX_OWN_WORDS)).all()
    found = load_bookmarks(db, [MarkedPlace(bookmark, moment) for bookmark, moment in rows])

    def to_hit(bookmark: LibraryBookmark) -> SearchHit:
        text = " · ".join(part for part in (bookmark.title, bookmark.note) if part)

        return SearchHit(
            kind="bookmark",
            item=bookmark.item,
            page_number=bookmark.page_number,
            bookmark=bookmark,
            snippet=make_snippet(text, words),
        )

    return _page_of_own_words(db, "bookmarks", found, to_hit, query, limit, cursor)


def _search_notes(
    db: Session, words: SearchWords, query: SearchFilters, limit: int, cursor: str | None
) -> SearchHitPage:
    rows = db.scalars(
        select(Note)
        .where(Note.deleted_at.is_(None), text_matches(Note.body, words))
        .order_by(Note.created_at.desc(), Note.id.desc())
        .limit(MAX_OWN_WORDS)
    ).all()

    def to_hit(note: LibraryNote) -> SearchHit:
        return SearchHit(kind="note", item=note.item, note=note, snippet=make_snippet(note.body, words))

    return _page_of_own_words(db, "notes", load_notes(db, rows), to_hit, query, limit, cursor)


def _page_of_own_words[Found: (LibraryBookmark, LibraryNote)](
    db: Session,
    list_name: str,
    found: Sequence[Found],
    to_hit: Callable[[Found], SearchHit],
    query: SearchFilters,
    limit: int,
    cursor: str | None,
) -> SearchHitPage:
    """Newest first. What belongs to a hidden file stays out, like the file itself."""
    matching = entry_ids_that_match(db, [row.item.id for row in found if row.item], query)
    shown = [row for row in found if row.item is not None and row.item.id in matching]
    total = len(shown)

    if cursor is not None:
        last = tuple(read_cursor_values(list_name, [read_instant, UUID], cursor))
        shown = [row for row in shown if (row.created_at, row.id) < last]

    page = shown[:limit]

    return SearchHitPage(
        items=[to_hit(row) for row in page],
        next_cursor=make_cursor(list_name, [page[-1].created_at, page[-1].id])
        if len(shown) > limit
        else None,
        total=total,
    )


type GroupSearch = Callable[[Session, SearchWords, SearchFilters, int, str | None], SearchHitPage]

GROUP_SEARCHES: dict[SearchGroupName, GroupSearch] = {
    "games": _search_games,
    "names": _search_names,
    "text": _search_text,
    "bookmarks": _search_bookmarks,
    "notes": _search_notes,
}


# ---------------------------------------------------------------- quick open


def quick_open(db: Session, text: str, *, limit: int) -> list[QuickOpenHit]:
    """Games, folders, recordings and saved searches by name, best match first."""
    words = read_words(text)

    if words.is_empty:
        return []

    ranked = [
        *_quick_games(db, words),
        *_quick_entries(db, words, limit),
        *_quick_titled_recordings(db, words, limit),
        *_quick_saved_searches(db, words),
    ]
    kinds: list[QuickOpenKind] = ["game", "folder", "recording", "saved_search"]
    ranked.sort(
        key=lambda hit: (hit[0], kinds.index(hit[1].kind), natural_sort_key(hit[1].title), str(hit[1].id))
    )
    best: dict[tuple[QuickOpenKind, UUID], QuickOpenHit] = {}

    # A recording can match by its own title and by the name of several files.
    for _, hit in ranked:
        best.setdefault((hit.kind, hit.id), hit)

    return list(best.values())[:limit]


type RankedHit = tuple[int, QuickOpenHit]


def _quick_games(db: Session, words: SearchWords) -> list[RankedHit]:
    ranks = {game_id: rank for game_id, rank, _ in _rank_games(db, words)}

    return [
        (ranks[game_id], QuickOpenHit(kind="game", id=game_id, title=game.title, path=None, source_name=None))
        for game_id, game in find_shown_games(db, ranks).items()
    ]


def _quick_entries(db: Session, words: SearchWords, limit: int) -> list[RankedHit]:
    hits: list[RankedHit] = []

    # Apart from each other, so that many matching videos do not push out a folder.
    for is_wanted in (Entry.kind == "directory", Entry.media_kind == "video"):
        columns = [
            SortColumn(name_rank(Entry.name_key, words), read_integer),
            SortColumn(Entry.sort_key, read_text),
            SortColumn(Entry.id, UUID),
        ]
        conditions = [
            is_wanted,
            name_matches(Entry.name_key, words),
            Entry.presence == "present",
            Entry.relative_path != "",
            is_shown(),
        ]
        ids, _ = page_of_ids(db, conditions, columns, "quick-open", limit, None)

        for item in load_items(db, ids):
            hit = _entry_hit(item)

            if hit is not None:
                hits.append((rank_of(name_key(item.name), words), hit))

    return hits


def _entry_hit(item: LibraryItem) -> QuickOpenHit | None:
    if item.kind == "file" and item.recording_id is None:
        # Not identified yet, for example while it is still being written.
        return None

    return QuickOpenHit(
        kind="folder" if item.kind == "directory" else "recording",
        id=item.recording_id or item.id,
        title=item.name,
        path=item.path,
        source_name=item.source.display_name,
    )


def _quick_titled_recordings(db: Session, words: SearchWords, limit: int) -> list[RankedHit]:
    """Recordings that the owner gave a title of their own."""
    rows = db.execute(
        join_library_facts(select(Recording.id, Recording.title, Entry.id.label("entry_id")))
        .where(
            Recording.title.is_not(None),
            text_matches(Recording.title, words),
            Entry.presence == "present",
            is_shown(),
        )
        .ext(distinct_on(Recording.id))
        .order_by(Recording.id, Entry.id)
        .limit(MAX_OWN_WORDS)
    ).all()
    ranked = [(rank_of(name_key(row.title), words), row) for row in rows]
    matching = [(rank, row) for rank, row in ranked if rank < NO_MATCH]
    matching.sort(key=lambda match: (match[0], natural_sort_key(match[1].title), str(match[1].id)))
    best = matching[:limit]
    items = {item.id: item for item in load_items(db, [row.entry_id for _, row in best])}

    return [
        (
            rank,
            QuickOpenHit(
                kind="recording",
                id=row.id,
                title=row.title,
                path=items[row.entry_id].path,
                source_name=items[row.entry_id].source.display_name,
            ),
        )
        for rank, row in best
    ]


def _quick_saved_searches(db: Session, words: SearchWords) -> list[RankedHit]:
    rows = db.scalars(select(SavedSearch).where(SavedSearch.deleted_at.is_(None)))
    ranked = [(rank_of(name_key(row.name), words), row) for row in rows]

    return [
        (rank, QuickOpenHit(kind="saved_search", id=row.id, title=row.name, path=None, source_name=None))
        for rank, row in ranked
        if rank < NO_MATCH
    ]
