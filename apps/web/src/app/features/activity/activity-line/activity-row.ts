/** One line of the list with what can be done with it: Undo…, its menu and its files. */

import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';

import { ActivityQuery, addresses } from '../../../core/addresses/addresses';
import type { components } from '../../../core/api/generated/schema';
import { formatClock } from '../../../core/format/dates';
import { formatCount } from '../../../core/format/numbers';
import { Clipboard } from '../../../core/messages/clipboard';
import { Messages } from '../../../core/messages/messages';
import { ServerStatus } from '../../../core/server/server-status';
import { ActivityLine } from '../../../shared/activity-line/activity-line';
import { dayHeading, resultLabel, whoWords } from '../../../shared/activity-line/activity-words';
import { ItemHistory } from '../../../shared/history-panel/history-panel';
import { MenuFor } from '../../../shared/layers/menu-for';
import type { MenuItem } from '../../../shared/layers/menus';
import { fileStillUrl } from '../../../shared/library/pictures';
import { CopyActions } from '../../../shared/menus/copy-actions';
import { greyed, menuOf } from '../../../shared/menus/menu-parts';
import { Button } from '../../../shared/ui/button';
import { Icon } from '../../../shared/ui/icon';
import { FROM_THE_LIST } from '../activity-page/activity-query';
import { ENTRY_PANEL_IS_BUILT } from '../entry/entry-panel';
import { ActivityLineFiles, FIRST_FILES } from './line-files';
import { lineSubject, namedIn, pictureFileId } from './line-subject';

type ListItem = components['schemas']['ActivityListItem'];

function namesItsFile(line: ListItem): boolean {
  // "Added 3 bookmarks in Session 10.mp4" names the file, and is about the 3.
  if (line.action.startsWith('bookmarks.')) {
    return false;
  }

  return ['file', 'recording'].some((subject) => {
    const name = namedIn(line, subject)?.name;

    return !!name && line.title.includes(name);
  });
}

@Component({
  selector: 'app-activity-row',
  imports: [ActivityLine, ActivityLineFiles, Button, Icon, MenuFor, RouterLink],
  template: `
    <app-activity-line
      class="group px-0 wide:px-2 desktop:hover:bg-surface"
      #menu="appMenuFor"
      [appMenuFor]="entries()"
      [menuTitle]="line().title"
      (menuChosen)="choose($event)"
      [line]="line()"
      [link]="entryIsBuilt ? link() : null"
      [linkState]="fromTheList"
      [words]="words()"
      [now]="now()"
      [pictureSrc]="pictureSrc()"
    >
      @if (filesLabel(); as label) {
        <div below class="flex w-full flex-col items-start gap-2">
          <button
            type="button"
            class="relative z-10 inline-flex min-h-9 cursor-pointer items-center gap-1.5 border-0
              bg-transparent p-0 text-control font-semibold text-accent phone:min-h-11"
            [attr.aria-expanded]="open()"
            (click)="open.set(!open())"
          >
            <app-icon [name]="open() ? 'up' : 'down'" [size]="16" />

            {{ open() ? hideLabel() : label }}
          </button>

          @if (open()) {
            <app-activity-line-files [line]="line()" />

            @if (entryIsBuilt && count() > firstFiles) {
              <a
                class="relative z-10 inline-flex min-h-9 items-center text-control font-semibold
                  text-accent phone:min-h-11"
                [routerLink]="link().commands"
                [queryParams]="link().queryParams"
                [state]="fromTheList"
              >
                Show all {{ formatCount(count()) }} {{ unit() }}
              </a>
            }
          }
        </div>
      }

      <div actions class="flex items-center gap-2 phone:w-full phone:pl-28">
        @if (undoWords(); as words) {
          <button
            appButton
            type="button"
            size="small"
            class="relative z-10"
            [blocked]="undoReason()"
            (click)="openToUndo()"
          >
            <app-icon name="undo" [size]="16" />

            {{ words }}
          </button>
        }

        <!-- The three dots stand in the place of the arrow while the line is pointed at. -->
        <span class="relative inline-flex size-9 items-center justify-center phone:hidden">
          @if (entryIsBuilt) {
            <app-icon
              class="text-muted group-focus-within:invisible group-hover:invisible"
              name="right"
              [size]="16"
              data-arrow
            />
          }

          <button
            #dots
            type="button"
            class="absolute inset-0 z-10 inline-flex cursor-pointer items-center justify-center
              rounded-control border-0 bg-transparent text-text opacity-0
              group-focus-within:opacity-100 group-hover:opacity-100"
            aria-haspopup="menu"
            [attr.data-roving]="entryIsBuilt ? null : ''"
            [attr.aria-label]="'More for ' + line().title"
            (click)="menu.open(dots)"
          >
            <app-icon name="more" />
          </button>
        </span>
      </div>
    </app-activity-line>
  `,
  host: { class: 'block border-t border-line' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActivityRow {
  readonly line = input.required<ListItem>();

  /** The search and filters, which the address of the entry keeps. */
  readonly query = input<ActivityQuery>({});

  readonly words = input<readonly string[]>([]);

  readonly now = input.required<Date>();

  private readonly router = inject(Router);

  private readonly clipboard = inject(Clipboard);

  private readonly messages = inject(Messages);

  private readonly serverStatus = inject(ServerStatus);

  private readonly itemHistory = inject(ItemHistory);

  private readonly copyActions = inject(CopyActions);

  protected readonly entryIsBuilt = inject(ENTRY_PANEL_IS_BUILT);

  protected readonly firstFiles = FIRST_FILES;

  protected readonly fromTheList = FROM_THE_LIST;

  protected readonly formatCount = formatCount;

  /** Every line starts closed. */
  protected readonly open = signal(false);

  protected readonly link = computed(() => addresses.activityEntry(this.line().id, this.query()));

  private readonly subject = computed(() => lineSubject(this.line()));

  protected readonly pictureSrc = computed(() => {
    const fileId = pictureFileId(this.line());

    return fileId ? fileStillUrl(fileId) : '';
  });

  /** How many things the line is about. A check saves no part for a new file. */
  protected readonly count = computed(() => {
    const line = this.line();
    const added = line.action === 'scan.finished' ? Number(line.changes?.['added'] ?? 0) : 0;

    // The parts of a sign-in line are tries, not things to show.
    if (line.kind === 'access') {
      return 0;
    }

    // A line that names its one file is about that one, whatever else it saved with it.
    return namesItsFile(line) ? 1 : line.part_count + added;
  });

  // ASSUMPTION(parts): the parts of any other line are files; the server doesn't say what they are.
  // Those of saved changes and of answers in Check-up can be questions, so they are "changes".
  protected readonly unit = computed(() => {
    const { action } = this.line();

    if (action.startsWith('bookmarks.')) {
      return 'bookmarks';
    }
    const isChanges = action === 'playthroughs.organised' || action.startsWith('check_up.');

    return isChanges ? 'changes' : 'files';
  });

  protected readonly filesLabel = computed(() =>
    this.count() > 1 ? `Show the ${formatCount(this.count())} ${this.unit()}` : null,
  );

  protected readonly hideLabel = computed(() => `Hide the ${this.unit()}`);

  private readonly isUndo = computed(() => {
    const { action, title } = this.line();

    return action.endsWith('.undone') || title.startsWith('Undid “');
  });

  /** Only where the server says it can be undone now, and there is an entry that can do it. */
  protected readonly undoWords = computed(() => {
    if (!this.entryIsBuilt || !this.line().can_undo) {
      return null;
    }

    return this.isUndo() ? 'Put it back…' : 'Undo…';
  });

  protected readonly undoReason = computed(
    () => greyed({ id: 'undo', label: '' }, this.serverStatus.isAway()).reason ?? '',
  );

  protected readonly entries = computed<MenuItem[]>(() => {
    const line = this.line();
    const subject = this.subject();
    const undo = this.undoWords();
    const isUndone = !!line.undone_by && this.entryIsBuilt;
    const showsFiles = this.count() > 1 && this.entryIsBuilt;

    return menuOf([
      this.entryIsBuilt && { id: 'open', label: 'Open', key: 'Enter' },
      !!undo && greyed({ id: 'undo', label: undo, icon: 'undo' }, this.serverStatus.isAway()),
      isUndone && { id: 'undo', label: 'Undo…', icon: 'undo', reason: 'Already undone' },
      !!subject && { id: 'show', label: `Show ${subject.name}` },
      showsFiles && {
        id: 'open',
        label: `Show the ${formatCount(this.count())} ${this.unit()}`,
      },
      !!subject?.history &&
        this.itemHistory.isBuilt && {
          id: 'history',
          label: `History of ${subject.name}`,
          icon: 'history',
        },
      this.entryIsBuilt && { id: 'link', label: 'Copy link', icon: 'link' },
      { id: 'details', label: 'Copy details', icon: 'copy' },
    ]);
  });

  protected choose(id: string): void {
    const subject = this.subject();

    switch (id) {
      case 'open':
        void this.go(this.link());
        break;
      case 'undo':
        this.openToUndo();
        break;
      case 'show':
        if (subject) {
          void this.go(subject.address);
        }
        break;
      case 'history':
        if (subject?.history) {
          this.itemHistory.open(subject.history);
        }
        break;
      case 'link':
        void this.copyActions.link(addresses.activityEntry(this.line().id));
        break;
      case 'details':
        void this.copyDetails();
        break;
    }
  }

  /** Nothing is undone from the list: the entry opens with the focus on its button. */
  protected openToUndo(): void {
    void this.go(this.link(), { toUndo: true });
  }

  private go(
    { commands, queryParams }: { commands: string[]; queryParams: Record<string, string> },
    state?: Record<string, unknown>,
  ): Promise<boolean> {
    return this.router.navigate(commands, {
      queryParams,
      state: { ...FROM_THE_LIST, ...state },
    });
  }

  private async copyDetails(): Promise<void> {
    const line = this.line();
    const now = this.now();
    // A line that worked has no label, and neither has a question that was answered.
    const worked = line.outcome === 'succeeded' || line.outcome === 'pending';
    const text = [
      line.title,
      line.detail,
      `${whoWords(line.actor_type)}, ${dayHeading(line.occurred_at, now)} at ${formatClock(line.occurred_at)}`,
      resultLabel(line, now)?.words ?? (worked ? 'Done' : null),
      line.reference ? `Reference ${line.reference}` : null,
    ];

    if (await this.clipboard.copy(text.filter(Boolean).join('\n'), 'details')) {
      this.messages.worked('Details copied');
    }
  }
}
