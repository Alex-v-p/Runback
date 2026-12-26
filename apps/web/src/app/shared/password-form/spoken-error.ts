import { Signal, linkedSignal } from '@angular/core';

/**
 * What a screen reader is told of a field's error: said when it appears or becomes another one, not
 * at every key while only its number changes.
 */
export function spokenError(error: Signal<string>): Signal<string> {
  const withoutNumber = (text: string) => text.replace(/\d+/g, '');

  return linkedSignal<string, string>({
    source: error,
    computation: (text, previous) => {
      const said = previous?.value ?? '';

      return said && withoutNumber(said) === withoutNumber(text) ? said : text;
    },
  });
}
