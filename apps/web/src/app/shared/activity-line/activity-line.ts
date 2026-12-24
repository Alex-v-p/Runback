/**
 * One line of history, for Activity and for the history of one thing: who, when, the sentence of
 * the server, its second line and its label. Buttons go in `[actions]`, what opens under the line
 * in `[below]`.
 */

import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, input, linkedSignal } from '@angular/core';
import { RouterLink } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { formatClock } from '../../core/format/dates';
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
  access: 'lock',
};

@Component({
  selector: 'app-activity-line',
  imports: [Icon, NgTemplateOutlet, RouterLink],
  template: `
    <ng-template #whoSign>
      @if (byOwner()) {
        <svg:circle cx="12" cy="8" r="3.5" />
        <svg:path d="M5 20a7 6 0 0 1 14 0" />
      } @else {
        <svg:path fill="currentColor" d="M11 6 3 12l8 6ZM21 6l-8 6 8 6Z" />
      }
    </ng-template>

    @if (look() === 'activity') {
      <time class="hidden w-12 shrink-0 text-control text-muted wide:block" [attr.datetime]="at()">
        {{ clock() }}
      </time>

      <span class="hidden w-24 shrink-0 items-center gap-2 text-control wide:flex">
        <svg
          class="shrink-0 text-muted"
          width="16"
          height="16"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <ng-container [ngTemplateOutlet]="whoSign" />
        </svg>

        {{ who() }}
      </span>

      <span
        class="flex aspect-video w-24 shrink-0 items-center justify-center overflow-hidden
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

    <div class="flex min-w-0 flex-1 basis-40 flex-col items-start gap-0.5">
      @if (link(); as link) {
        <!-- Its area is the whole line; the other controls of the line lie above it. -->
        <a
          class="max-w-full text-body font-semibold text-text no-underline wrap-anywhere
            after:absolute after:inset-0"
          data-roving
          [routerLink]="link.commands"
          [queryParams]="link.queryParams"
        >
          @for (piece of titlePieces(); track $index) {
            <span [class.text-accent]="piece.found">{{ piece.text }}</span>
          }
        </a>
      } @else {
        <span class="max-w-full text-body font-semibold wrap-anywhere">{{ title() }}</span>
      }

      @if (secondPieces().length > 0) {
        <p class="max-w-full text-control font-normal text-muted wrap-anywhere">
          @for (piece of secondPieces(); track $index) {
            <span [class.text-accent]="piece.found">{{ piece.text }}</span>
          }
        </p>
      }

      <p
        class="flex items-center gap-1.5 text-small text-muted"
        [class.wide:hidden]="look() === 'activity'"
      >
        <svg
          class="shrink-0 "
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          stroke-width="1.8"
          stroke-linecap="round"
          stroke-linejoin="round"
          aria-hidden="true"
        >
          <ng-container [ngTemplateOutlet]="whoSign" />
        </svg>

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
      <div class="hidden w-40 shrink-0 wide:block">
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
  host: { class: 'relative flex flex-wrap items-start gap-x-4 gap-y-2 py-2' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityLine {
  readonly line = input.required<ActivityLineData>();

  readonly look = input<ActivityLineLook>('activity');

  /** Where a press on the line leads; without it the line isn't a link. */
  readonly link = input<Address | null>(null);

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

  protected readonly byOwner = computed(() => this.line().actor_type === 'owner');

  protected readonly kindIcon = computed(() => {
    const { kind } = this.line();

    return kind ? KIND_ICONS[kind] : 'info';
  });

  protected readonly title = computed(() =>
    this.look() === 'history' ? this.line().history_title : this.line().title,
  );

  protected readonly titlePieces = computed(() => highlight(this.title(), this.words()));

  // With search words the server says where they stand, when the two lines don't show them.
  protected readonly secondPieces = computed(() => {
    const second = this.line().found ?? this.line().detail;

    return second ? highlight(second, this.words()) : [];
  });

  protected readonly label = computed(() => resultLabel(this.line(), this.now()));

  protected readonly labelClasses = computed(() => {
    const tone = this.label()?.tone ?? 'muted';

    // A muted label has no ground, so it needs no room beside its words.
    return `${TONE_TEXT[tone]} ${TONE_GROUND[tone]} ${TONE_GROUND[tone] ? 'px-2' : ''}`;
  });
}
