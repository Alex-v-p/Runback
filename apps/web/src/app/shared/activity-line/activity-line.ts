/**
 * One line of history, for Activity and for the history of one thing: who, when, the sentence of
 * the server, its second line and its label. Buttons go in `[actions]`, what opens under the line
 * in `[below]`.
 */

import { ChangeDetectionStrategy, Component, computed, input, linkedSignal } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { formatClock } from '../../core/format/dates';
import { shortenName } from '../../core/format/names';
import { Logo } from '../../shell/logo';
import { Icon } from '../ui/icon';
import type { IconName } from '../ui/icon-paths';
import { TONE_GROUND, TONE_TEXT } from '../ui/state-look';
import { ActivityLineData, highlight, resultLabel, whoWords } from './activity-words';

/** `activity` has the picture and columns of its own when wide; `history` stands in a panel. */
export type ActivityLineLook = 'activity' | 'history';

const KIND_ICONS: Readonly<Record<NonNullable<ActivityLineData['kind']>, IconName>> = {
  games: 'games',
  playthroughs: 'layers',
  'dates-links': 'link',
  'bookmarks-notes': 'bookmark',
  searches: 'search',
  'new-files': 'file',
  'check-up': 'flag',
  'found-files': 'folder',
  hidden: 'eye-off',
  sources: 'folder',
  preparing: 'file',
  access: 'key',
};

// Longer names take a second line on the narrowest computer.
const NAME_AT_MOST = 44;

function shortenNamesIn(title: string, line: ActivityLineData): string {
  const context = line.context as Record<string, { name?: string } | undefined> | null;
  const names = [context?.['file']?.name, context?.['recording']?.name];

  return names.reduce<string>(
    // A function, so that "$$" in a name isn't read as a pattern.
    (text, name) => (name ? text.replace(name, () => shortenName(name, NAME_AT_MOST)) : text),
    title,
  );
}

@Component({
  selector: 'app-activity-line',
  imports: [Icon, Logo, RouterLink],
  template: `
    @if (look() === 'activity') {
      <time
        class="hidden h-13.5 w-12 shrink-0 items-center text-control text-muted wide:flex"
        [attr.datetime]="at()"
      >
        {{ clock() }}
      </time>

      <span
        class="hidden h-13.5 w-24 shrink-0 items-center gap-2 text-control wide:flex"
        [class.text-muted]="byRunback()"
      >
        @if (byRunback()) {
          <app-logo class="text-text" [size]="16" />
        } @else {
          <app-icon class="text-muted" [name]="whoSign()" [size]="16" />
        }

        {{ who() }}
      </span>

      <span
        class="flex aspect-video w-24 shrink-0 desktop:w-28 wide:w-24 items-center justify-center overflow-hidden
          rounded-control border border-line bg-surface text-muted"
        aria-hidden="true"
      >
        @if (picture()) {
          <img
            class="size-full object-cover"
            alt=""
            loading="lazy"
            [src]="picture()"
            (error)="pictureFailed.set(true)"
          />
        } @else {
          <app-icon [name]="kindIcon()" [size]="22" />
        }
      </span>
    }

    <div
      class="flex min-w-0 flex-1 basis-40 flex-col items-start gap-0.5"
      [class.wide:pt-1.5]="look() === 'activity'"
    >
      @if (link(); as link) {
        <!-- Its area is the whole line; the other controls of the line lie above it. -->
        <a
          class="max-w-full text-body font-semibold text-text no-underline wrap-anywhere
            after:absolute after:inset-0"
          data-roving
          [routerLink]="link.commands"
          [queryParams]="link.queryParams"
          [state]="linkState()"
          [attr.title]="shownTitle() === title() ? null : title()"
          [attr.aria-label]="shownTitle() === title() ? null : title()"
        >
          @for (piece of titlePieces(); track $index) {
            <span [class.text-accent]="piece.found">{{ piece.text }}</span>
          }
        </a>
      } @else {
        <span class="max-w-full text-body font-semibold wrap-anywhere">
          @for (piece of titlePieces(); track $index) {
            <span [class.text-accent]="piece.found">{{ piece.text }}</span>
          }
        </span>
      }

      @if (secondPieces().length > 0) {
        <p class="max-w-full text-control font-normal text-muted wrap-anywhere">
          @for (piece of secondPieces(); track $index) {
            <span [class.text-accent]="piece.found">{{ piece.text }}</span>
          }
        </p>
      }

      <p
        class="flex items-center text-small text-muted"
        [class.wide:hidden]="look() === 'activity'"
      >
        <app-icon class="mr-1.5" [name]="whoSign()" [size]="14" />

        <time [attr.datetime]="at()">{{ clock() }}</time>, {{ who() }}
      </p>

      @if (label(); as label) {
        <span
          class="inline-flex items-center gap-1.5 rounded-tick py-0.5 text-small font-state"
          [class]="labelClasses()"
          [class.wide:hidden]="look() === 'activity'"
        >
          <app-icon [name]="label.icon" [size]="15" />

          {{ label.words }}
        </span>
      }

      <ng-content select="[below]" />
    </div>

    @if (look() === 'activity') {
      <div class="hidden h-13.5 w-40 shrink-0 items-center wide:flex">
        @if (label(); as label) {
          <span
            class="inline-flex items-center gap-1.5 rounded-tick py-0.5 text-small font-state"
            [class]="labelClasses()"
          >
            <app-icon [name]="label.icon" [size]="15" />

            {{ label.words }}
          </span>
        }
      </div>
    }

    <ng-content select="[actions]" />
  `,
  host: { class: 'relative flex flex-wrap items-start gap-x-4 gap-y-2 py-2.5' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityLine {
  readonly line = input.required<ActivityLineData>();

  readonly look = input<ActivityLineLook>('activity');

  /** Where a press on the line leads; without it the line isn't a link. */
  readonly link = input<Address | null>(null);

  /** Goes with a press on the line, and stays with the entry in the history. */
  readonly linkState = input<Record<string, unknown>>();

  /** The searched words, shown in blue. */
  readonly words = input<readonly string[]>([]);

  /** The address of the small picture of its file; empty shows the sign of its kind. */
  readonly pictureSrc = input('');

  /** For "Undone at …", which names the day when it isn't today. */
  readonly now = input(new Date());

  protected readonly pictureFailed = linkedSignal({
    source: this.pictureSrc,
    computation: () => false,
  });

  protected readonly picture = computed(() => (this.pictureFailed() ? '' : this.pictureSrc()));

  protected readonly at = computed(() => this.line().occurred_at);

  protected readonly clock = computed(() => formatClock(this.at()));

  protected readonly who = computed(() => whoWords(this.line().actor_type));

  protected readonly whoSign = computed<IconName>(() =>
    this.line().actor_type === 'owner' ? 'person' : 'runback',
  );

  protected readonly byRunback = computed(() => this.line().actor_type === 'app');

  protected readonly kindIcon = computed(() => {
    const { kind, action, outcome } = this.line();

    // A check that ran to its end is a report, not a folder (Y14).
    if (action === 'scan.finished' && outcome === 'succeeded') {
      return 'file';
    }

    return kind ? KIND_ICONS[kind] : 'info';
  });

  protected readonly title = computed(() =>
    this.look() === 'history' ? this.line().history_title : this.line().title,
  );

  /**
   * With the middle of a long file name as "…" (Y10). Only on a line that opens its entry, where a
   * key or a finger reaches the whole name; and never while words are searched for.
   */
  protected readonly shownTitle = computed(() => {
    const mayShorten = this.link() !== null && this.words().length === 0;

    return mayShorten ? shortenNamesIn(this.title(), this.line()) : this.title();
  });

  protected readonly titlePieces = computed(() => highlight(this.shownTitle(), this.words()));

  // With search words the server says where they stand, when the two lines don't show them.
  protected readonly secondPieces = computed(() => {
    const second = this.line().found ?? this.line().detail;

    return second ? highlight(second, this.words()) : [];
  });

  protected readonly label = computed(() => resultLabel(this.line(), this.now()));

  protected readonly labelClasses = computed(() => {
    const { tone = 'muted', dashed = false } = this.label() ?? {};

    // A dashed label has an edge and no ground. A muted one has neither, so no room beside it.
    if (dashed) {
      return `${TONE_TEXT[tone]} border border-dashed border-current px-2`;
    }

    return `${TONE_TEXT[tone]} ${TONE_GROUND[tone]} ${TONE_GROUND[tone] ? 'px-2' : ''}`;
  });
}
