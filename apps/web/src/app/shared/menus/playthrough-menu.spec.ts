import { PlaythroughMenuFacts, playthroughMenu } from './playthrough-menu';

const run: PlaythroughMenuFacts = {
  next: null,
  hasNote: false,
  hasOthers: true,
  suggested: false,
};

const labels = (facts: Partial<PlaythroughMenuFacts>, onOrganise = false) =>
  playthroughMenu({ ...run, ...facts }, { unreachable: false, onOrganise }).map((item) =>
    item === 'divider' ? item : item.label,
  );

describe('playthroughMenu', () => {
  it('lists the entries of rule 50', () => {
    expect(labels({})).toEqual([
      'Rename…',
      'Add a note…',
      'Join with another playthrough…',
      'Open in organise',
      'Copy link',
      'History',
      'divider',
      'Ungroup',
    ]);
  });

  it('follows the note, the other playthroughs, a suggestion and Organise', () => {
    expect(labels({ hasNote: true })).toContain('Change the note…');
    expect(labels({ hasOthers: false })).not.toContain('Join with another playthrough…');
    expect(labels({ suggested: true }).at(-1)).toBe('Don’t group');
    expect(labels({}, true)).not.toContain('Add a note…');
  });
});
