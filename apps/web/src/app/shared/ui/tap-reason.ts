import { InjectionToken } from '@angular/core';

/** Says why a greyed button can't be used, after a tap or Enter (rule 170). */
export const SAY_REASON = new InjectionToken<(reason: string) => void>('SAY_REASON', {
  factory: () => () => undefined,
});
