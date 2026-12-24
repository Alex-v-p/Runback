import { NgTemplateOutlet } from '@angular/common';
import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  computed,
  effect,
  inject,
  input,
  output,
  untracked,
  viewChild,
} from '@angular/core';
import { DOCUMENT } from '@angular/common';
import { NavigationStart, Router, RouterLink } from '@angular/router';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { filter } from 'rxjs';

import { addresses } from '../../core/addresses/addresses';
import { playBlockedReason } from '../../core/availability/reasons';
import { returnFocus } from '../../core/keyboard/focus';
import { hasOpenLayer, isTyping } from '../../core/keyboard/typing';
import { formatLength } from '../../core/format/durations';
import { formatFolderLine } from '../../core/format/names';
import { WindowSize } from '../../core/navigation/window-size';
import { Dialog } from '../layers/dialog';
import { MenuFor } from '../layers/menu-for';
import { Still } from '../library/still';
import { Button } from '../ui/button';
import { Icon } from '../ui/icon';
import { StateLabel } from '../ui/state-label';
import { SkimPictures } from './skim-pictures';
import { DetailsSubject, factsLine, gameLine, playLabel, recordedLine } from './subject';

/**
 * The one panel with the details of a recording or file: at the right over the page, which doesn't
 * move, and on the phone a sheet. It is on screen while it is in the template; `closed` asks the
 * page to take it off. The page changes `subject` when another item is asked for.
 */
@Component({
  selector: 'app-details-panel',
  imports: [
    Button,
    Dialog,
    Icon,
    MenuFor,
    NgTemplateOutlet,
    RouterLink,
    SkimPictures,
    StateLabel,
    Still,
  ],
  templateUrl: './details-panel.html',
  host: {
    class: 'contents',
    // On the document: the page beside the panel stays usable.
    '(document:keydown.escape)': 'onEscape($event)',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DetailsPanel {
  readonly subject = input.required<DetailsSubject>();

  /** An entry of the three dots. */
  readonly menuChosen = output<string>();

  readonly bookmarkAsked = output<void>();

  readonly closed = output<void>();

  private readonly document = inject(DOCUMENT);

  protected readonly phone = inject(WindowSize).phone;

  private readonly closeButton = viewChild<ElementRef<HTMLElement>>('closeButton');

  protected readonly facts = computed(() => factsLine(this.subject()));

  protected readonly label = computed(() => playLabel(this.subject()));

  protected readonly length = computed(() =>
    this.subject().kind === 'video' ? formatLength(this.subject().lengthMs ?? null) : '',
  );

  protected readonly game = computed(() => {
    const game = this.subject().game;

    return game ? gameLine(game) : null;
  });

  protected readonly recorded = computed(() => {
    const { recorded, recordedConfirmed } = this.subject();

    return recordedLine(recorded ?? null, recordedConfirmed);
  });

  protected readonly folderLine = computed(() => {
    const { source, path } = this.subject().folder;

    return formatFolderLine(source, path);
  });

  protected readonly blocked = computed(() =>
    this.subject().kind === 'video' ? (playBlockedReason(this.subject().states) ?? '') : '',
  );

  protected readonly page = computed(() => {
    const { id, kind, resumeAtMs } = this.subject();

    return kind === 'video'
      ? addresses.watch(id, { positionMs: resumeAtMs ?? undefined })
      : addresses.view(id);
  });

  constructor() {
    const opener = this.document.activeElement;

    // Leaving the page closes it; it isn't remembered.
    inject(Router)
      .events.pipe(
        filter((event) => event instanceof NavigationStart),
        takeUntilDestroyed(),
      )
      .subscribe(() => this.closed.emit());

    // On the phone the sheet moves the focus itself.
    effect(() => {
      const button = this.closeButton();

      untracked(() => button?.nativeElement.focus());
    });

    inject(DestroyRef).onDestroy(() => {
      if (!this.phone()) {
        queueMicrotask(() => returnFocus(opener, this.document));
      }
    });
  }

  protected onEscape(event: Event): void {
    // A menu, a dialog or a field takes its own Esc first.
    const taken = event.defaultPrevented || hasOpenLayer(this.document) || isTyping(event.target);

    if (!this.phone() && !taken) {
      event.preventDefault();
      this.closed.emit();
    }
  }
}
