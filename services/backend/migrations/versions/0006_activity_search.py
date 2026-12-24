"""Finding history entries without reading all of them.

The words to search are kept with each event as a column that the database works out itself, so history is not
changed: its rows only get something that follows from them.

Revision ID: 0006_activity_search
Revises: 0005_watching_and_previews
"""

import sqlalchemy as sa
from alembic import op

revision = "0006_activity_search"
down_revision = "0005_watching_and_previews"
branch_labels = None
depends_on = None

FOLD = """
CREATE OR REPLACE FUNCTION public.activity_fold(value text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT btrim(regexp_replace(
        lower(public.unaccent('public.unaccent'::regdictionary, normalize(value, NFC))),
        '[^[:alnum:]]+', ' ', 'g'
    ))
$$
"""

PATTERN = """
CREATE OR REPLACE FUNCTION public.activity_pattern(word text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE
        WHEN folded = '' THEN NULL
        WHEN length(folded) < 3 THEN '% ' || folded || '%'
        ELSE '%' || folded || '%'
    END
    FROM public.activity_fold(word) AS folded
$$
"""

SEARCH_TEXT = """
CREATE OR REPLACE FUNCTION public.activity_search_text(
    summary text, target_label text, device_label text, changes jsonb, context jsonb, facts jsonb
) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT ' ' || public.activity_fold(concat_ws(
        ' ',
        summary,
        target_label,
        device_label,
        (
            SELECT string_agg(side.value #>> '{}', ' ')
            FROM jsonb_path_query(changes, '$.keyvalue()') AS field(value)
            CROSS JOIN LATERAL (VALUES
                (field.value #> '{value,before}'), (field.value #> '{value,after}')
            ) AS side(value)
            WHERE substring(field.value ->> 'key' FROM '[^.]+$')
                    IN ('title', 'note', 'body', 'name', 'display_name')
                AND jsonb_typeof(side.value) = 'string'
        ),
        (
            SELECT string_agg(found.value #>> '{}', ' ')
            FROM jsonb_path_query(
                context,
                '$.keyvalue() ? (@.key == "file" || @.key == "recording" || @.key == "game"
                    || @.key == "playthrough" || @.key == "folder" || @.key == "year" || @.key == "source"
                    || @.key == "earlier_games").value.name'
            ) AS found(value)
        ),
        (
            SELECT string_agg(found.value #>> '{}', ' ')
            FROM jsonb_path_query(
                facts,
                '$.keyvalue() ? (@.key == "original" || @.key == "copy" || @.key == "linked_to"
                    || @.key == "refused_game" || @.key == "earlier_games" || @.key == "files"
                    || @.key == "signed_out" || @.key == "years").value.name'
            ) AS found(value)
        ),
        (
            SELECT string_agg(found.value #>> '{}', ' ')
            FROM jsonb_path_query(facts, '$.names.*') AS found(value)
        ),
        facts ->> 'alias'
    ))
$$
"""

REFERENCE = """
CREATE OR REPLACE FUNCTION public.activity_reference(correlation_id uuid) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT right(replace(correlation_id::text, '-', ''), 8)
$$
"""

FUNCTIONS = (FOLD, PATTERN, SEARCH_TEXT, REFERENCE)


def upgrade() -> None:
    for function in FUNCTIONS:
        op.execute(function)

    op.add_column(
        "activity_event",
        sa.Column(
            "search_text",
            sa.Text(),
            sa.Computed(
                "activity_search_text(summary, target_label, device_label, changes, context, facts)",
                persisted=True,
            ),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_activity_event_search",
        "activity_event",
        ["search_text"],
        postgresql_using="gin",
        postgresql_ops={"search_text": "gin_trgm_ops"},
    )
    op.create_index("ix_activity_event_changes", "activity_event", ["changes"], postgresql_using="gin")
    op.create_index(
        "ix_activity_event_facts",
        "activity_event",
        ["facts"],
        postgresql_using="gin",
        postgresql_ops={"facts": "jsonb_path_ops"},
    )
    op.create_index(
        "ix_activity_event_names", "activity_event", [sa.text("(facts -> 'names')")], postgresql_using="gin"
    )
    op.create_index(
        "ix_activity_event_marks",
        "activity_event",
        ["marks"],
        postgresql_using="gin",
        postgresql_ops={"marks": "jsonb_path_ops"},
    )
    op.create_index(
        "ix_activity_event_action",
        "activity_event",
        ["action", "occurred_at"],
        postgresql_ops={"action": "text_pattern_ops"},
    )
    op.create_index("ix_activity_event_outcome", "activity_event", ["outcome", "occurred_at"])
    op.create_index("ix_activity_event_actor", "activity_event", ["actor_type", "occurred_at"])
    op.create_index(
        "ix_activity_event_recording", "activity_event", [sa.text("(context #>> '{recording,id}')")]
    )
    op.create_index(
        "ix_activity_event_reference", "activity_event", [sa.text("activity_reference(correlation_id)")]
    )
    op.create_index(
        "ix_activity_event_tasks",
        "activity_event",
        ["occurred_at", "id"],
        postgresql_where=sa.text("parent_event_id IS NULL"),
    )
    # The indexes on expressions have no numbers yet, and without them a filter can read everything.
    op.execute("ANALYZE activity_event")


def downgrade() -> None:
    for name in (
        "tasks",
        "reference",
        "recording",
        "actor",
        "outcome",
        "action",
        "marks",
        "names",
        "facts",
        "changes",
        "search",
    ):
        op.drop_index(f"ix_activity_event_{name}", table_name="activity_event")

    op.drop_column("activity_event", "search_text")

    for function in (
        "activity_reference(uuid)",
        "activity_search_text(text, text, text, jsonb, jsonb, jsonb)",
        "activity_pattern(text)",
        "activity_fold(text)",
    ):
        op.execute(f"DROP FUNCTION {function}")
