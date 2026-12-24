import { focusArrival } from './focus-arrival';
import { BARE_PAGE } from './page-data';
import type { Spot } from './way-back';

describe('coming back to an item', () => {
  let main: HTMLElement;
  let stop: () => void;

  const card = (key: string) =>
    `<div data-roving-item="${key}">
      <a href="/watch/${key}" data-roving>${key}</a>
      <a href="/folders/a">Folder of ${key}</a>
    </div>`;

  const comeBack = (spot: Omit<Spot, 'scrollY'>) => {
    const arrival = { data: BARE_PAGE, number: 2, newPage: true, sameLoad: true };

    stop = focusArrival({ ...arrival, spot: { ...spot, scrollY: 0 } }, document);
  };

  const listArrives = async () => {
    main.insertAdjacentHTML('beforeend', card('1') + card('2'));
    await new Promise((resolve) => setTimeout(resolve));
  };

  beforeEach(() => {
    main = document.body.appendChild(document.createElement('main'));
  });

  afterEach(() => {
    stop();
    main.remove();
  });

  it('finds the link in the card it was in, not the first with the same address', async () => {
    await listArrives();
    comeBack({ item: '/folders/a', key: '2' });

    expect(document.activeElement?.textContent).toBe('Folder of 2');
  });

  it('takes the main control of the card whose menu was used', async () => {
    await listArrives();
    comeBack({ item: null, key: '2' });

    expect(document.activeElement?.getAttribute('href')).toBe('/watch/2');
  });

  it('takes the focus when the list arrives late', async () => {
    comeBack({ item: '/watch/2' });
    await listArrives();

    expect(document.activeElement?.getAttribute('href')).toBe('/watch/2');
  });

  it('only rings the item once the owner has done something else', async () => {
    const field = main.appendChild(document.createElement('input'));

    comeBack({ item: '/watch/2' });
    field.focus();
    await listArrives();

    expect(document.activeElement).toBe(field);
    expect(main.querySelector('[data-ringed]')?.getAttribute('href')).toBe('/watch/2');
  });
});
