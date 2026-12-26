import { HttpErrorResponse } from '@angular/common/http';

/** An `application/problem+json` body, as the API sends it. */
interface ProblemDetails {
  status?: number;
  code: string;
  title?: string;
  detail?: string;
  correlation_id?: string;
}

/** The code of a change that got no answer: it may or may not be saved (S-19). */
export const NO_ANSWER = 'no_answer';

// No answer at all, or a proxy that says the server behind it did not answer.
const NO_ANSWER_STATUSES = new Set([0, 502, 504]);

export function isNoAnswerStatus(status: number): boolean {
  return NO_ANSWER_STATUSES.has(status);
}

/** The only error type API callers see. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly title: string,
    readonly detail: string,
    readonly correlationId: string | null = null,
    /** From `Retry-After`: how long a refusal for too many tries lasts. */
    readonly retryAfterSeconds: number | null = null,
    /** An earlier try of this press got no answer, so this one says nothing about that try. */
    readonly afterNoAnswer = false,
  ) {
    super(detail);
    this.name = 'ApiError';
  }

  asLaterTry(): ApiError {
    const { status, code, title, detail, correlationId, retryAfterSeconds } = this;

    return new ApiError(status, code, title, detail, correlationId, retryAfterSeconds, true);
  }
}

export function toApiError(response: HttpErrorResponse): ApiError {
  // Status 0: the request never got an answer.
  if (response.status === 0) {
    return new ApiError(0, 'unreachable', 'Server not reachable', 'The server did not answer.');
  }

  const problem = readProblem(response.error);
  const retryAfter = readSeconds(response.headers.get('Retry-After'));

  if (problem) {
    return new ApiError(
      response.status,
      problem.code,
      problem.title ?? 'Request failed',
      problem.detail ?? 'The request failed.',
      problem.correlation_id ?? null,
      retryAfter,
    );
  }

  // For example an HTML error page from the proxy while the API is down.
  return new ApiError(
    response.status,
    'unexpected',
    'Request failed',
    'The request failed.',
    null,
    retryAfter,
  );
}

/** The server sends whole seconds; the date form of the header isn't used. */
function readSeconds(header: string | null): number | null {
  return header !== null && /^\d+$/.test(header) ? Number(header) : null;
}

function readProblem(body: unknown): ProblemDetails | null {
  // Angular leaves an error body as text when the request asked for text or a blob.
  const value = typeof body === 'string' ? parseJson(body) : body;

  if (typeof value !== 'object' || value === null || !('code' in value)) {
    return null;
  }

  return typeof value.code === 'string' ? (value as ProblemDetails) : null;
}

function parseJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}
