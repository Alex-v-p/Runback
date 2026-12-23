import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API_BASE_PATH } from './api-config';

export type QueryParams = Record<string, string | number | boolean | null | undefined>;

/**
 * Calls to the Runback API. Paths are relative to `/api`, for example `/health`.
 * Cookies go along because the API is on the same origin; failures arrive as `ApiError`.
 */
@Injectable({ providedIn: 'root' })
export class ApiClient {
  private readonly http = inject(HttpClient);

  get<Response>(path: string, query: QueryParams = {}): Observable<Response> {
    return this.http.get<Response>(this.url(path), { params: toHttpParams(query) });
  }

  post<Response>(path: string, body: unknown = null): Observable<Response> {
    return this.http.post<Response>(this.url(path), body);
  }

  put<Response>(path: string, body: unknown): Observable<Response> {
    return this.http.put<Response>(this.url(path), body);
  }

  patch<Response>(path: string, body: unknown): Observable<Response> {
    return this.http.patch<Response>(this.url(path), body);
  }

  delete<Response>(path: string): Observable<Response> {
    return this.http.delete<Response>(this.url(path));
  }

  private url(path: string): string {
    return `${API_BASE_PATH}${path}`;
  }
}

/** Leaves out empty values, so optional filters don't end up as `?name=undefined`. */
function toHttpParams(query: QueryParams): HttpParams {
  let params = new HttpParams();

  for (const [name, value] of Object.entries(query)) {
    if (value !== null && value !== undefined) {
      params = params.set(name, value);
    }
  }

  return params;
}
