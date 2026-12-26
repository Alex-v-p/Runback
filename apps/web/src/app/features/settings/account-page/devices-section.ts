import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  inject,
  signal,
} from '@angular/core';
import { Router } from '@angular/router';

import { addresses } from '../../../core/addresses/addresses';
import { ApiClient } from '../../../core/api/api-client';
import { UNREACHABLE_REASON } from '../../../core/availability/reasons';
import type { components } from '../../../core/api/generated/schema';
import { REPEATABLE, createChange } from '../../../core/api/change';
import { createLoad } from '../../../core/api/load';
import { focusAfterRemoval } from '../../../core/keyboard/focus';
import { Messages } from '../../../core/messages/messages';
import { WindowSize } from '../../../core/navigation/window-size';
import { ServerStatus } from '../../../core/server/server-status';
import { SignOut } from '../../../core/session/sign-out';
import { Dialog } from '../../../shared/layers/dialog';
import { Button } from '../../../shared/ui/button';
import { Icon } from '../../../shared/ui/icon';
import { Loading } from '../../../shared/ui/loading';
import {
  Device,
  deviceName,
  inOrder,
  isPhone,
  otherDevicesQuestion,
  usedWords,
} from './device-words';

type AuthStatus = components['schemas']['AuthStatus'];

type EndedDevices = components['schemas']['EndedDevices'];

/** From the 11th device on, "Show all 14". */
const FIRST_SHOWN = 10;

/** What is asked before signing out: one named device, or all others. */
type Question = { kind: 'one'; device: Device } | { kind: 'others'; devices: Device[] };

/** Signed-in devices: the list, Sign out for each, and Sign out other devices. */
@Component({
  selector: 'app-devices-section',
  imports: [Button, Dialog, Icon, Loading],
  templateUrl: './devices-section.html',
  host: { class: 'block' },
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DevicesSection {
  private readonly api = inject(ApiClient);

  private readonly router = inject(Router);

  private readonly messages = inject(Messages);

  private readonly signOut = inject(SignOut);

  protected readonly windowSize = inject(WindowSize);

  protected readonly serverStatus = inject(ServerStatus);

  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected readonly load = createLoad(() => this.api.get<{ items: Device[] }>('/auth/sessions'));

  private readonly status = createLoad(() => this.api.get<AuthStatus>('/auth/status'), {
    retryFailed: true,
  });

  /** Signed out here, while the list may still hold them. */
  private readonly ended = signal<ReadonlySet<string>>(new Set());

  private readonly showAll = signal(false);

  protected readonly question = signal<Question | null>(null);

  private readonly devices = computed(() => {
    const items = this.load.value()?.items ?? [];

    return inOrder(items.filter((device) => !this.ended().has(device.id)));
  });

  protected readonly shown = computed(() => {
    const devices = this.showAll() ? this.devices() : this.devices().slice(0, FIRST_SHOWN);
    const now = new Date();

    return devices.map((device) => ({
      device,
      name: deviceName(device),
      phone: isPhone(device),
      used: device.current ? 'This device' : usedWords(device.last_seen_at, now),
    }));
  });

  protected readonly hiddenTotal = computed(() =>
    this.devices().length > this.shown().length ? this.devices().length : 0,
  );

  protected readonly others = computed(() => this.devices().filter((device) => !device.current));

  /** The numbers of days come from the server. */
  readonly sessionWords = computed(() => {
    const status = this.status.value();

    if (!status) {
      return '';
    }

    const days = (count: number) => (count === 1 ? '1 day' : `${count} days`);

    return `You sign in again after ${days(status.session_idle_days)} without use, or after ${days(status.session_max_days)} at most.`;
  });

  protected readonly dialog = computed(() => {
    const question = this.question();

    if (!question) {
      return null;
    }

    if (question.kind === 'one') {
      return {
        heading: `Sign out ${deviceName(question.device)}?`,
        text: 'It needs your password again. This can’t be undone.',
        button: 'Sign out',
      };
    }

    return {
      heading: 'Sign out other devices?',
      text: otherDevicesQuestion(question.devices),
      button: `Sign out ${question.devices.length} devices`,
    };
  });

  protected readonly away = computed(() =>
    this.serverStatus.isAway() ? UNREACHABLE_REASON : '',
  );

  protected press(device: Device): void {
    if (device.current) {
      // Signing this device out stays possible while Runback can't be reached.
      this.signOut.run();
    } else {
      this.question.set({ kind: 'one', device });
    }
  }

  protected askAboutOthers(): void {
    const others = this.others();

    // With one other device the question names it.
    this.question.set(
      others.length === 1
        ? { kind: 'one', device: others[0] }
        : { kind: 'others', devices: others },
    );
  }

  protected showEvery(): void {
    const first = this.shown().length;

    this.showAll.set(true);

    // The button leaves, so the focus goes to the first device it brought.
    setTimeout(() => this.signOutButtons()[first]?.focus());
  }

  protected confirm(): void {
    const question = this.question();

    this.question.set(null);

    if (question?.kind === 'one') {
      this.signOutOne(question.device);
    } else if (question) {
      this.signOutOthers();
    }
  }

  private signOutOne(device: Device): void {
    const name = deviceName(device);
    const change = createChange<unknown>(
      (context) => this.api.delete(`/auth/sessions/${device.id}`, context),
      REPEATABLE,
    );

    const attempt = () =>
      change.run().subscribe({
        next: () => {
          this.remove([device.id]);
          this.say(`${name} is signed out`);
        },
        error: (error: unknown) =>
          this.messages.saveFailed(error, {
            what: name,
            failed: `${name} is still signed in. Runback couldn’t sign it out.`,
            detail: `Runback couldn’t sign out ${name}.`,
            retry: attempt,
            subject: `sign-out-device ${device.id}`,
          }),
      });

    attempt();
  }

  private signOutOthers(): void {
    const change = createChange<EndedDevices>(
      (context) => this.api.post<EndedDevices>('/auth/sessions/sign-out-others', null, context),
      REPEATABLE,
    );

    const attempt = () =>
      change.run().subscribe({
        next: ({ items }) => {
          // Only those the server ended: a kept answer is older than the list.
          this.remove(items.map((device) => device.id));

          // The real number: a device may have signed in while the question was open.
          if (items.length === 1) {
            this.say(`${deviceName(items[0])} is signed out`);
          } else if (items.length > 1) {
            this.say(`${items.length} devices signed out`);
          }
        },
        error: (error: unknown) =>
          this.messages.saveFailed(error, {
            what: 'Signing out',
            failed: 'The other devices are still signed in. Runback couldn’t sign them out.',
            detail: 'Runback couldn’t sign out the other devices.',
            retry: attempt,
            subject: 'sign-out-others',
          }),
      });

    attempt();
  }

  private say(text: string): void {
    const show = () => {
      const { commands, queryParams } = addresses.activity();

      void this.router.navigate(commands, { queryParams });
    };

    this.messages.worked(text, { actions: [{ label: 'Show in Activity', run: show }] });
  }

  private remove(ids: string[]): void {
    const buttons = this.signOutButtons();
    const focused = buttons.indexOf(this.host.ownerDocument.activeElement as HTMLElement);
    // The button of all others leaves with them.
    const otherFocused = this.host.ownerDocument.activeElement?.hasAttribute('data-others');

    this.ended.update((ended) => new Set([...ended, ...ids]));

    if (focused < 0 && !otherFocused) {
      return;
    }

    setTimeout(() => {
      const heading = this.host.closest('section')?.querySelector<HTMLElement>('h2') ?? null;

      focusAfterRemoval(this.signOutButtons(), Math.max(focused, 0), heading);
    });
  }

  private signOutButtons(): HTMLElement[] {
    return [...this.host.querySelectorAll<HTMLElement>('[data-sign-out]')];
  }
}
