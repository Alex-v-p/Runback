import { Source, sourcesSummary } from './sources-summary';
import { timeZoneWords } from './time-zone';

type Dataset = Source['datasets'][number];

function year(number: number, extra: Partial<Dataset> = {}): Dataset {
  return {
    year: number,
    health: 'healthy',
    question: null,
    last_scan: null,
    ...extra,
  } as Dataset;
}

function source(name: string, extra: Partial<Source> = {}): Source {
  return {
    display_name: name,
    health: 'healthy',
    datasets: [year(2024), year(2025)],
    scan: null,
    last_complete_scan_at: '2026-12-22T10:00:00Z',
    ...extra,
  } as Source;
}

describe('sourcesSummary', () => {
  it('counts sources and years when all is fine', () => {
    const sources = [source('Recordings'), source('Archive')];

    expect(sourcesSummary(sources, false)?.text).toBe('2 sources, 4 years, up to date');
    expect(sourcesSummary(sources, true)?.text).toBe('2 sources, 4 years, made-up recordings');
    expect(sourcesSummary([source('Archive', { datasets: [] })], false)?.text).toBe(
      '1 source, up to date',
    );
  });

  it('puts a problem before a running check, and counts a whole source as one folder', () => {
    const away = source('Recordings', { health: 'offline' });
    const checking = source('Archive', { scan: { state: 'running' } as Source['scan'] });

    expect(sourcesSummary([away, checking], false)?.text).toBe('Recordings can’t be reached');

    const denied = source('Archive', { datasets: [year(2021, { health: 'denied' })] });

    expect(sourcesSummary([away, denied], false)?.text).toBe('2 folders need a look');
  });

  it('never says up to date before a complete check', () => {
    const waiting = source('Recordings', { scan: { state: 'queued' } as Source['scan'] });
    const never = source('Recordings', { last_complete_scan_at: null });

    expect(sourcesSummary([waiting], false)?.text).toBe('Still checking');
    expect(sourcesSummary([never], false)?.text).toBe('Check not finished');
    expect(sourcesSummary([], false)?.text).toBe('No sources yet');
  });

  it('says what is wrong before the library is known, and only that', () => {
    const away = source('Recordings', { health: 'offline' });

    expect(sourcesSummary([away], null)).toMatchObject({ sign: 'alert' });
    expect(sourcesSummary([source('Recordings')], null)).toBeNull();
    expect(
      sourcesSummary(
        [source('Recordings', { scan: { state: 'paused' } as Source['scan'] })],
        false,
      ),
    ).toMatchObject({ text: 'Paused', sign: null });
  });

  it('names a time zone by its city', () => {
    expect(timeZoneWords('Europe/Brussels')).toBe('Brussels time');
    expect(timeZoneWords('America/New_York')).toBe('New York time');
    expect(timeZoneWords('UTC')).toBe('UTC');
  });
});
