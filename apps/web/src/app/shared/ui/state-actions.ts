import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';

import {
  ButtonPlace,
  STATE_ACTION_LABELS,
  StateAction,
  TRYING_LABEL,
  stateActions,
} from '../../core/availability/buttons';
import type { StateKey } from '../../core/availability/states';
import { Button } from './button';

const TRYING_ACTIONS: ReadonlySet<StateAction> = new Set([
  'tryAgain',
  'tryNow',
  'checkNow',
  'checkAgain',
  'checkRest',
]);

/** These only open a page, so nothing stops them (S07). */
const OPENING_ACTIONS: ReadonlySet<StateAction> = new Set(['whatToDo', 'decideInSources']);

/** The buttons that go with a state (rule 28). A place that is away never greys Try again. */
@Component({
  selector: 'app-state-actions',
  imports: [Button],
  template: `
    @for (action of actions(); track action) {
      <button
        appButton
        type="button"
        size="small"
        [busy]="trying() && isTry(action) ? tryingLabel : ''"
        [blocked]="isOpening(action) ? '' : reason()"
        (click)="chosen.emit(action)"
      >
        {{ labels[action] }}
      </button>
    }
  `,
  host: { class: 'flex flex-wrap gap-2' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StateActions {
  readonly state = input.required<StateKey>();

  readonly place = input<ButtonPlace>({});

  /** While a try runs; the page ends it after at most 10 seconds. */
  readonly trying = input(false);

  /** For example "Runback can’t be reached". */
  readonly reason = input('', { alias: 'blocked' });

  readonly chosen = output<StateAction>();

  protected readonly actions = computed(() => stateActions(this.state(), this.place()));

  protected readonly labels = STATE_ACTION_LABELS;

  protected readonly tryingLabel = TRYING_LABEL;

  protected isOpening(action: StateAction): boolean {
    return OPENING_ACTIONS.has(action);
  }

  protected isTry(action: StateAction): boolean {
    return TRYING_ACTIONS.has(action);
  }
}
