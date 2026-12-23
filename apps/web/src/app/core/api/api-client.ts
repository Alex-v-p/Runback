import { HttpClient, HttpContext, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

import { API_BASE_PATH } from './api-config';

type QueryValue = string | number | boolean;

/** A list is sent as the same name several times. */
export type QueryParams = Record<string, QueryValue | readonly QueryValue[] | null | undefined>;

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

  /** `context` carries the request number of a change (see `createChange`). */
  post<Response>(path: string, body: unknown = null, context?: HttpContext): Observable<Response> {
    return this.http.post<Response>(this.url(path), body, { context });
  }

  put<Response>(path: string, body: unknown, context?: HttpContext): Observable<Response> {
    return this.http.put<Response>(this.url(path), body, { context });
  }

  patch<Response>(path: string, body: unknown, context?: HttpContext): Observable<Response> {
    return this.http.patch<Response>(this.url(path), body, { context });
  }

  delete<Response>(path: string, context?: HttpContext): Observable<Response> {
    return this.http.delete<Response>(this.url(path), { context });
  }

  private url(path: string): string {
    return `${API_BASE_PATH}${path}`;
  }
}

/** Leaves out empty values, so optional filters don't end up as `?name=undefined`. */
function toHttpParams(query: QueryParams): HttpParams {
  let params = new HttpParams();

  for (const [name, value] of Object.entries(query)) {
    if (value === null || value === undefined) {
      continue;
    }

    for (const each of Array.isArray(value) ? value : [value as QueryValue]) {
      params = params.append(name, each);
    }
  }

  return params;
}
