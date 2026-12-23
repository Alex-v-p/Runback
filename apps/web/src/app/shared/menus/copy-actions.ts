/** Copy link and Copy path, as every menu does them. */

import { DOCUMENT } from '@angular/common';
import { Injectable, inject } from '@angular/core';
import { Router } from '@angular/router';

import type { Address } from '../../core/addresses/addresses';
import { Clipboard } from '../../core/messages/clipboard';
import { Messages } from '../../core/messages/messages';

@Injectable({ providedIn: 'root' })
export class CopyActions {
  private readonly router = inject(Router);

  private readonly document = inject(DOCUMENT);

  private readonly clipboard = inject(Clipboard);

  private readonly messages = inject(Messages);

  /** The address of the page alone, without the way back or a list to go through. */
  async link({ commands, queryParams, fragment }: Address): Promise<void> {
    const tree = this.router.createUrlTree(commands, { queryParams, fragment });
    const url = new URL(this.router.serializeUrl(tree), this.document.baseURI).href;

    if (await this.clipboard.copy(url, 'link')) {
      this.messages.worked('Link copied');
    }
  }

  /** The exact stored path, such as `Recordings/2024/Terraria/Run A`. */
  async path(path: string): Promise<void> {
    if (await this.clipboard.copy(path, 'path')) {
      this.messages.worked('Path copied');
    }
  }
}
