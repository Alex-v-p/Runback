import { DOCUMENT } from '@angular/common';
import { Injectable, inject } from '@angular/core';

/** Text that isn't saved yet, such as a note or a bookmark form. */
export interface Draft {
  /** The fields of the form by name. */
  fields: Record<string, string>;

  /** How "Sign out without saving?" names it, for example "Your note in Session 10.mp4". */
  subject: string;

  /**
   * When these very fields were first kept, which is when they were last typed in: keeping them
   * again doesn't start the 30 days anew.
   */
  typedAt: number;
}

const PREFIX = 'runback.draft.';

const KEPT_FOR_MS = 30 * 24 * 60 * 60 * 1000;

/** Never kept, whatever form asks: passwords and codes. */
const SECRET_FIELD = /password|code|token|secret/i;

/**
 * Unsaved text, kept on this device until it is saved and for 30 days at most (rule 189). A
 * sign-in that ends removes nothing; only signing out by hand does.
 */
@Injectable({ providedIn: 'root' })
export class Drafts {
  private readonly window = inject(DOCUMENT).defaultView;

  constructor() {
    this.list();
  }

  /** Returns false when the device can't keep it, for example when its storage is full. */
  keep(key: string, subject: string, fields: Record<string, string>): boolean {
    const harmless = Object.fromEntries(
      Object.entries(fields).filter(([name]) => !SECRET_FIELD.test(name)),
    );
    const kept = parse(this.window?.localStorage.getItem(PREFIX + key));
    const unchanged = kept !== null && sameFields(kept.fields, harmless);
    const draft: Draft = {
      fields: harmless,
      subject,
      typedAt: unchanged ? kept.typedAt : Date.now(),
    };

    try {
      this.window?.localStorage.setItem(PREFIX + key, JSON.stringify(draft));

      return true;
    } catch {
      return false;
    }
  }

  read(key: string): Draft | null {
    const draft = parse(this.window?.localStorage.getItem(PREFIX + key));

    if (draft === null || Date.now() - draft.typedAt > KEPT_FOR_MS) {
      this.remove(key);

      return null;
    }

    return draft;
  }

  /** After saving, or when the owner leaves it. */
  remove(key: string): void {
    this.window?.localStorage.removeItem(PREFIX + key);
  }

  /** Everything kept, from every tab, the one typed last first. Drops what is too old. */
  list(): Draft[] {
    return this.keys()
      .map((key) => this.read(key))
      .filter((draft): draft is Draft => draft !== null)
      .sort((first, second) => second.typedAt - first.typedAt);
  }

  /** Only after signing out by hand has worked. */
  removeAll(): void {
    this.keys().forEach((key) => this.remove(key));
  }

  private keys(): string[] {
    const storage = this.window?.localStorage;
    const names = Array.from({ length: storage?.length ?? 0 }, (_, index) => storage?.key(index));

    return names
      .filter((name): name is string => !!name?.startsWith(PREFIX))
      .map((name) => name.slice(PREFIX.length));
  }
}

function sameFields(first: Record<string, string>, second: Record<string, string>): boolean {
  const names = Object.keys(first);

  return (
    names.length === Object.keys(second).length &&
    names.every((name) => first[name] === second[name])
  );
}

function parse(text: string | null | undefined): Draft | null {
  try {
    const value = JSON.parse(text ?? 'null') as Partial<Draft> | null;

    return value?.fields && typeof value.typedAt === 'number' ? (value as Draft) : null;
  } catch {
    return null;
  }
}
