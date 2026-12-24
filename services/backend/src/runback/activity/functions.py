"""The functions of the database that searching the history uses.

- `activity_fold`: text as it is compared, without capitals, accents and punctuation.
- `activity_search_text`: all words of one event. Only fields that hold words count: the summary, names of
  then, and texts before and after. Codes, ids and paths stay out, and what a saved search looks for is not in
  the history at all.
- `activity_pattern`: what a typed word looks for. The index holds pieces of three characters, so a shorter
  word has to be the start of one.
- `activity_reference`: the last 8 characters of the number, as they are on screen.

The column `activity_event.search_text` and two indexes are made with them. A change here needs a revision
that makes those again. The bodies name their schema, because PostgreSQL restores a backup
without a search path.
"""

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
