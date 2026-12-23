import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  OnInit,
  booleanAttribute,
  computed,
  inject,
  input,
} from '@angular/core';

import { PageHead } from '../../core/navigation/page-head';
import { WayBack } from '../../core/navigation/way-back';
import { WindowSize } from '../../core/navigation/window-size';

/** The sizes of the type table; `page` is the ordinary one. */
export type PageTitleSize = 'page' | 'game' | 'games' | 'folders' | 'home';

const SIZES: Readonly<Record<PageTitleSize, string>> = {
  page: 'text-title phone:text-title-file',
  game: 'text-title-game phone:text-title-file',
  games: 'text-title',
  folders: 'text-title phone:text-phone-folders',
  home: 'text-title phone:text-phone-home',
};

/**
 * The one title of a page. Every page places it once; on the phone the top bar shows it instead,
 * unless the page keeps it (`keep`) or has the name of Runback up there.
 */
@Component({
  selector: 'app-page-title',
  template: `
    @if (!inBar()) {
      <h1 class="wrap-anywhere" [class]="sizes[size()]" data-page-title tabindex="-1">
        {{ text() }}
      </h1>
    }
  `,
  host: { class: 'block min-w-0' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PageTitle implements OnInit {
  readonly text = input.required<string>();

  /** Stays in the page on the phone, as on the page of a game or a folder. */
  readonly keep = input(false, { transform: booleanAttribute });

  /** For Search: its words and place, said beside "Back to results". */
  readonly beside = input<string>();

  /** For the browser tab where it isn't the title, such as "Home". */
  readonly tab = input<string>();

  readonly size = input<PageTitleSize>('page');

  protected readonly sizes = SIZES;

  private readonly pageHead = inject(PageHead);

  private readonly destroyRef = inject(DestroyRef);

  private readonly windowSize = inject(WindowSize);

  private readonly wayBack = inject(WayBack);

  protected readonly inBar = computed(
    () => this.windowSize.phone() && !this.keep() && this.wayBack.arrival().data.top === 'back',
  );

  ngOnInit(): void {
    const heading = computed(() => ({
      title: this.text(),
      inBar: this.inBar(),
      beside: this.beside(),
      tab: this.tab(),
    }));

    this.destroyRef.onDestroy(this.pageHead.register(heading));
  }
}
