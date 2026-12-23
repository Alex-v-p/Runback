import { TestBed } from '@angular/core/testing';

import { BackCloses } from './back-closes';
import { WindowSize } from './window-size';

describe('BackCloses', () => {
  function onPhone(phone: boolean): BackCloses {
    TestBed.configureTestingModule({
      providers: [{ provide: WindowSize, useValue: { phone: () => phone } }],
    });

    return TestBed.inject(BackCloses);
  }

  function popped(): Promise<void> {
    return new Promise((resolve) =>
      window.addEventListener('popstate', () => resolve(), { once: true }),
    );
  }

  async function pressBack(): Promise<void> {
    const done = popped();

    history.back();
    await done;
  }

  it('closes the layer on top and keeps one that stays open', async () => {
    const backCloses = onPhone(true);
    const closed: string[] = [];
    let mayClose = false;

    backCloses.register(() => {
      closed.push('dialog');

      return mayClose;
    });
    backCloses.register(() => {
      closed.push('menu');

      return true;
    });

    await pressBack();
    await pressBack();

    mayClose = true;
    await pressBack();

    expect(closed).toEqual(['menu', 'dialog', 'dialog']);
  });

  it('takes its history entry away when the layer closes by another way', async () => {
    const backCloses = onPhone(true);
    const back = vi.fn(() => true);

    history.replaceState({ page: 1 }, '');

    await backCloses.register(back).release();

    expect(history.state).toEqual({ page: 1 });
    expect(back).not.toHaveBeenCalled();
  });

  it('leaves the history alone on a desktop', () => {
    const backCloses = onPhone(false);
    const length = history.length;

    const handle = backCloses.register(() => true);

    expect(history.length).toBe(length);
    expect(handle.release()).toBeNull();
  });
});
