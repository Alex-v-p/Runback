import { Route, Routes, UrlMatcher, UrlSegment } from '@angular/router';

import { PageData } from './core/navigation/page-data';
import { requireSession } from './core/session/require-session';
import { keepUnsaved } from './shared/layers/unsaved';

type Page = Route['loadComponent'];

const ORDINARY: PageData = { frame: 'menu', width: 'page', top: 'back' };

/** The pages that the tabs of the phone lead to. */
const TAB: PageData = { ...ORDINARY, top: 'brand' };

const FILE: PageData = { ...ORDINARY, frame: 'narrow', follows: true };

const ALONE: PageData = { frame: 'bare', width: 'page', top: 'brand' };

function page(path: string | UrlMatcher, loadComponent: Page, data: PageData = ORDINARY): Route {
  const address = typeof path === 'string' ? { path } : { matcher: path };
  const guards = data.frame === 'bare' ? {} : { canActivate: [requireSession] };

  return {
    ...address,
    ...guards,
    canDeactivate: [keepUnsaved],
    loadComponent,
    data,
  };
}

/** `/folders/<source key>/<path>`, with a path of any depth. */
const folderMatcher: UrlMatcher = (segments: UrlSegment[]) => {
  if (segments.length < 2 || segments[0].path !== 'folders') {
    return null;
  }

  return { consumed: segments, posParams: { sourceKey: segments[1] } };
};

/** `/activity` and `/activity/<entry>`: one page, so the list stays where it is under an entry. */
const activityMatcher: UrlMatcher = (segments: UrlSegment[]) => {
  if (segments.length > 2 || segments[0]?.path !== 'activity') {
    return null;
  }

  const posParams: Record<string, UrlSegment> = {};

  if (segments[1]) {
    posParams['entryId'] = segments[1];
  }

  return { consumed: segments, posParams };
};

const home = () => import('./features/home/home').then((file) => file.Home);

const newRecordings = () =>
  import('./features/new-recordings/new-recordings').then((file) => file.NewRecordings);

const games = () => import('./features/games/games').then((file) => file.Games);

const noGame = () => import('./features/games/no-game').then((file) => file.NoGame);

const gameRules = () => import('./features/games/game-rules').then((file) => file.GameRules);

const game = () => import('./features/games/game').then((file) => file.Game);

const playthrough = () => import('./features/games/playthrough').then((file) => file.Playthrough);

const organise = () => import('./features/games/organise').then((file) => file.Organise);

const folders = () => import('./features/folders/folders').then((file) => file.Folders);

const folder = () => import('./features/folders/folder').then((file) => file.Folder);

const search = () => import('./features/search/search').then((file) => file.Search);

const saved = () => import('./features/saved/saved').then((file) => file.Saved);

const checkUp = () => import('./features/check-up/check-up').then((file) => file.CheckUp);

const player = () => import('./features/player/player').then((file) => file.Player);

const fileView = () => import('./features/file-view/file-view').then((file) => file.FileView);

const activity = () => import('./features/activity/activity').then((file) => file.Activity);

const settings = () => import('./features/settings/settings').then((file) => file.Settings);

const sources = () => import('./features/settings/sources').then((file) => file.Sources);

const filesThatNeedALook = () =>
  import('./features/settings/files-that-need-a-look').then((file) => file.FilesThatNeedALook);

const account = () => import('./features/settings/account').then((file) => file.Account);

const backup = () => import('./features/settings/backup').then((file) => file.Backup);

const firstSetup = () => import('./features/access/first-setup').then((file) => file.FirstSetup);

const signIn = () => import('./features/access/sign-in').then((file) => file.SignIn);

const passwordReset = () =>
  import('./features/access/password-reset').then((file) => file.PasswordReset);

const notFound = () => import('./features/not-found/not-found').then((file) => file.NotFound);

// One route per address of rule 84. The order matters where a fixed word stands beside a number.
export const routes: Routes = [
  page('', home, { ...TAB, backTo: 'Home' }),
  page('new', newRecordings, { ...ORDINARY, backTo: 'New in your library' }),

  page('games', games, { ...TAB, width: 'wide' }),
  page('games/none', noGame),
  page('games/rules', gameRules),
  page('games/:gameId', game, {
    ...ORDINARY,
    width: 'wide',
    follows: true,
    backTo: 'title',
  }),
  page('games/:gameId/playthroughs/:playthroughId', playthrough, {
    ...ORDINARY,
    width: 'wide',
    follows: true,
    backTo: 'title',
  }),
  page('games/:gameId/organise', organise, { ...ORDINARY, width: 'wide' }),

  page('folders', folders, { ...TAB, width: 'wide' }),
  page(folderMatcher, folder, {
    ...ORDINARY,
    width: 'wide',
    follows: true,
    backTo: 'title',
    folder: true,
  }),

  page('search', search, {
    ...ORDINARY,
    width: 'wide',
    backTo: 'results',
    search: true,
  }),
  page('saved', saved, { ...TAB, width: 'wide', backTo: 'Saved' }),
  page('check-up', checkUp, { ...ORDINARY, backTo: 'Check-up' }),

  page('watch/:recordingId', player, FILE),
  page('view/:fileId', fileView, { ...FILE, width: 'full' }),

  page(activityMatcher, activity, {
    ...ORDINARY,
    backTo: 'Activity',
    severalAddresses: '/activity',
  }),

  page('settings', settings),
  page('settings/sources', sources, { ...ORDINARY, backTo: 'Sources' }),
  page('settings/sources/files', filesThatNeedALook, {
    ...ORDINARY,
    backTo: 'Sources',
  }),
  page('settings/sources/:sourceKey', sources, {
    ...ORDINARY,
    backTo: 'Sources',
  }),
  page('settings/sources/:sourceKey/:year', sources, {
    ...ORDINARY,
    backTo: 'Sources',
  }),
  page('settings/account', account),
  page('settings/backup', backup),

  page('setup', firstSetup, ALONE),
  page('setup/folders', firstSetup, ALONE),
  page('setup/check', firstSetup, ALONE),
  page('setup/demo', firstSetup, ALONE),
  page('sign-in', signIn, ALONE),
  page('reset', passwordReset, ALONE),

  page('**', notFound),
];
