/** The question before a yes. It saves nothing: the caller sends the answer with its yes. */

import { Injectable } from '@angular/core';

import { SharedDialog } from '../layers/shared-dialog';

/** Nothing is chosen beforehand; a null answer means the pair stays a question. */
export interface WhichStaysRequest {
  question: 'playthrough' | 'game';
  choices: { id: string; title: string }[];
  button: 'Same recording' | 'One session';
}

export interface WhichStaysResult {
  id: string;
}

@Injectable({ providedIn: 'root' })
export class WhichStays extends SharedDialog<WhichStaysRequest, WhichStaysResult> {
  // Slice CP fills this: () => import('./which-stays-dialog').then((file) => file.WhichStaysDialog)
  protected override readonly load = null;
}
