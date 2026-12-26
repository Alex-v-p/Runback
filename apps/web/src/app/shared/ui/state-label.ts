import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

import { STATES, StateKey, stateLabel } from '../../core/availability/states';
import { Icon } from './icon';
import { SIGN_ICONS, TONE_GROUND, TONE_TEXT } from './state-look';

/** `plain` in a line of text, `solid` on its own ground, `plate` on a picture. */
export type StateLabelLook = 'plain' | 'solid' | 'plate';

/** The one label of a state: always a sign with words, the same on every page. */
@Component({
  selector: 'app-state-label',
  imports: [Icon],
  template: `
    <app-icon [name]="icon()" [size]="15" />

    <span>{{ words() }}</span>
  `,
  host: { '[class]': 'classes()' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class StateLabel {
  readonly state = input.required<StateKey>();

  /** The age of the last check, the time of the next try or the name of the other source. */
  readonly detail = input<string>();

  readonly look = input<StateLabelLook>('plain');

  protected readonly icon = computed(() => SIGN_ICONS[STATES[this.state()].sign]);

  protected readonly words = computed(() => stateLabel(this.state(), this.detail()));

  protected readonly classes = computed(() => {
    const { tone } = STATES[this.state()];
    const base = 'inline-flex max-w-full items-start gap-1.5';

    switch (this.look()) {
      case 'plate':
        return `${base} rounded-tick bg-plate-label px-2 py-0.5 text-badge text-on-picture`;
      case 'solid':
        return `${base} rounded-tick px-2 py-0.5 text-small font-state ${TONE_TEXT[tone]} ${TONE_GROUND[tone]}`;
      case 'plain':
        return `${base} text-small font-state ${TONE_TEXT[tone]}`;
    }
  });
}
