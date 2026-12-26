import { Injectable, signal } from '@angular/core';

/** The lines of What went wrong. */
export interface Report {
  /** For example "Runback couldn’t save your bookmark in Session 10.mp4." */
  sentence: string;
  when: Date;
  reference: string | null;
}

/** What the dialog What went wrong shows; null while it is closed. */
@Injectable({ providedIn: 'root' })
export class ProblemReport {
  private readonly shown = signal<Report | null>(null);

  readonly report = this.shown.asReadonly();

  show(report: Report): void {
    this.shown.set(report);
  }

  close(): void {
    this.shown.set(null);
  }
}
