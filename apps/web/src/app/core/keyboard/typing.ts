const TEXTLESS_INPUTS: ReadonlySet<string> = new Set(['button', 'checkbox', 'radio', 'submit']);

/** Whether a key press belongs to a field, so no shortcut may take it. */
export function isTyping(target: EventTarget | null): boolean {
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) {
    return true;
  }

  if (target instanceof HTMLInputElement) {
    return !TEXTLESS_INPUTS.has(target.type);
  }

  return target instanceof HTMLElement && target.isContentEditable === true;
}

/** A dialog or menu takes the keys for itself. */
export function hasOpenLayer(document: Document): boolean {
  return document.querySelector('dialog[open], [role="menu"]') !== null;
}
