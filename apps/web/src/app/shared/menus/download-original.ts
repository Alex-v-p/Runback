/** The action Download the original: the untouched file, saved by the browser. */

import { DOCUMENT } from '@angular/common';
import { Injectable, inject } from '@angular/core';

import { API_BASE_PATH } from '../../core/api/api-config';

export type OriginalFile = { kind: 'video'; contentId: string } | { kind: 'file'; entryId: string };

export function originalUrl(file: OriginalFile): string {
  const path =
    file.kind === 'video'
      ? `/media/${file.contentId}/file`
      : `/documents/files/${file.entryId}/original`;

  return `${API_BASE_PATH}${path}?download=true`;
}

@Injectable({ providedIn: 'root' })
export class DownloadOriginal {
  private readonly document = inject(DOCUMENT);

  // ASSUMPTION(BE2): the API can't say beforehand whether the file can be read, so the browser
  // gets the address at once. The question comes in step 11 (rule 399).
  run(file: OriginalFile): void {
    const link = this.document.createElement('a');

    link.href = originalUrl(file);
    // The server names the file.
    link.download = '';
    this.document.body.append(link);
    link.click();
    link.remove();
  }
}
