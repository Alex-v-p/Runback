import { InjectionToken } from '@angular/core';

/** Says why a greyed button can't be used, after a tap on the phone (rule 170). */
export const SAY_REASON = new InjectionToken<(reason: string) => void>('SAY_REASON', {
  factory: () => () => undefined,
});
