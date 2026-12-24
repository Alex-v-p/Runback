import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/**
 * `cards`, `rows` with pictures, `lines` of text with a small box, as in a dialog, or `field`, a
 * box the size of a text field.
 */
export type ShapeKind = 'cards' | 'rows' | 'lines' | 'field';

/** Grey shapes in the final layout while something loads (S10). Never read out. */
@Component({
  selector: 'app-shapes',
  template: `
    @for (place of places(); track place) {
      @switch (kind()) {
        @case ('cards') {
          <div class="flex flex-col gap-2.5">
            <span class="block aspect-video rounded-control bg-shape"></span>

            <div class="flex flex-col gap-0.5">
              <span class="flex h-5.5 items-center">
                <span class="h-3.5 w-3/5 rounded-length bg-shape"></span>
              </span>

              <span class="flex h-4.5 items-center">
                <span class="h-3 w-4/5 rounded-length bg-shape"></span>
              </span>

              <span class="flex h-6 items-center">
                <span class="h-3 w-7/10 rounded-length bg-shape"></span>
              </span>
            </div>
          </div>
        }

        @case ('field') {
          <span class="block h-11 rounded-control bg-shape"></span>
        }

        @default {
          <div class="flex items-center gap-4 border-b border-line py-3">
            @if (kind() === 'rows') {
              <span class="block aspect-video w-24 shrink-0 rounded-control bg-shape"></span>
            } @else {
              <span class="block size-5 shrink-0 rounded-tick bg-shape"></span>
            }

            <span class="flex flex-1 flex-col gap-2">
              <span class="h-3.5 w-2/5 rounded-length bg-shape"></span>
              <span class="h-3 w-3/5 rounded-length bg-shape"></span>
            </span>
          </div>
        }
      }
    }
  `,
  host: {
    'aria-hidden': 'true',
    '[class]': 'classes()',
  },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class Shapes {
  readonly kind = input<ShapeKind>('rows');

  readonly count = input(3);

  protected readonly places = computed(() =>
    Array.from({ length: this.count() }, (_, place) => place),
  );

  protected readonly classes = computed(() => {
    if (this.kind() === 'cards') {
      return 'grid grid-cols-[repeat(auto-fill,minmax(--spacing(56),1fr))] gap-x-5 gap-y-6';
    }

    return this.kind() === 'field' ? 'flex flex-col gap-3' : 'flex flex-col';
  });
}
