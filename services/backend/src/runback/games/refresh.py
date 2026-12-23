"""Works out what the library means: recordings, games, copies, playthroughs and dates.

`refresh_library` recomputes everything that is not an owner decision, from the files that are present.
It may run at any time and any number of times: the same files and decisions give the same result, in
whatever order the files were found. It never changes an owner decision, a path or a file.

Which game wins, for a file: a correction on the file or its recording, on the nearest folder, on a higher
folder, on a name pattern, and only then a suggestion. The newest correction wins within one level.

A correction on a recording is about the versions it had at that moment. So a correction from before two
recordings became one speaks for its own version only, and when the versions end up under different games
the recording has none until the owner chooses for the recording as a whole.
"""

import fnmatch
import hashlib
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any, Literal, NamedTuple, TypedDict
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.core import clock
from runback.core.db import Json
from runback.core.enums import Origin
from runback.core.ids import new_id
from runback.core.names import name_key
from runback.games.copies import CopySuggestion, VideoFile, find_copies
from runback.games.dates import read_dates
from runback.games.models import (
    CompanionLink,
    CopyCandidate,
    DismissedSuggestion,
    Game,
    GameAssignment,
    GameRule,
    Playthrough,
    Recording,
    Rendition,
)
from runback.games.recognition import CONFIDENCE, ClueKind, TitleClue, read_folders
from runback.games.titlebook import TitleBook
from runback.games.titles import (
    is_container_name,
    is_run_name,
    relation_by_abbreviation,
    titles_in_file_name,
)
from runback.media.models import MediaProbe
from runback.sources.models import Dataset, Entry, EntryContent, Source

LIBRARY_LOCK = "runback.games.library"
# Rows per INSERT: PostgreSQL accepts at most 65535 parameters.
BATCH_SIZE = 2000

RecordingState = Literal["known", "conflict", "none"]


class GameCandidate(TypedDict):
    """A game the file may belong to. `game_id` is None when the title has no game yet."""

    game_id: str | None
    title: str
    kind: ClueKind
    reason: str
    confidence: float


class GameOption(TypedDict):
    """One side of a conflict: files of one recording that fall under different games."""

    game_id: str | None
    origin: Origin
    reason: str
    entry_id: str


class RecordingEvidence(TypedDict):
    state: RecordingState
    reason: str
    candidates: list[GameCandidate]
    options: list[GameOption]


class FileRow(NamedTuple):
    id: UUID
    source_id: UUID
    dataset_id: UUID
    dataset_path: str
    year: int | None
    kind: str
    name: str
    path: str
    media_kind: str | None
    content_id: UUID | None

    @property
    def folders(self) -> tuple[str, ...]:
        """Folders inside the dataset, top first. For a folder, itself included."""
        inside = self.path.removeprefix(self.dataset_path).strip("/")
        parts = tuple(inside.split("/")) if inside else ()

        return parts if self.kind == "directory" else parts[:-1]

    @property
    def stem(self) -> str:
        return PurePosixPath(self.name).stem


@dataclass(frozen=True)
class Verdict:
    """The game of one entry."""

    game_id: UUID | None
    origin: Origin
    reason: str
    kind: str
    confidence: float | None = None
    rule: GameRule | None = None
    candidates: tuple[GameCandidate, ...] = ()

    @property
    def sure(self) -> bool:
        """Counts for the recording: an owner correction, or a suggestion with a game."""
        return self.rule is not None or self.game_id is not None

    @property
    def evidence(self) -> Json:
        return {"kind": self.kind, "candidates": list(self.candidates)}


class Vote(NamedTuple):
    """What one file says about the game of its recording."""

    entry_id: UUID
    path: str
    verdict: Verdict


@dataclass
class RefreshResult:
    new_games: list[Game] = field(default_factory=list)
    new_copy_suggestions: int = 0
    # Old and new game, for entries and recordings whose game changed.
    entries: dict[UUID, tuple[UUID | None, UUID | None]] = field(default_factory=dict)
    recordings: dict[UUID, tuple[UUID | None, UUID | None]] = field(default_factory=dict)
    # Recordings that this refresh brought into conflict.
    new_conflicts: list[UUID] = field(default_factory=list)
    # Recordings that are no longer suggested for the playthrough they were in, by recording.
    left_suggestions: dict[UUID, UUID] = field(default_factory=dict)
    # The earlier game of suggested playthroughs that followed their folder, by playthrough.
    followed_folder: dict[UUID, UUID] = field(default_factory=dict)


def lock_library(db: Session) -> None:
    """One change to games at a time. Held until the transaction ends; safe to ask for twice."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(LIBRARY_LOCK, 0))))


def refused_game_key(recording_id: UUID, game_id: UUID | str | None, title: str) -> str:
    """The `DismissedSuggestion` for "this recording is not that game".

    A title is hashed, because the key also names a field in the history. That refuses names that look like
    a credential, such as "Secret of Mana", and splits them at a dot.
    """
    if game_id is not None:
        return f"not_game:{recording_id}:{game_id}"

    title_hash = hashlib.sha256(name_key(title).encode()).hexdigest()

    return f"not_game:{recording_id}:title-{title_hash}"


def refresh_library(db: Session) -> RefreshResult:
    lock_library(db)
    db.flush()

    return _Refresh(db).run()


def add_recordings(db: Session, content_ids: Iterable[UUID]) -> None:
    """Gives every video content a recording of its own. Contents that have one keep it."""
    wanted = sorted(set(content_ids))

    if not wanted:
        return

    known = set(db.scalars(select(Rendition.content_id).where(Rendition.content_id.in_(wanted))))
    missing = [content_id for content_id in wanted if content_id not in known]

    for start in range(0, len(missing), BATCH_SIZE):
        recording_of = {content_id: new_id() for content_id in missing[start : start + BATCH_SIZE]}
        db.execute(
            insert(Recording),
            [{"id": recording_id, "origin": "suggested"} for recording_id in recording_of.values()],
        )
        statement = insert(Rendition).values(
            [
                {
                    "id": new_id(),
                    "recording_id": recording_id,
                    "content_id": content_id,
                    "role": "original",
                    "part_index": 0,
                    "offset_ms": 0,
                    "alignment": "verified",
                    "link_state": "accepted",
                }
                for content_id, recording_id in recording_of.items()
            ]
        )
        used = db.scalars(
            statement.on_conflict_do_nothing(index_elements=[Rendition.content_id]).returning(
                Rendition.recording_id
            )
        )
        unused = set(recording_of.values()) - set(used)

        if unused:
            # Another transaction was first for these contents.
            db.execute(delete(Recording).where(Recording.id.in_(unused)))


class _Refresh:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.result = RefreshResult()

        files = self._load_files()
        self.files = [row for row in files if row.kind == "file"]
        self.videos = [row for row in self.files if row.media_kind == "video" and row.content_id is not None]
        folders = [row for row in files if row.kind == "directory"]
        # A correction can be on any folder. But a year folder itself is not a game, whichever dataset
        # its entry is filed under.
        self.directory_ids = {(row.source_id, row.path): row.id for row in folders}
        roots = {
            (source_id, path)
            for source_id, path in db.execute(select(Dataset.source_id, Dataset.relative_path))
        }
        self.directories = [row for row in folders if (row.source_id, row.path) not in roots]

        add_recordings(db, (row.content_id for row in self.videos if row.content_id is not None))

        self.recordings = {
            recording.id: recording
            for recording in db.scalars(select(Recording).where(Recording.merged_into_id.is_(None)))
        }
        self.renditions = {rendition.content_id: rendition for rendition in db.scalars(select(Rendition))}
        self.probes = {
            content_id: (duration_ms, tags)
            for content_id, duration_ms, tags in db.execute(
                select(MediaProbe.content_id, MediaProbe.duration_ms, MediaProbe.tags)
            )
        }
        self.refused = set(
            db.scalars(select(DismissedSuggestion.key).where(DismissedSuggestion.key.startswith("not_game:")))
        )
        self.contents_of: dict[UUID, list[UUID]] = defaultdict(list)
        self.files_of: dict[UUID, list[FileRow]] = defaultdict(list)

        for rendition in sorted(self.renditions.values(), key=lambda item: item.id):
            self.contents_of[rendition.recording_id].append(rendition.content_id)

        for row in self.videos:
            recording_id = self._recording_id(row)

            if recording_id is not None:
                self.files_of[recording_id].append(row)

    def run(self) -> RefreshResult:
        copies = self._suggest_copies()
        self.titles = TitleBook(self.db)
        self.copy_titles = self._copies_folder_titles(copies)
        self.result.new_games = self.titles.add_titles(self._sure_titles())
        self.db.flush()

        self.game_titles = {game.title_key: game for game in reversed(self.titles.live_games())}
        self._load_rules()

        verdicts = {row.id: self._verdict(row) for row in (*self.files, *self.directories)}
        self._add_copy_candidates(verdicts, copies)
        decisions = {
            recording_id: self._decide_recording(recording_id, rows, verdicts)
            for recording_id, rows in self.files_of.items()
        }
        self._decide_recordings_without_files(decisions)
        self._save_recording_games(decisions)
        self._share_between_versions(verdicts)
        self._save_assignments(verdicts)
        self._suggest_playthroughs(verdicts)
        self._save_dates()
        self.db.flush()

        return self.result

    # ------------------------------------------------------------ reading

    def _load_files(self) -> list[FileRow]:
        """Every present file and folder of the sources in use, hidden ones included."""
        rows = self.db.execute(
            select(
                Entry.id,
                Entry.source_id,
                Entry.dataset_id,
                Dataset.relative_path,
                Dataset.year,
                Entry.kind,
                Entry.name,
                Entry.relative_path,
                Entry.media_kind,
                Entry.content_id,
            )
            .join(Dataset, Dataset.id == Entry.dataset_id)
            .join(Source, Source.id == Entry.source_id)
            .where(Entry.presence == "present", Source.removed_at.is_(None))
            .order_by(Entry.source_id, Entry.relative_path, Entry.id)
        )

        return [FileRow._make(values) for values in rows]

    def _recording_id(self, row: FileRow) -> UUID | None:
        rendition = self.renditions.get(row.content_id) if row.content_id else None

        return None if rendition is None else rendition.recording_id

    def _duration(self, content_id: UUID | None) -> int | None:
        duration_ms, _ = self.probes.get(content_id, (None, None)) if content_id else (None, None)

        return duration_ms

    # ------------------------------------------------------------ copies

    def _suggest_copies(self) -> list[CopySuggestion]:
        saved = {
            frozenset({candidate.content_id, candidate.other_content_id}): candidate
            for candidate in self.db.scalars(select(CopyCandidate))
        }
        rejected = frozenset(pair for pair, candidate in saved.items() if candidate.state == "rejected")
        found = find_copies(
            [
                VideoFile(
                    key=row.content_id,
                    root=row.dataset_id,
                    folders=row.folders,
                    stem=row.stem,
                    duration_ms=self._duration(row.content_id),
                    in_year_folder=row.year is not None,
                )
                for row in self.videos
                if row.content_id is not None
            ],
            rejected,
        )
        # A length that became known later does not reopen a decision by suggesting another relation.
        found = [item for item in found if not _is_decided_otherwise(saved.get(_pair(item)), item)]
        current: set[frozenset[UUID]] = set()

        for suggestion in found:
            pair = _pair(suggestion)
            current.add(pair)

            if self._same_recording(suggestion):
                continue

            existing = saved.get(pair)

            if existing is not None and existing.state != "suggested":
                continue

            values: dict[str, Any] = {
                "content_id": suggestion.original,
                "other_content_id": suggestion.copy,
                "relation": suggestion.relation,
                "evidence": _copy_evidence(suggestion),
            }

            if existing is None:
                confidence = 0.3 if suggestion.ambiguous else 0.6
                self.db.add(CopyCandidate(**values, confidence=confidence))
                self.result.new_copy_suggestions += 1
                continue

            for name, value in values.items():
                if getattr(existing, name) != value:
                    setattr(existing, name, value)

        present = {row.content_id for row in self.videos}

        # A suggestion that the names or lengths no longer support. Never one the owner decided on,
        # and not while one of the files is gone: it may come back.
        for pair, candidate in saved.items():
            if candidate.state == "suggested" and pair not in current and pair <= present:
                self.db.delete(candidate)

        self.db.flush()

        return found

    def _same_recording(self, suggestion: CopySuggestion) -> bool:
        original = self.renditions[suggestion.original]
        copy = self.renditions[suggestion.copy]

        return original.recording_id == copy.recording_id

    def _copies_folder_titles(self, copies: list[CopySuggestion]) -> dict[UUID, set[tuple[str, str]]]:
        rows_of: dict[UUID | None, list[FileRow]] = defaultdict(list)

        for row in self.videos:
            rows_of[row.content_id].append(row)

        titles: dict[UUID, set[tuple[str, str]]] = defaultdict(set)

        for suggestion in copies:
            if suggestion.ambiguous or suggestion.relation != "same_timeline":
                continue

            if suggestion.folder_relation != "copies_folder":
                continue

            own_titles = {
                name_key(row.folders[0])
                for row in rows_of[suggestion.original]
                if row.year is not None and row.folders and not is_container_name(row.folders[0])
            }

            for row in rows_of[suggestion.copy]:
                if row.year is not None or len(row.folders) < 2 or is_container_name(row.folders[1]):
                    continue

                # "Exports/Boss fights" of a recording that already has a game is not a new title.
                if own_titles <= {name_key(row.folders[1])}:
                    titles[row.dataset_id].add((row.folders[0], row.folders[1]))

        return titles

    def _sure_titles(self) -> list[str]:
        """Titles for which a game is made. Folders count, so an empty game folder is a game as well."""
        titles = [
            row.folders[0]
            for row in self.directories
            if row.year is not None and len(row.folders) == 1 and not is_container_name(row.folders[0])
        ]
        # Also from files, in case their folder has no entry of its own.
        titles += {
            (row.dataset_id, row.folders[0]): row.folders[0]
            for row in self.files
            if row.year is not None and row.folders and not is_container_name(row.folders[0])
        }.values()
        titles += [title for pairs in self.copy_titles.values() for _, title in pairs]

        return titles

    # ------------------------------------------------------------ the game of a file or folder

    def _load_rules(self) -> None:
        active = self.db.scalars(
            select(GameRule)
            .where(GameRule.revoked_at.is_(None))
            .order_by(GameRule.created_at.desc(), GameRule.id.desc())
        ).all()
        # For a recording that became a copy: which one it is part of now, and since when.
        self.joined: dict[UUID, tuple[UUID, datetime]] = {
            UUID(candidate.merged["copy_recording_id"]): (
                UUID(candidate.merged["recording_id"]),
                candidate.decided_at,
            )
            for candidate in self.db.scalars(select(CopyCandidate).where(CopyCandidate.state == "accepted"))
            if candidate.merged is not None and candidate.decided_at is not None
        }
        self.entry_rules: dict[UUID, GameRule] = {}
        # Newest first, by the recording that the owner corrected.
        self.recording_rules: dict[UUID, list[GameRule]] = defaultdict(list)
        self.patterns: list[GameRule] = []

        # Newest first, so `setdefault` keeps the one that wins.
        for rule in active:
            if rule.scope in ("entry", "folder") and rule.entry_id is not None:
                self.entry_rules.setdefault(rule.entry_id, rule)
            elif rule.scope == "recording" and rule.recording_id is not None:
                self.recording_rules[rule.recording_id].append(rule)
            elif rule.scope == "pattern":
                self.patterns.append(rule)

    def _verdict(self, row: FileRow) -> Verdict:
        return self._corrected(row) or self._suggested(row)

    def _corrected(self, row: FileRow) -> Verdict | None:
        rule = self._closest_rule(row) or self._folder_rule(row) or self._pattern_rule(row)

        if rule is None:
            return None

        reasons = {
            "entry": "You chose this for this file.",
            "recording": "You chose this for this recording.",
            "folder": "You chose this for a folder it is in.",
            "pattern": f"You chose this for names like “{rule.pattern}”.",
        }

        return Verdict(
            self.titles.final_id(rule.game_id), "owner", reasons[rule.scope], f"{rule.scope}_rule", rule=rule
        )

    def _closest_rule(self, row: FileRow) -> GameRule | None:
        """On the file itself or on its recording: one level, so the newest of the two."""
        if row.kind == "directory":
            return None

        own = self.entry_rules.get(row.id)

        # Other bytes at the same path are another video, which the owner has not judged.
        if own is not None and own.content_id not in (None, row.content_id):
            own = None

        shared = self._rule_on_recording(row.content_id) if row.content_id else None

        return _newest(own, shared)

    def _rule_on_recording(self, content_id: UUID) -> GameRule | None:
        """The newest correction on a recording that this content was a version of at that moment."""
        rendition = self.renditions.get(content_id)

        if rendition is None:
            return None

        recording_id = rendition.home_recording_id or rendition.recording_id
        newest = next(iter(self.recording_rules.get(recording_id, ())), None)

        while recording_id in self.joined:
            recording_id, since = self.joined[recording_id]
            rules = self.recording_rules.get(recording_id, ())
            newest = _newest(newest, next((rule for rule in rules if rule.created_at >= since), None))

        return newest

    def _folder_rule(self, row: FileRow) -> GameRule | None:
        path = row.path if row.kind == "directory" else _parent(row.path)

        while True:
            directory_id = self.directory_ids.get((row.source_id, path))
            rule = self.entry_rules.get(directory_id) if directory_id else None

            # The folder of a whole source, the highest there is, has an empty path.
            if rule is not None or not path:
                return rule

            path = _parent(path)

    def _pattern_rule(self, row: FileRow) -> GameRule | None:
        if row.kind == "directory":
            return None

        for rule in self.patterns:
            if rule.source_id in (None, row.source_id) and matches_pattern(row.name, rule.pattern or ""):
                return rule

        return None

    def _suggested(self, row: FileRow) -> Verdict:
        clue = read_folders(
            row.folders,
            in_year_folder=row.year is not None,
            is_known_title=lambda title: self.titles.find(title) is not None,
            copies_folder_titles=self.copy_titles.get(row.dataset_id, ()),
        )
        game = self.titles.find(clue.title) if clue.title is not None and clue.sure else None

        if game is not None:
            return Verdict(game.id, "suggested", clue.reason, clue.kind, CONFIDENCE[clue.kind])

        candidates = self._folder_candidates(clue)

        if row.kind == "file":
            candidates += self._file_name_candidates(row)

        candidates = self._without_refused(row, candidates)

        return Verdict(None, "suggested", clue.reason, clue.kind, candidates=tuple(candidates))

    def _folder_candidates(self, clue: TitleClue) -> list[GameCandidate]:
        candidates: list[GameCandidate] = []

        for title in (clue.title, clue.other_title):
            if title is None:
                continue

            game = self.titles.find(title)
            candidates.append(_candidate(game, title, clue.kind, clue.reason))

            if game is not None:
                continue

            for other in self.titles.live_games():
                kind = relation_by_abbreviation(title, other.title)

                if kind is not None:
                    reason = f"The folder name “{title}” may be short for “{other.title}”."
                    candidates.append(
                        _candidate(
                            other, other.title, "initials" if kind == "initials" else "numeral", reason
                        )
                    )

        return candidates

    def _file_name_candidates(self, row: FileRow) -> list[GameCandidate]:
        found = titles_in_file_name(row.stem, self.game_titles)
        games = [self.game_titles[key] for key in sorted(found)]

        return [
            _candidate(game, game.title, "file_name", f"The file name contains “{game.title}”.")
            for game in games
        ]

    def _without_refused(self, row: FileRow, candidates: list[GameCandidate]) -> list[GameCandidate]:
        recording_id = self._recording_id(row)

        if recording_id is None:
            return candidates

        return [
            candidate
            for candidate in candidates
            if refused_game_key(recording_id, candidate["game_id"], candidate["title"]) not in self.refused
        ]

    def _add_copy_candidates(self, verdicts: dict[UUID, Verdict], copies: list[CopySuggestion]) -> None:
        """A file without a game may be the same recording as one that has it. Only a hint until accepted."""
        rows_of: dict[UUID | None, list[FileRow]] = defaultdict(list)

        for row in self.videos:
            rows_of[row.content_id].append(row)

        # Judged before any hint is added, so the order of the pairs does not matter.
        hints: dict[UUID, list[GameCandidate]] = defaultdict(list)

        for suggestion in copies:
            if suggestion.relation != "same_timeline" or self._same_recording(suggestion):
                continue

            for mine, other in (
                (suggestion.original, suggestion.copy),
                (suggestion.copy, suggestion.original),
            ):
                for other_row in rows_of[other]:
                    game = self.titles.final(verdicts[other_row.id].game_id)

                    if game is None:
                        continue

                    reason = (
                        f"It may be the same recording as “{other_row.name}”, which is in “{game.title}”."
                    )
                    hint = _candidate(game, game.title, "possible_copy", reason)

                    for row in rows_of[mine]:
                        if not verdicts[row.id].sure:
                            hints[row.id] += self._without_refused(row, [hint])

        for entry_id, found in hints.items():
            verdict = verdicts[entry_id]
            merged = {
                (candidate["game_id"], candidate["title"]): candidate
                for candidate in (*verdict.candidates, *sorted(found, key=lambda hint: hint["title"]))
            }
            verdicts[entry_id] = Verdict(
                None,
                "suggested",
                verdict.reason,
                verdict.kind,
                candidates=tuple(
                    sorted(
                        merged.values(), key=lambda candidate: (-candidate["confidence"], candidate["title"])
                    )
                ),
            )

    # ------------------------------------------------------------ the game of a recording

    def _decide_recording(
        self, recording_id: UUID, rows: list[FileRow], verdicts: dict[UUID, Verdict]
    ) -> tuple[Verdict, RecordingEvidence]:
        judged = [Vote(row.id, row.path, verdicts[row.id]) for row in rows]
        by_content: dict[UUID | None, list[Vote]] = defaultdict(list)

        for row, vote in zip(rows, judged, strict=True):
            by_content[row.content_id].append(vote)

        votes = [vote for found in by_content.values() for vote in _votes_of_version(found)]
        votes += self._votes_of_absent_versions(recording_id, by_content.keys())
        games = {vote.verdict.game_id for vote in votes}

        if len(games) > 1:
            options: dict[UUID | None, GameOption] = {}

            for entry_id, _, verdict in votes:
                option = GameOption(
                    game_id=None if verdict.game_id is None else str(verdict.game_id),
                    origin=verdict.origin,
                    reason=verdict.reason,
                    entry_id=str(entry_id),
                )
                options.setdefault(verdict.game_id, option)

            reason = "The files of this recording are under different games."
            evidence = _evidence("conflict", reason, options=list(options.values()))
            return Verdict(None, "suggested", reason, "conflict"), evidence

        if votes:
            owned = [vote.verdict for vote in votes if vote.verdict.origin == "owner"]
            chosen = max(owned, key=_rule_age) if owned else max(votes, key=_vote_strength).verdict
            return chosen, _evidence("known", chosen.reason)

        candidates = {
            (candidate["game_id"], candidate["title"]): candidate
            for vote in judged
            for candidate in vote.verdict.candidates
        }
        reason = judged[0].verdict.reason
        ranked = sorted(candidates.values(), key=lambda item: (-item["confidence"], item["title"]))

        return Verdict(None, "suggested", reason, "none"), _evidence("none", reason, candidates=ranked)

    def _votes_of_absent_versions(self, recording_id: UUID, present: Collection[UUID | None]) -> list[Vote]:
        """The owner's corrections on versions whose files are gone still count."""
        votes: list[Vote] = []

        for content_id in self.contents_of[recording_id]:
            rule = None if content_id in present else self._rule_on_recording(content_id)
            entry = None if rule is None else self._last_file_of(content_id)

            if rule is not None and entry is not None:
                votes.append(Vote(entry.id, entry.relative_path, self._recording_verdict(rule)))

        return votes

    def _last_file_of(self, content_id: UUID) -> Entry | None:
        """Where a content that is not present was seen last. That file may hold other bytes now."""
        return self.db.scalars(
            select(Entry)
            .join(EntryContent, EntryContent.entry_id == Entry.id)
            .where(EntryContent.content_id == content_id)
            .order_by(EntryContent.valid_from.desc(), Entry.id)
            .limit(1)
        ).one_or_none()

    def _recording_verdict(self, rule: GameRule) -> Verdict:
        reason = "You chose this for this recording."

        return Verdict(self.titles.final_id(rule.game_id), "owner", reason, "recording_rule", rule=rule)

    def _decide_recordings_without_files(
        self, decisions: dict[UUID, tuple[Verdict, RecordingEvidence]]
    ) -> None:
        """A recording whose files are gone keeps its game, but a correction on it still applies."""
        for recording_id in self.recordings.keys() - decisions.keys():
            rules = [self._rule_on_recording(item) for item in self.contents_of[recording_id]]
            verdicts = [self._recording_verdict(rule) for rule in rules if rule is not None]

            # Versions that disagree stay as they were: undecided, or settled before the files went.
            if len({verdict.game_id for verdict in verdicts}) == 1:
                newest = max(verdicts, key=_rule_age)
                decisions[recording_id] = (newest, _evidence("known", newest.reason))

    def _save_recording_games(self, decisions: dict[UUID, tuple[Verdict, RecordingEvidence]]) -> None:
        for recording_id, (verdict, evidence) in decisions.items():
            recording = self.recordings[recording_id]
            before = recording.game_id
            was_conflict = (recording.game_evidence or {}).get("state") == "conflict"

            if before != verdict.game_id:
                self.result.recordings[recording_id] = (before, verdict.game_id)

            if evidence["state"] == "conflict" and not was_conflict:
                self.result.new_conflicts.append(recording_id)

            known = verdict.game_id is not None or verdict.origin == "owner"
            values: dict[str, Any] = {
                "game_id": verdict.game_id,
                "game_origin": verdict.origin if known else None,
                "game_evidence": dict(evidence),
            }

            # Only real changes, so a refresh that finds nothing new leaves `updated_at` alone.
            for name, value in values.items():
                if getattr(recording, name) != value:
                    setattr(recording, name, value)

    def _share_between_versions(self, verdicts: dict[UUID, Verdict]) -> None:
        """A version in a folder without a title belongs to the game of its recording."""
        for recording_id, rows in self.files_of.items():
            recording = self.recordings[recording_id]

            if recording.game_id is None or len(rows) < 2:
                continue

            # A correction on one file is about that file only.
            if any(rule is not None and rule.scope == "entry" for rule in map(self._closest_rule, rows)):
                continue

            for row in rows:
                if not verdicts[row.id].sure:
                    verdicts[row.id] = Verdict(
                        recording.game_id,
                        "suggested",
                        "Another version of this recording is in this game.",
                        "other_version",
                        CONFIDENCE["other_version"],
                    )

    def _save_assignments(self, verdicts: dict[UUID, Verdict]) -> None:
        saved = {assignment.entry_id: assignment for assignment in self.db.scalars(select(GameAssignment))}
        directory_ids = {row.id for row in self.directories}
        rows: list[dict[str, Any]] = []
        obsolete: list[UUID] = []

        for entry_id, verdict in verdicts.items():
            existing = saved.get(entry_id)
            before = existing.game_id if existing else None

            if before != verdict.game_id:
                self.result.entries[entry_id] = (before, verdict.game_id)

            # A folder without a game needs no row; a file does, for the reason.
            if entry_id in directory_ids and not verdict.sure:
                if existing is not None:
                    obsolete.append(entry_id)

                continue

            values: dict[str, Any] = {
                "entry_id": entry_id,
                "game_id": verdict.game_id,
                "origin": verdict.origin,
                "confidence": verdict.confidence,
                "reason": verdict.reason,
                "evidence": verdict.evidence,
                "rule_id": verdict.rule.id if verdict.rule else None,
            }

            if existing is None or not _is_saved(existing, values):
                rows.append({**values, "computed_at": clock.now()})

        for start in range(0, len(rows), BATCH_SIZE):
            statement = insert(GameAssignment).values(rows[start : start + BATCH_SIZE])
            changed = {
                column.name: statement.excluded[column.name]
                for column in GameAssignment.__table__.columns
                if column.name != "entry_id"
            }
            self.db.execute(
                statement.on_conflict_do_update(index_elements=[GameAssignment.entry_id], set_=changed)
            )

        if obsolete:
            self.db.execute(delete(GameAssignment).where(GameAssignment.entry_id.in_(obsolete)))

        # The bulk statements went past the objects that were loaded for the comparison.
        for assignment in saved.values():
            self.db.expire(assignment)

    # ------------------------------------------------------------ playthroughs, companions, dates

    def _suggest_playthroughs(self, verdicts: dict[UUID, Verdict]) -> None:
        """A folder such as "Run A" inside a game suggests a playthrough. Owner grouping is left alone."""
        playthroughs = {
            playthrough.folder_entry_id: playthrough
            for playthrough in self.db.scalars(
                select(Playthrough).where(Playthrough.folder_entry_id.is_not(None))
            )
        }
        run_names = {row.id: row.name for row in self.directories}

        suggested: dict[UUID, Playthrough | None] = {}
        # A suggested playthrough can hold recordings of the owner as well. It stays with their game.
        held = {
            (recording.playthrough_id, recording.game_id)
            for recording in self.recordings.values()
            if recording.playthrough_origin == "owner"
        }

        # First the playthroughs with their games. One recording can move a playthrough to another game, and
        # then it is not for those of its earlier game any more, whatever the order.
        for recording_id, rows in sorted(self.files_of.items()):
            recording = self.recordings[recording_id]

            if recording.playthrough_origin == "owner":
                continue

            folder_id = next((found for found in map(self._run_folder, rows) if found is not None), None)
            suggested[recording_id] = None

            if folder_id is None or recording.game_id is None:
                continue

            playthrough = playthroughs.get(folder_id)

            if playthrough is None:
                playthrough = Playthrough(
                    game_id=recording.game_id,
                    title=run_names[folder_id],
                    origin="suggested",
                    folder_entry_id=folder_id,
                )
                self.db.add(playthrough)
                self.db.flush()
                playthroughs[folder_id] = playthrough
            elif playthrough.origin == "suggested" and playthrough.game_id != recording.game_id:
                folder_game = verdicts[folder_id].game_id

                if folder_game == recording.game_id and (playthrough.id, playthrough.game_id) not in held:
                    self.result.followed_folder.setdefault(playthrough.id, playthrough.game_id)
                    playthrough.game_id = recording.game_id

            suggested[recording_id] = playthrough

        for recording_id, playthrough in suggested.items():
            recording = self.recordings[recording_id]
            fits = (
                playthrough is not None
                and playthrough.removed_at is None
                and playthrough.game_id == recording.game_id
            )
            wanted = playthrough.id if playthrough is not None and fits else None

            if recording.playthrough_id != wanted:
                if recording.playthrough_id is not None and recording.playthrough_origin == "suggested":
                    self.result.left_suggestions[recording_id] = recording.playthrough_id

                recording.playthrough_id = wanted
                recording.playthrough_origin = None if wanted is None else "suggested"

        self._suggest_companions(playthroughs)

    def _run_folder(self, row: FileRow) -> UUID | None:
        """The nearest folder above the file that looks like a run, below the folder with the title."""
        folders = row.folders
        path = _parent(row.path)

        for depth in range(len(folders) - 1, 0, -1):
            if is_run_name(folders[depth]):
                return self.directory_ids.get((row.source_id, path))

            path = _parent(path)

        return None

    def _suggest_companions(self, playthroughs: dict[UUID | None, Playthrough]) -> None:
        linked = {
            (entry_id, playthrough_id)
            for entry_id, playthrough_id in self.db.execute(
                select(CompanionLink.entry_id, CompanionLink.playthrough_id).where(
                    CompanionLink.playthrough_id.is_not(None)
                )
            )
        }

        for row in self.files:
            if row.media_kind == "video":
                continue

            playthrough = playthroughs.get(self._run_folder(row))

            if playthrough is None or playthrough.removed_at is not None:
                continue

            if (row.id, playthrough.id) in linked:
                continue

            reason = f"It is in the same folder as the recordings of “{playthrough.title}”."
            self.db.add(
                CompanionLink(
                    entry_id=row.id,
                    playthrough_id=playthrough.id,
                    origin="suggested",
                    state="suggested",
                    evidence={"reason": reason},
                )
            )

    def _save_dates(self) -> None:
        for recording_id, rows in self.files_of.items():
            recording = self.recordings[recording_id]
            contents = {row.content_id for row in rows}
            reading = read_dates(
                (row.stem for row in rows),
                (row.year for row in rows if row.year is not None),
                (time for content_id in contents for time in self._container_times(content_id)),
            )
            values: dict[str, Any] = {"date_evidence": reading.evidence()}

            if recording.recorded_origin != "owner":
                values |= {
                    "recorded_local": reading.value,
                    "recorded_precision": reading.precision,
                    "recorded_origin": reading.origin,
                }

            for name, value in values.items():
                if getattr(recording, name) != value:
                    setattr(recording, name, value)

    def _container_times(self, content_id: UUID | None) -> list[datetime]:
        _, tags = self.probes.get(content_id, (None, None)) if content_id else (None, None)
        text = _find_tag(tags, "creation_time")

        if text is None:
            return []

        try:
            return [datetime.fromisoformat(text).replace(tzinfo=None, microsecond=0)]
        except ValueError:
            return []


@lru_cache(maxsize=4096)
def _pattern_text(pattern: str) -> str:
    return pattern.casefold()


def matches_pattern(name: str, pattern: str) -> bool:
    """`*` and `?` as on a command line, over the whole name. Without them: the name contains it.

    Case never matters. Without wildcards, separators do not matter either.
    """
    if "*" in pattern or "?" in pattern:
        # fnmatchcase also reads [..] as a set of characters, which is common text in file names.
        literal = _pattern_text(pattern).replace("[", "[[]")
        return fnmatch.fnmatchcase(name.casefold(), literal)

    return name_key(pattern) in name_key(name)


def _candidate(game: Game | None, title: str, kind: ClueKind, reason: str) -> GameCandidate:
    return GameCandidate(
        game_id=None if game is None else str(game.id),
        title=title if game is None else game.title,
        kind=kind,
        reason=reason,
        confidence=CONFIDENCE[kind],
    )


def _copy_evidence(suggestion: CopySuggestion) -> Json:
    where = (
        "The second file is in a folder below the first"
        if suggestion.folder_relation == "version_folder"
        else "The second file is in a folder with copies"
    )
    length = "has the same length" if suggestion.relation == "same_timeline" else "is shorter"
    reason = f"{where}, has the same name apart from punctuation and leading zeros, and {length}."

    if suggestion.ambiguous:
        reason += " It fits more than one recording."

    return {
        "reason": reason,
        "folder_relation": suggestion.folder_relation,
        "difference_ms": suggestion.difference_ms,
        "ambiguous": suggestion.ambiguous,
    }


def _evidence(
    state: RecordingState,
    reason: str,
    *,
    candidates: list[GameCandidate] | None = None,
    options: list[GameOption] | None = None,
) -> RecordingEvidence:
    return RecordingEvidence(state=state, reason=reason, candidates=candidates or [], options=options or [])


def _pair(suggestion: CopySuggestion) -> frozenset[UUID]:
    return frozenset({suggestion.original, suggestion.copy})


def _is_decided_otherwise(existing: CopyCandidate | None, suggestion: CopySuggestion) -> bool:
    return existing is not None and existing.state != "suggested" and existing.relation != suggestion.relation


def _votes_of_version(votes: list[Vote]) -> list[Vote]:
    """The files of one content are the same video, so one direct correction speaks for all of them."""
    direct = [
        vote
        for vote in votes
        if vote.verdict.rule is not None and vote.verdict.rule.scope in ("entry", "recording")
    ]

    if direct:
        return [max(direct, key=lambda vote: _rule_age(vote.verdict))]

    return [vote for vote in votes if vote.verdict.sure]


def _newest(*rules: GameRule | None) -> GameRule | None:
    return max(
        (rule for rule in rules if rule is not None),
        key=lambda rule: (rule.created_at, rule.id),
        default=None,
    )


def _rule_age(verdict: Verdict) -> tuple[datetime, UUID]:
    assert verdict.rule is not None

    return verdict.rule.created_at, verdict.rule.id


def _vote_strength(vote: Vote) -> tuple[float, str]:
    return vote.verdict.confidence or 0, vote.path


def _is_saved(existing: GameAssignment, values: dict[str, Any]) -> bool:
    # The column is a 4-byte float.
    confidence = None if existing.confidence is None else round(existing.confidence, 4)

    return confidence == values["confidence"] and all(
        getattr(existing, name) == value
        for name, value in values.items()
        if name not in ("entry_id", "confidence")
    )


def _parent(path: str) -> str:
    return path.rpartition("/")[0]


def _find_tag(tags: Any, name: str) -> str | None:
    """FFprobe has tags on the container and on each stream; the probe may nest them."""
    if not isinstance(tags, dict):
        return None

    value = tags.get(name)

    if isinstance(value, str):
        return value

    return next((found for nested in tags.values() if (found := _find_tag(nested, name))), None)
