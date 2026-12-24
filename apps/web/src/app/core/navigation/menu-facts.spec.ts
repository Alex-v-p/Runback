import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { sourceLine } from '../availability/source-line';
import { MenuFacts, sourceFacts } from './menu-facts';

type Source = Parameters<typeof sourceFacts>[0];

function source(health: string, years: [number, string][], scan: string | null = null): Source {
  return {
    display_name: 'Recordings-Archive',
    health,
    scan: scan ? { state: scan } : null,
    datasets: years.map(([year, of]) => ({
      year,
      display_name: String(year),
      health: of,
      question: null,
      last_scan: null,
    })),
  } as unknown as Source;
}

describe('sourceFacts', () => {
  it.each([
    [source('offline', [[2021, 'offline']]), 'Can’t be reached'],
    [
      source('healthy', [
        [2020, 'healthy'],
        [2021, 'offline'],
      ]),
      '2021 can’t be reached',
    ],
    [source('healthy', [[2021, 'healthy']], 'running'), 'Still checking'],
    [source('healthy', [[2021, 'healthy']], 'queued'), '2021'],
    [
      source('healthy', [
        [2019, 'healthy'],
        [2023, 'healthy'],
      ]),
      '2019 – 2023',
    ],
  ])('gives the line under the source', (given, line) => {
    expect(sourceLine(sourceFacts(given)).text).toBe(line);
  });
});

describe('MenuFacts', () => {
  it('has no number to decide until it is known', () => {
    TestBed.configureTestingModule({
      providers: [provideHttpClient(), provideHttpClientTesting()],
    });

    const facts = TestBed.inject(MenuFacts);

    facts.start();
    expect(facts.toDecide()).toBeUndefined();

    TestBed.inject(HttpTestingController)
      .expectOne((request) => request.url === '/api/check-up')
      .flush({ counts: {} });

    expect(facts.toDecide()).toBe(0);
  });
});
