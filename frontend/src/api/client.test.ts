import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClientError, apiRequest } from './client';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('apiRequest', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it('parses JSON responses for successful requests', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({ status: 'ok', service: 'RepoMind' }, 200),
    );
    vi.stubGlobal('fetch', fetchMock);

    const payload = await apiRequest<{ status: string; service: string }>('/health');
    expect(payload).toEqual({ status: 'ok', service: 'RepoMind' });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/health',
      expect.objectContaining({ method: 'GET' }),
    );
  });

  it('parses RepoMindError string details across 4xx and 5xx statuses', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        { detail: 'Repository not found.', error_code: 'repository_not_found' },
        404,
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiRequest('/repositories/missing')).rejects.toMatchObject({
      name: 'ApiClientError',
      status: 404,
      errorCode: 'repository_not_found',
      detail: 'Repository not found.',
    });
  });

  it('formats FastAPI Pydantic validation 422 array payloads safely', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        {
          detail: [
            {
              type: 'string_too_short',
              loc: ['body', 'url'],
              msg: 'String should have at least 1 character',
            },
          ],
        },
        422,
      ),
    );
    vi.stubGlobal('fetch', fetchMock);

    try {
      await apiRequest('/repositories/analyze', { method: 'POST', body: { url: '' } });
      expect.unreachable('Expected apiRequest to throw');
    } catch (error) {
      expect(error).toBeInstanceOf(ApiClientError);
      const apiError = error as ApiClientError;
      expect(apiError.status).toBe(422);
      expect(apiError.errorCode).toBe('validation_error');
      expect(apiError.detail).toContain('url: String should have at least 1 character');
    }
  });

  it('maps network errors and request timeouts cleanly', async () => {
    const networkMock = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
    vi.stubGlobal('fetch', networkMock);

    await expect(apiRequest('/health')).rejects.toMatchObject({
      errorCode: 'network_error',
      isNetworkError: true,
    });

    vi.useFakeTimers();
    const pendingMock = vi.fn((_url: string, init?: RequestInit) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          reject(new DOMException('The operation was aborted.', 'AbortError'));
        });
      });
    });
    vi.stubGlobal('fetch', pendingMock);

    const requestPromise = apiRequest('/health', { timeoutMs: 25 });
    const captured = expect(requestPromise).rejects.toMatchObject({
      errorCode: 'request_timeout',
      isTimeout: true,
    });
    await vi.advanceTimersByTimeAsync(50);
    await captured;
  });
});
