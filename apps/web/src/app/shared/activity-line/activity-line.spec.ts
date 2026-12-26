import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { ActivityLine } from './activity-line';
import { historyLine } from './activity-line.testing';

describe('ActivityLine', () => {
  const NAME = 'A$$ap Rocky with a very long made up name 200102031425.mkv';

  async function shown(link: { commands: string[]; queryParams: {} } | null) {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });

    const fixture = TestBed.createComponent(ActivityLine);

    fixture.componentRef.setInput(
      'line',
      historyLine({ title: `Hid ${NAME}`, context: { file: { id: 'f1', name: NAME } } }),
    );
    fixture.componentRef.setInput('link', link);
    await fixture.whenStable();

    return fixture.nativeElement as HTMLElement;
  }

  it('shows the whole name where nothing opens the line', async () => {
    const element = await shown(null);

    expect(element.textContent).toContain(NAME);
  });

  it('shortens the name of a line that opens, and keeps its signs as they are', async () => {
    const link = (
      await shown({ commands: ['/', 'activity', 'line-1'], queryParams: {} })
    ).querySelector('a')!;

    expect(link.textContent).toContain('A$$ap');
    expect(link.textContent).toContain('…');
    expect(link.getAttribute('aria-label')).toBe(`Hid ${NAME}`);
  });
});
