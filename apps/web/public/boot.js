// Runs before the app and before the first paint. Plain script: nothing here is built.
(() => {
  const page = document.documentElement;

  // The theme this device showed last (see `core/theme/theme.ts`), so that nothing blinks dark.
  let choice = null;

  try {
    choice = localStorage.getItem('runback.theme');
  } catch {
    // Blocked storage: dark, as the app does.
  }

  const deviceIsLight = matchMedia('(prefers-color-scheme: light)').matches;
  const isLight = choice === 'light' || (choice === 'system' && deviceIsLight);

  page.dataset.theme = isLight ? 'light' : 'dark';

  // Rule 381 while the app itself is still on its way; the app's first render replaces all of it.
  setTimeout(() => (page.dataset.boot = 'shapes'), 300);
  setTimeout(() => (page.dataset.boot = 'slow'), 10_000);
  setTimeout(() => (page.dataset.boot = 'failed'), 60_000);

  addEventListener('click', (event) => {
    if (event.target.closest?.('[data-reload]')) {
      location.reload();
    }
  });
})();
