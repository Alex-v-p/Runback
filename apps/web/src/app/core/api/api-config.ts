/** Every API route sits under this prefix, on the same origin as the app. */
export const API_BASE_PATH = '/api';

/** The backend sets this readable cookie; unsafe requests must echo it in the header. */
export const CSRF = {
  cookieName: 'runback_csrf',
  headerName: 'X-CSRF-Token',
} as const;

export function isApiRequest(url: string): boolean {
  return url.startsWith(`${API_BASE_PATH}/`);
}
