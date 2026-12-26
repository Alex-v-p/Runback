/** The addresses of the stills the API makes. */

import { API_BASE_PATH } from '../../core/api/api-config';

export function videoStillUrl(contentId: string): string {
  return `${API_BASE_PATH}/media/${contentId}/thumbnail`;
}

/** Pictures and PDFs. */
export function fileStillUrl(entryId: string): string {
  return `${API_BASE_PATH}/documents/files/${entryId}/thumbnail`;
}
