import { InjectionToken, Type } from '@angular/core';

/**
 * The dialog "Sign in again" (S-2). The frame shows it over the page when the sign-in has ended.
 * Empty until the sign-in screens provide it.
 */
export const SIGN_IN_AGAIN = new InjectionToken<Type<unknown> | null>('sign in again', {
  providedIn: 'root',
  factory: () => null,
});
