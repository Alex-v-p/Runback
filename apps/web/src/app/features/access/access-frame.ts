import { DOCUMENT, NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input } from '@angular/core';
import { RouterLink } from '@angular/router';

import { addresses } from '../../core/addresses/addresses';
import { Logo } from '../../shell/logo';
import { Icon } from '../../shared/ui/icon';
import { PageTitle } from '../../shared/ui/page-title';

interface SetupStep {
  name: string;
  text: string;
}

const PASSWORD_STEP: SetupStep = { name: 'Password', text: 'Only you can open it' };

const STEPS: readonly SetupStep[] = [
  PASSWORD_STEP,
  { name: 'Folders', text: 'What Runback shows' },
  { name: 'First check', text: 'Runs while you browse' },
];

const DEMO_STEPS: readonly SetupStep[] = [
  PASSWORD_STEP,
  { name: 'Demo library', text: 'Made-up recordings' },
];

const INSECURE = {
  heading: 'Sign-in needs a secure address',
  text:
    'Your browser only keeps you signed in on a secure address. Open Runback with https:// in ' +
    'front. The installation guide says how to set that up.',
};

/**
 * The page without a menu: a card for Sign in and Password reset, or the steps beside the content
 * for First setup. Where the address isn't safe for a password, nothing of the content is shown.
 */
@Component({
  selector: 'app-access-frame',
  imports: [Icon, Logo, NgTemplateOutlet, PageTitle, RouterLink],
  template: `
    <ng-template #brand>
      <span class="flex items-center gap-2.5 text-brand">
        <app-logo />
        Runback
      </span>
    </ng-template>

    <ng-template #demoMark>
      <span
        class="inline-flex min-h-7.5 items-center gap-1.5 self-start rounded-full border border-warn
          px-3 text-small font-semibold text-warn"
      >
        <app-icon name="info" [size]="15" />
        Demo library
      </span>
    </ng-template>

    <!-- One slot for both layouts: a second one would stay empty. -->
    <ng-template #content>
      <ng-content />
    </ng-template>

    @if (stepsShown()) {
      <div class="flex min-h-dvh phone:flex-col desktop:-mx-8 desktop:-my-5 wide:-mx-10">
        <div class="flex items-center justify-between gap-3 desktop:hidden">
          <ng-container *ngTemplateOutlet="brand" />

          <span class="text-small text-muted">Step {{ step() }} of {{ steps().length }}</span>
        </div>

        <div
          class="flex w-80 max-w-[30vw] shrink-0 flex-col gap-10 bg-side p-[min(--spacing(8),3vw)] wrap-anywhere phone:hidden"
        >
          <ng-container *ngTemplateOutlet="brand" />

          <ol class="m-0 flex list-none flex-col gap-6 p-0">
            @for (each of steps(); track each.name; let index = $index) {
              <li class="flex gap-3.5" [attr.aria-current]="index + 1 === step() ? 'step' : null">
                <span
                  class="flex size-7 shrink-0 items-center justify-center rounded-full border
                    text-small font-semibold"
                  [class]="circle(index + 1)"
                >
                  @if (index + 1 < step()!) {
                    <app-icon name="check" [size]="15" />

                    <span class="sr-only">Done</span>
                  } @else {
                    {{ index + 1 }}
                  }
                </span>

                <span class="flex flex-col">
                  <span class="text-body" [class.font-semibold]="index + 1 === step()">
                    {{ each.name }}
                  </span>

                  <span class="text-small text-subtle">{{ each.text }}</span>
                </span>
              </li>
            }
          </ol>

          <div class="mt-auto flex flex-col gap-5">
            @if (demo()) {
              <ng-container *ngTemplateOutlet="demoMark" />
            }

            <p class="m-0 flex gap-2.5 text-control text-muted">
              <app-icon name="lock" [size]="18" />

              <span>
                Runback only reads your folders. It never changes, moves or deletes a recording.
              </span>
            </p>
          </div>
        </div>

        <div
          class="flex min-w-0 grow flex-col gap-6 pt-8 desktop:px-[min(--spacing(18),5vw)] desktop:py-16"
        >
          <div class="flex flex-col gap-2 desktop:max-w-244">
            @if (demo()) {
              <div class="flex desktop:hidden">
                <ng-container *ngTemplateOutlet="demoMark" />
              </div>
            }

            <app-page-title keep [text]="heading()" />

            @if (intro()) {
              <p class="m-0 text-muted">{{ intro() }}</p>
            }
          </div>

          <div class="desktop:max-w-244">
            <ng-container *ngTemplateOutlet="content" />
          </div>
        </div>
      </div>
    } @else {
      <div
        class="mx-auto flex w-full flex-col gap-6 desktop:mt-12 desktop:rounded-panel
          desktop:border desktop:border-line desktop:p-7"
        [class]="wide() ? 'max-w-116' : 'max-w-101'"
      >
        <!-- With a way back, the phone shows that in place of the name. -->
        <div [class.phone:hidden]="backShown()">
          <ng-container *ngTemplateOutlet="brand" />
        </div>

        @if (backShown()) {
          @if (backOff()) {
            <span
              class="inline-flex min-h-11 items-center gap-1.5 self-start text-action text-text/60"
            >
              <app-icon name="left" [size]="18" />
              Sign in
            </span>
          } @else {
            <a
              class="inline-flex min-h-11 items-center gap-1.5 self-start rounded-control text-action
                text-text no-underline"
              [routerLink]="signIn"
            >
              <app-icon name="left" [size]="18" />
              Sign in
            </a>
          }
        }

        @if (demo()) {
          <ng-container *ngTemplateOutlet="demoMark" />
        }

        <app-page-title
          keep
          class="[&>h1]:text-signin"
          [text]="insecure() ? insecureWords.heading : heading()"
        />

        @if (insecure()) {
          <p class="m-0 text-muted">{{ insecureWords.text }}</p>
        } @else if (!unsure()) {
          @if (intro()) {
            <p class="m-0 text-muted">{{ intro() }}</p>
          }

          <ng-container *ngTemplateOutlet="content" />
        }
      </div>
    }
  `,
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AccessFrame {
  readonly heading = input.required<string>();

  readonly intro = input('');

  /** `secure_cookies` of /auth/status; null while that isn't known. */
  readonly secureCookies = input.required<boolean | null>();

  readonly demo = input(false);

  /** The step of First setup, from 1; null gives the card of Sign in and Password reset. */
  readonly step = input<number | null>(null);

  /** The wider card of Password reset. */
  readonly wide = input(false);

  /** The link "Sign in" above the title. */
  readonly back = input(false);

  /** While the form is being sent, the way back waits too. */
  readonly backOff = input(false);

  private readonly window = inject(DOCUMENT).defaultView;

  protected readonly signIn = addresses.signIn().commands;

  protected readonly insecureWords = INSECURE;

  /** The browser would not keep the sign-in, and the password would cross the network in the open. */
  protected readonly insecure = computed(
    () => this.secureCookies() === true && this.window?.isSecureContext === false,
  );

  /** On http, nothing can be typed before the server has said whether it allows that. */
  protected readonly unsure = computed(
    () => this.secureCookies() === null && this.window?.isSecureContext === false,
  );

  protected readonly stepsShown = computed(
    () => this.step() !== null && !this.insecure() && !this.unsure(),
  );

  protected readonly backShown = computed(() => this.back() && !this.insecure());

  protected readonly steps = computed(() => (this.demo() ? DEMO_STEPS : STEPS));

  protected circle(number: number): string {
    const current = this.step()!;

    if (number < current) {
      return 'border-ok text-ok';
    }

    return number === current
      ? 'border-accent bg-accentsoft text-accent'
      : 'border-edge text-muted';
  }
}
