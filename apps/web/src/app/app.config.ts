import { provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  ApplicationConfig,
  inject,
  provideAppInitializer,
  provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { provideRouter, withInMemoryScrolling } from '@angular/router';

import { routes } from './app.routes';
import { apiInterceptors } from './core/api/interceptors';
import { Messages } from './core/messages/messages';
import { Theme } from './core/theme/theme';
import { SourceMenuProvider } from './shared/menus/source-menu-provider';
import { SAY_REASON } from './shared/ui/tap-reason';
import { SOURCE_MENU } from './shell/source-menu';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(routes, withInMemoryScrolling({ scrollPositionRestoration: 'enabled' })),
    provideHttpClient(withInterceptors(apiInterceptors)),

    // A tap or Enter on a greyed button says why in a short message; a mouse shows the hint.
    {
      provide: SAY_REASON,
      useFactory: () => {
        const messages = inject(Messages);

        return (reason: string) => messages.note(reason);
      },
    },

    { provide: SOURCE_MENU, useExisting: SourceMenuProvider },

    // Creating the service puts the theme on the document before the first page.
    provideAppInitializer(() => {
      inject(Theme);
    }),
  ],
};
