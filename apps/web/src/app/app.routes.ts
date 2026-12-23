import { Routes } from '@angular/router';

import { Home } from './features/home/home';
import { NotFound } from './features/not-found/not-found';

export const routes: Routes = [
  // Feature screens go above the catch-all.
  { path: '', component: Home, title: 'Runback' },
  { path: '**', component: NotFound, title: 'Page not found · Runback' },
];
