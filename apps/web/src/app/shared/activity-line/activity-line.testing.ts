/** A line of history in the shape of the API, for tests. */

import type { components } from '../../core/api/generated/schema';

export function historyLine(
  changed: Partial<components['schemas']['ActivityListItem']> = {},
): components['schemas']['ActivityListItem'] {
  return {
    id: 'line-1',
    occurred_at: '2026-12-23T09:00:00Z',
    actor_type: 'owner',
    actor_label: null,
    action: 'bookmarks.added',
    target_type: 'bookmark',
    target_id: null,
    target_label: null,
    outcome: 'succeeded',
    summary: 'Added a bookmark',
    title: 'Added a bookmark in Session 10.mp4',
    detail: 'Terraria.',
    history_title: 'Added a bookmark',
    kind: 'bookmarks-notes',
    marks: [],
    context: null,
    changes: null,
    source: 'web',
    correlation_id: null,
    parent_event_id: null,
    corrects_event_id: null,
    ai: null,
    device_label: null,
    reference: null,
    answers_event_id: null,
    answered_by: null,
    undone_by: null,
    can_undo: false,
    found: null,
    part_count: 0,
    has_failed_parts: false,
    corrected_by_ids: [],
    recordings_not_back: null,
    matching_parts: [],
    ...changed,
  };
}
