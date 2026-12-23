import { stateActions } from './buttons';
import { fileStates } from './from-api';
import { downloadBlockedReason, openOriginalBlockedReason, playBlockedReason } from './reasons';
import { SourceFacts, sourceLine } from './source-line';
import { YEAR_STATE_ORDER, inOrder } from './states';

describe('states that apply together', () => {
  it('puts the label of the file first and keeps the others for Details', () => {
    const states = fileStates({ availability: 'offline', contentState: 'partial', hidden: true });

    expect(states).toEqual(['cantBeReached', 'damagedEnding', 'hidden']);
  });

  it('follows the order of rule 24 for a year', () => {
    const states = inOrder(['notCheckedYet', 'cantBeReached', 'stillChecking'], YEAR_STATE_ORDER);

    expect(states[0]).toBe('stillChecking');
  });

  it('gives a picture that is too large no label', () => {
    expect(fileStates({ contentState: 'unparsed', mediaKind: 'image' })).toEqual([]);
    expect(fileStates({ contentState: 'unparsed', mediaKind: 'pdf' })).toEqual(['couldntBeRead']);
  });
});

describe('buttons of a state', () => {
  it('offers Try again, Check again or nothing for a file that could not be read', () => {
    expect(stateActions('couldntBeRead')).toEqual(['tryAgain']);
    expect(stateActions('couldntBeRead', { emptyFile: true })).toEqual(['checkAgain']);
    expect(stateActions('couldntBeRead', { tooLargePdf: true })).toEqual([]);
  });

  it('keeps only Try again where there is room for one', () => {
    expect(stateActions('cantBeReached')).toEqual(['whatToDo', 'tryAgain']);
    expect(stateActions('cantBeReached', { onlyOne: true })).toEqual(['tryAgain']);
  });
});

describe('greyed reasons', () => {
  it('keeps playing but not downloading while Runback can’t be reached', () => {
    const context = { runbackUnreachable: true };

    expect(playBlockedReason([], context)).toBeNull();
    expect(downloadBlockedReason([], context)).toBe('Runback can’t be reached');
  });

  it('works again when the same file can be read elsewhere', () => {
    expect(playBlockedReason(['cantBeReached'])).toBe('Can’t be reached now');
    expect(playBlockedReason(['cantBeReached'], { readableElsewhere: true })).toBeNull();
  });

  it('blocks only playing for a file that is not ready', () => {
    expect(playBlockedReason(['notReady'])).toBe('Not ready yet');
    expect(downloadBlockedReason(['notReady'])).toBeNull();
  });

  it('greys Open the original only after an interrupted reading', () => {
    const states = ['couldntBeRead'] as const;

    expect(openOriginalBlockedReason([...states])).toBeNull();
    expect(openOriginalBlockedReason([...states], { readInterrupted: true })).toBe(
      'Couldn’t be read this time',
    );
  });
});

describe('the line under a source', () => {
  const healthy: SourceFacts = {
    wholeProblem: null,
    folderProblems: [],
    checking: false,
    paused: false,
    checkNotFinished: false,
    years: [2026, 2024, 2025],
  };

  it('gives the years without a warning when nothing is wrong', () => {
    expect(sourceLine(healthy)).toMatchObject({ text: '2024 – 2026', needsWarning: false });
  });

  it('names one folder with a problem before a running check', () => {
    const line = sourceLine({
      ...healthy,
      checking: true,
      folderProblems: [{ name: '2021', problem: 'cantBeReached' }],
    });

    expect(line).toMatchObject({ text: '2021 can’t be reached', needsWarning: true });
  });

  it('shows a running check without a warning', () => {
    const line = sourceLine({ ...healthy, checking: true, checkNotFinished: true });

    expect(line).toMatchObject({ text: 'Still checking', needsWarning: false });
  });
});

describe('a file nobody checked', () => {
  it.each([
    'offline',
    'no_access',
    'denied',
    'excluded',
    'unreadable',
    'not_checked',
    'unknown',
    'growing',
    'missing',
    'changed',
  ] as const)('never looks fine: %s', (availability) => {
    const states = fileStates({ availability });

    expect(states).toHaveLength(1);
    expect(playBlockedReason(states)).not.toBeNull();
    // Rule 41: a file that couldn't be read can still be downloaded.
    expect(downloadBlockedReason(states) === null).toBe(availability === 'unreadable');
  });

  it('says so, also beside what was read of it before', () => {
    const states = fileStates({ availability: 'not_checked', contentState: 'partial' });

    expect(states).toEqual(['notCheckedYet', 'damagedEnding']);
    expect(playBlockedReason(states)).toBe('Not checked yet');
  });
});

describe('a file that changed or is gone', () => {
  it('works when it can be read elsewhere, also while its year waits', () => {
    const context = { yearToDecide: 2025 };

    expect(playBlockedReason(['noLongerInFolder'], context)).toBe('Can’t be reached now');
    expect(
      playBlockedReason(['noLongerInFolder'], { ...context, readableElsewhere: true }),
    ).toBeNull();
  });

  it('offers Check now only until the change was looked at', () => {
    expect(stateActions('fileChanged')).toEqual(['checkNow']);
    expect(stateActions('fileChanged', { changeLookedAt: true })).toEqual([]);
  });
});
