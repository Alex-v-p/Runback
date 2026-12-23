import { LocationStrategy } from '@angular/common';
import { provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  ApplicationConfig,
  inject,
  provideAppInitializer,
  provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { provideRouter, withInMemoryScrolling, withRouterConfig } from '@angular/router';

import { routes } from './app.routes';
import { apiInterceptors } from './core/api/interceptors';
import { Messages } from './core/messages/messages';
import { PageLocation } from './core/navigation/page-location';
import { PageScroll } from './core/navigation/page-scroll';
import { Theme } from './core/theme/theme';
import { SourceMenuProvider } from './shared/menus/source-menu-provider';
import { SAY_REASON } from './shared/ui/tap-reason';
import { SOURCE_MENU } from './shell/source-menu';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),

    // The router only remembers the heights; `PageScroll` decides when to scroll.
    provideRouter(
      routes,
      withInMemoryScrolling({ scrollPositionRestoration: 'disabled' }),
      // A refused Back steps forward again, instead of writing this page over the earlier one.
      withRouterConfig({ canceledNavigationResolution: 'computed' }),
    ),
    { provide: LocationStrategy, useClass: PageLocation },
    provideAppInitializer(() => {
      inject(PageScroll);
    }),

    provideHttpClient(withInterceptors(apiInterceptors)),

    // A tap on a greyed button says why in a short message; a mouse shows the hint.
    {
      provide: SAY_REASON,
      useFactory: () => {
        const messages = inject(Messages);
        const touch = window.matchMedia?.('(hover: none)');

        return (reason: string) => {
          if (touch?.matches) {
            messages.note(reason);
          }
        };
      },
    },

    { provide: SOURCE_MENU, useExisting: SourceMenuProvider },

    // Creating the service puts the theme on the document before the first page.
    provideAppInitializer(() => {
      inject(Theme);
    }),
  ],
};
