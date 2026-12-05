import type { ApiErrorPayload, ValidationErrorDetailItem } from '../types/api';

const DEFAULT_API_BASE_URL = '/api';
const DEFAULT_TIMEOUT_MS = 15_000;

function resolveApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  if (typeof configured !== 'string') {
    return DEFAULT_API_BASE_URL;
  }
  const trimmed = configured.trim();
  if (!trimmed) {
    return DEFAULT_API_BASE_URL;
  }
  return trimmed.endsWith('/') ? trimmed.slice(0, -1) : trimmed;
}

function resolveDefaultTimeoutMs(): number {
  const raw = import.meta.env.VITE_API_TIMEOUT_MS;
  if (typeof raw !== 'string') {
    return DEFAULT_TIMEOUT_MS;
  }
  const parsed = Number.parseInt(raw, 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : DEFAULT_TIMEOUT_MS;
}

export interface ApiClientErrorOptions {
  status: number;
  errorCode: string;
  detail: string;
  isNetworkError?: boolean;
  isTimeout?: boolean;
  validationErrors?: ValidationErrorDetailItem[];
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly errorCode: string;
  readonly detail: string;
  readonly isNetworkError: boolean;
  readonly isTimeout: boolean;
  readonly validationErrors?: ValidationErrorDetailItem[];

  constructor(options: ApiClientErrorOptions) {
    super(options.detail);
    this.name = 'ApiClientError';
    this.status = options.status;
    this.errorCode = options.errorCode;
    this.detail = options.detail;
    this.isNetworkError = Boolean(options.isNetworkError);
    this.isTimeout = Boolean(options.isTimeout);
    this.validationErrors = options.validationErrors;
  }
}

function formatValidationErrors(items: ValidationErrorDetailItem[]): string {
  const formatted = items
    .map((item) => {
      const locParts = (item.loc ?? [])
        .map((segment) => String(segment))
        .filter((segment) => segment !== 'body');
      const prefix = locParts.length > 0 ? `${locParts.join('.')}: ` : '';
      const message = typeof item.msg === 'string' && item.msg ? item.msg : 'Invalid value';
      return `${prefix}${message}`;
    })
    .filter(Boolean);

  return formatted.length > 0
    ? formatted.join('; ')
    : 'Validation failed for one or more request fields.';
}

function fallbackMessageForStatus(status: number): string {
  switch (status) {
    case 400:
      return 'The request was rejected due to an invalid or unsafe input.';
    case 404:
      return 'The requested repository or resource was not found.';
    case 409:
      return 'Repository analysis is already in progress or state changed concurrently.';
    case 413:
      return 'The repository or request exceeds configured size limits.';
    case 422:
      return 'Input validation failed. Check the repository URL and optional branch name.';
    case 502:
    case 503:
    case 504:
      return 'Upstream GitHub or analysis service is temporarily unavailable.';
    default:
      return `Backend returned an unexpected error (HTTP ${status}).`;
  }
}

function parseApiError(
  status: number,
  bodyText: string,
  contentType: string | null,
): ApiClientError {
  const looksJson =
    Boolean(contentType?.toLowerCase().includes('json')) ||
    bodyText.trimStart().startsWith('{');

  if (looksJson && bodyText.trim()) {
    try {
      const parsed = JSON.parse(bodyText) as ApiErrorPayload;
      const errorCode =
        typeof parsed.error_code === 'string' && parsed.error_code.trim()
          ? parsed.error_code.trim()
          : status === 422
            ? 'validation_error'
            : `http_${status}`;

      if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
        return new ApiClientError({
          status,
          errorCode,
          detail: parsed.detail.trim(),
        });
      }

      if (Array.isArray(parsed.detail)) {
        return new ApiClientError({
          status,
          errorCode,
          detail: formatValidationErrors(parsed.detail),
          validationErrors: parsed.detail,
        });
      }
    } catch {
      // Fall through to non-JSON handling cleanly.
    }
  }

  return new ApiClientError({
    status,
    errorCode: `http_${status}`,
    detail: fallbackMessageForStatus(status),
  });
}

export interface ApiRequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number;
}

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const baseUrl = resolveApiBaseUrl();
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const url = `${baseUrl}${normalizedPath}`;
  const timeoutMs = options.timeoutMs ?? resolveDefaultTimeoutMs();

  const controller = new AbortController();
  let timedOut = false;

  const onExternalAbort = () => {
    controller.abort(options.signal?.reason);
  };

  if (options.signal) {
    if (options.signal.aborted) {
      controller.abort(options.signal.reason);
    } else {
      options.signal.addEventListener('abort', onExternalAbort, { once: true });
    }
  }

  const timeoutHandle = globalThis.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);

  const headers: Record<string, string> = {
    Accept: 'application/json',
  };

  let serializedBody: string | undefined;
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    serializedBody = JSON.stringify(options.body);
  }

  try {
    const response = await fetch(url, {
      method: options.method ?? 'GET',
      headers,
      body: serializedBody,
      signal: controller.signal,
    });

    if (!response.ok) {
      const bodyText = await response.text().catch(() => '');
      throw parseApiError(response.status, bodyText, response.headers.get('content-type'));
    }

    if (response.status === 204) {
      return undefined as T;
    }

    return (await response.json()) as T;
  } catch (error) {
    if (error instanceof ApiClientError) {
      throw error;
    }

    if (timedOut) {
      throw new ApiClientError({
        status: 0,
        errorCode: 'request_timeout',
        detail: `Request timed out after ${Math.round(timeoutMs / 1000)}s while waiting for the RepoMind backend.`,
        isTimeout: true,
      });
    }

    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new ApiClientError({
        status: 0,
        errorCode: 'request_aborted',
        detail: 'Request was cancelled.',
      });
    }

    throw new ApiClientError({
      status: 0,
      errorCode: 'network_error',
      detail: 'Unable to reach the RepoMind backend API. Verify the FastAPI server is running.',
      isNetworkError: true,
    });
  } finally {
    globalThis.clearTimeout(timeoutHandle);
    options.signal?.removeEventListener('abort', onExternalAbort);
  }
}
