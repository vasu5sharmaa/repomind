import { fireEvent, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiClientError } from '../api/client';
import * as repositoriesApi from '../api/repositories';
import {
  buildExplorerTarget,
  formatSearchCitation,
  validateSearchDraft,
} from '../lib/searchUtils';
import {
  normalizeSemanticSearchParams,
  repositoryQueryKeys,
} from '../hooks/useRepositoryQueries';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  HealthResponse,
  IndexStatusResponse,
  RepositoryDetailResponse,
  SemanticSearchResponse,
} from '../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.14.4',
  timestamp: '2026-12-05T12:00:00Z',
};

function makeRepo(id: string, name: string): RepositoryDetailResponse {
  return {
    id,
    url: `https://github.com/octocat/${name}`,
    owner: 'octocat',
    name,
    default_branch: 'main',
    description: `${name} repository`,
    status: 'completed',
    error_message: null,
    total_files: 12,
    total_size_bytes: 18_400,
    total_lines: 620,
    excluded_files_count: 1,
    excluded_reasons: { secret_pattern: 1 },
    languages: {
      Python: { file_count: 8, size_bytes: 14_000, line_count: 480, percentage: 76.1 },
      TypeScript: { file_count: 4, size_bytes: 4_400, line_count: 140, percentage: 23.9 },
    },
    important_files: ['README.md'],
    created_at: '2026-12-05T12:00:00Z',
    updated_at: '2026-12-05T12:00:00Z',
  };
}

function makeIndexStatus(
  repoId: string,
  overrides: Partial<IndexStatusResponse> = {},
): IndexStatusResponse {
  return {
    repository_id: repoId,
    status: 'completed',
    is_stale: false,
    active_generation_id: `gen-${repoId}-001`,
    parse_run_id: `parse-${repoId}-001`,
    embedding_model: 'sentence-transformers/all-MiniLM-L6-v2',
    embedding_dimension: 384,
    chunk_count: 120,
    vector_count: 120,
    indexed_at: '2026-12-05T12:01:00Z',
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('Search helpers, SearchPage readiness, validation, and isolation', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates search draft bounds and builds repository-scoped cache keys & Explorer URLs', () => {
    const emptyCheck = validateSearchDraft({
      query: '   ',
      topKInput: '10',
      filePathPrefix: '',
      language: '',
      symbolType: '',
    });
    expect(emptyCheck.valid).toBe(false);

    const longQueryCheck = validateSearchDraft({
      query: 'a'.repeat(1001),
      topKInput: '10',
      filePathPrefix: '',
      language: '',
      symbolType: '',
    });
    expect(longQueryCheck.valid).toBe(false);

    const badTopK = validateSearchDraft({
      query: 'verify token',
      topKInput: '51',
      filePathPrefix: '',
      language: '',
      symbolType: '',
    });
    expect(badTopK.valid).toBe(false);

    const unsafePrefix = validateSearchDraft({
      query: 'verify token',
      topKInput: '10',
      filePathPrefix: '../secret',
      language: '',
      symbolType: '',
    });
    expect(unsafePrefix.valid).toBe(false);

    const keyA = repositoryQueryKeys.search(
      'repo-a',
      normalizeSemanticSearchParams({ query: '  auth  ', top_k: 5, language: 'Python' }),
    );
    const keyB = repositoryQueryKeys.search(
      'repo-b',
      normalizeSemanticSearchParams({ query: 'auth', top_k: 5, language: 'Python' }),
    );
    const keyDiffFilter = repositoryQueryKeys.search(
      'repo-a',
      normalizeSemanticSearchParams({ query: 'auth', top_k: 5, language: 'TypeScript' }),
    );
    expect(keyA).not.toEqual(keyB);
    expect(keyA).not.toEqual(keyDiffFilter);

    const unicodeExplorerUrl = buildExplorerTarget(
      'repo-a',
      'docs/my notes/café file.py',
      42,
    );
    expect(unicodeExplorerUrl).toBe(
      '/repos/repo-a/explorer?file=docs%2Fmy+notes%2Fcaf%C3%A9+file.py&line=42',
    );

    expect(
      formatSearchCitation({
        vector_id: 1,
        score: 0.91,
        file_path: 'src/signer.py',
        language: 'Python',
        symbol_name: 'Signer.sign',
        symbol_type: 'method',
        start_line: 10,
        end_line: 25,
        snippet: 'def sign(): pass',
      }),
    ).toBe('src/signer.py:L10-L25 (Signer.sign)');
  });

  it('renders global /search guidance and allows direct navigation by repository ID', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-jump')) {
          return jsonResponse(makeRepo('repo-jump', 'jump-repo'));
        }
        if (url.endsWith('/repositories/repo-jump/index/status')) {
          return jsonResponse(makeIndexStatus('repo-jump'));
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/search');

    expect(await screen.findByRole('heading', { name: 'Semantic Code Search' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /go to repository overview/i })).toHaveAttribute(
      'href',
      '/',
    );

    await user.type(screen.getByLabelText('Repository ID'), 'repo-jump');
    await user.click(screen.getByRole('button', { name: 'Open Search' }));

    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });
  });

  it(
    'never issues automatic POST /search on mount, validates inputs, prevents duplicate submit, and renders safe snippets & links',
    { timeout: 15_000 },
    async () => {
    const searchRequests: Array<{ url: string; body: unknown }> = [];
    const deferred: { resolve?: (res: Response) => void } = {};

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
      if (url.endsWith('/repositories/repo-alpha')) {
        return jsonResponse(makeRepo('repo-alpha', 'alpha'));
      }
      if (url.endsWith('/repositories/repo-alpha/index/status')) {
        return jsonResponse(makeIndexStatus('repo-alpha'));
      }
      if (url.endsWith('/repositories/repo-alpha/search')) {
        expect(init?.method).toBe('POST');
        searchRequests.push({
          url,
          body: init?.body ? JSON.parse(String(init.body)) : null,
        });
        return new Promise<Response>((resolve) => {
          deferred.resolve = resolve;
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    const writeTextMock = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue(undefined);
    renderAppAtRoute('/repos/repo-alpha/search');

    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });

    // Zero POST requests emitted automatically on page load
    expect(searchRequests).toHaveLength(0);

    // Blank submission blocked locally without network call
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    expect(screen.getByText(/enter a non-empty/i)).toBeInTheDocument();
    expect(searchRequests).toHaveLength(0);

    // Top-k out of range blocked locally
    const topKInput = screen.getByLabelText(/max results \(top_k\)/i);
    await user.clear(topKInput);
    await user.type(topKInput, '51');
    await user.type(screen.getByLabelText('Semantic query'), 'signatures');
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    expect(screen.getByText(/top-k must be between 1 and 50/i)).toBeInTheDocument();
    expect(searchRequests).toHaveLength(0);

    // Fix top_k and apply filters, then test Enter submit + duplicate prevention
    await user.clear(topKInput);
    await user.type(topKInput, '15');
    await user.selectOptions(screen.getByLabelText('Language'), 'Python');
    await user.selectOptions(screen.getByLabelText('Symbol type'), 'method');
    await user.type(screen.getByLabelText('File path prefix'), 'src/');

    const queryInput = screen.getByLabelText('Semantic query');
    await user.type(queryInput, '{Enter}');

    // Rapid second submit while first is pending must not send a second POST
    fireEvent.submit(screen.getByRole('search', { name: 'Semantic code search' }));

    await waitFor(() => {
      expect(searchRequests).toHaveLength(1);
    });
    expect(searchRequests[0].body).toEqual({
      query: 'signatures',
      top_k: 15,
      file_path_prefix: 'src/',
      language: 'Python',
      symbol_type: 'method',
    });
    expect(screen.getByRole('status', { name: 'Searching code semantics' })).toBeInTheDocument();

    const payload: SemanticSearchResponse = {
      repository_id: 'repo-alpha',
      generation_id: 'gen-repo-alpha-001',
      query: 'signatures',
      top_k: 15,
      total_results: 1,
      results: [
        {
          vector_id: 7,
          score: 0.912345,
          file_path: 'src/with spaces/café signer.py',
          language: 'Python',
          symbol_name: 'Signer.unsign',
          symbol_type: 'method',
          start_line: 34,
          end_line: 36,
          snippet:
            'const xss = "<script>window.__xss=true;</script><img src=x onerror=alert(1)>";\nreturn xss',
        },
      ],
    };
    deferred.resolve?.(jsonResponse(payload));

    await waitFor(() => {
      expect(screen.getByText('Signer.unsign')).toBeInTheDocument();
    });

    // Malicious-looking snippet rendered strictly as inert text nodes (no script/img tags)
    const resultsRegion = screen.getByLabelText('Semantic search results');
    expect(resultsRegion.querySelector('script')).toBeNull();
    expect(resultsRegion.querySelector('img')).toBeNull();
    expect(screen.getByText(/window\.__xss=true/)).toBeInTheDocument();

    // Open in Explorer preserves spaces & Unicode and start line
    const openLink = screen.getByRole('link', { name: /open in explorer/i });
    expect(openLink).toHaveAttribute(
      'href',
      '/repos/repo-alpha/explorer?file=src%2Fwith+spaces%2Fcaf%C3%A9+signer.py&line=34',
    );

    // Copy path and copy citation buttons
    await user.click(screen.getByRole('button', { name: /copy path src\/with spaces\/café signer\.py/i }));
    expect(writeTextMock).toHaveBeenCalledWith('src/with spaces/café signer.py');

    await user.click(screen.getByRole('button', { name: /copy citation/i }));
    expect(writeTextMock).toHaveBeenCalledWith(
      'src/with spaces/café signer.py:L34-L36 (Signer.unsign)',
    );

    // Temporarily editing draft preserves results while showing submitted vs draft indicator
    await user.type(queryInput, ' updated');
    expect(screen.getByText(/showing 1 result/i)).toBeInTheDocument();
    expect(screen.getByText(/draft modified — submit to search updated inputs/i)).toBeInTheDocument();
  });

  it('renders readiness states accurately: not_indexed, building, stale, corrupt', async () => {
    let mode: IndexStatusResponse['status'] = 'not_indexed';
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-state')) {
          return jsonResponse(makeRepo('repo-state', 'stateful'));
        }
        if (url.endsWith('/repositories/repo-state/index/status')) {
          return jsonResponse(
            makeIndexStatus('repo-state', {
              status: mode,
              is_stale: mode === 'stale',
              active_generation_id: mode === 'not_indexed' ? null : 'gen-1',
            }),
          );
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-state/search');

    await waitFor(() => {
      expect(screen.getByText(/repository has not been semantically indexed yet/i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Search Code' })).toBeDisabled();

    mode = 'building';
    await user.click(screen.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => {
      expect(screen.getByText(/faiss semantic index is currently building/i)).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Search Code' })).toBeDisabled();

    mode = 'stale';
    await user.click(screen.getByRole('button', { name: 'Refresh status' }));
    await waitFor(() => {
      expect(screen.getByText(/semantic index is stale and requires rebuilding/i)).toBeInTheDocument();
    });

    mode = 'corrupt';
    renderAppAtRoute('/repos/repo-state/search');
    await waitFor(() => {
      expect(screen.getByText(/faiss index integrity verification failed/i)).toBeInTheDocument();
    });
  });

  it(
    'handles empty search results, 503 ML unavailability, timeout unknown completion, 409 conflicts, and repository cache isolation',
    { timeout: 15_000 },
    async () => {
    let scenario: 'empty' | 'ml_503' | 'timeout' | 'conflict_409' | 'success_b' = 'empty';

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-one')) {
          return jsonResponse(makeRepo('repo-one', 'one'));
        }
        if (url.endsWith('/repositories/repo-two')) {
          return jsonResponse(makeRepo('repo-two', 'two'));
        }
        if (url.endsWith('/repositories/missing-repo')) {
          return jsonResponse(
            { detail: 'Repository missing-repo was not found.', error_code: 'repository_not_found' },
            404,
          );
        }
        if (url.endsWith('/repositories/repo-one/index/status')) {
          return jsonResponse(makeIndexStatus('repo-one'));
        }
        if (url.endsWith('/repositories/repo-two/index/status')) {
          return jsonResponse(makeIndexStatus('repo-two'));
        }
        if (url.endsWith('/repositories/repo-one/search')) {
          if (scenario === 'empty') {
            return jsonResponse({
              repository_id: 'repo-one',
              generation_id: 'gen-repo-one-001',
              query: 'nothing matched',
              top_k: 10,
              total_results: 0,
              results: [],
            } satisfies SemanticSearchResponse);
          }
          if (scenario === 'ml_503') {
            return jsonResponse(
              {
                detail: 'Embedding model unavailable on Windows runtime.',
                error_code: 'embedding_model_unavailable',
              },
              503,
            );
          }
          if (scenario === 'conflict_409') {
            return jsonResponse(
              {
                detail: 'Index is stale.',
                error_code: 'index_stale',
              },
              409,
            );
          }
          if (scenario === 'timeout') {
            const abortErr = new Error('Timed out');
            abortErr.name = 'AbortError';
            throw abortErr;
          }
        }
        if (url.endsWith('/repositories/repo-two/search')) {
          return jsonResponse({
            repository_id: 'repo-two',
            generation_id: 'gen-repo-two-001',
            query: 'repo two query',
            top_k: 10,
            total_results: 1,
            results: [
              {
                vector_id: 99,
                score: 0.88,
                file_path: 'two.py',
                language: 'Python',
                symbol_name: 'repo_two_fn',
                symbol_type: 'function',
                start_line: 1,
                end_line: 3,
                snippet: 'def repo_two_fn():\n    return 2',
              },
            ],
          } satisfies SemanticSearchResponse);
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-one/search');

    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });

    // Empty search result
    const queryBox = screen.getByLabelText('Semantic query');
    await user.type(queryBox, 'nothing matched');
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    await waitFor(() => {
      expect(screen.getByText(/no matching code chunks found/i)).toBeInTheDocument();
    });

    // 503 ML runtime guidance
    scenario = 'ml_503';
    await user.clear(queryBox);
    await user.type(queryBox, 'run ml check');
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    await waitFor(() => {
      expect(screen.getByText(/local cpu ml runtime unavailable/i)).toBeInTheDocument();
      expect(screen.getByText(/repomind-phase0/i)).toBeInTheDocument();
    });

    // 409 conflict
    scenario = 'conflict_409';
    await user.clear(queryBox);
    await user.type(queryBox, 'stale check');
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    await waitFor(() => {
      expect(screen.getByText(/semantic search blocked by index state/i)).toBeInTheDocument();
    });

    // 422 backend validation error
    const searchSpy = vi.spyOn(repositoriesApi, 'searchRepository');
    searchSpy.mockRejectedValueOnce(
      new ApiClientError({
        status: 422,
        errorCode: 'validation_error',
        detail: 'query: ensure this value has at most 1000 characters',
      }),
    );
    await user.clear(queryBox);
    await user.type(queryBox, 'backend 422 check');
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    await waitFor(() => {
      expect(screen.getByText('Search validation failed')).toBeInTheDocument();
    });

    // Request timeout -> completion unknown banner + actionable retry button
    searchSpy.mockRejectedValueOnce(
      new ApiClientError({
        status: 0,
        errorCode: 'request_timeout',
        detail: 'Request timed out after 30000ms.',
        isTimeout: true,
      }),
    );
    await user.clear(queryBox);
    await user.type(queryBox, 'slow query');
    await user.click(screen.getByRole('button', { name: 'Search Code' }));
    await waitFor(() => {
      expect(
        screen.getByText(/search request timed out — completion unknown/i),
      ).toBeInTheDocument();
    });

    // Retry from timeout succeeds cleanly
    searchSpy.mockResolvedValueOnce({
      repository_id: 'repo-one',
      generation_id: 'gen-repo-one-001',
      query: 'slow query',
      top_k: 10,
      total_results: 1,
      results: [
        {
          vector_id: 11,
          score: 0.77,
          file_path: 'recovered.py',
          language: 'Python',
          symbol_name: 'recovered_fn',
          symbol_type: 'function',
          start_line: 4,
          end_line: 8,
          snippet: 'def recovered_fn():\n    return True',
        },
      ],
    });
    await user.click(screen.getByRole('button', { name: 'Retry Search' }));
    await waitFor(() => {
      expect(screen.getAllByText('recovered_fn').length).toBeGreaterThanOrEqual(1);
    });
    searchSpy.mockRestore();

    // Switch to repo-two and confirm zero repo-one leakage
    const secondView = renderAppAtRoute('/repos/repo-two/search');
    await waitFor(() => {
      expect(secondView.container.textContent).toContain('octocat/two');
    });
    expect(secondView.container.textContent).not.toContain('recovered_fn');

    // Unknown 404 repository
    const missingView = renderAppAtRoute('/repos/missing-repo/search');
    await waitFor(() => {
      expect(missingView.container.textContent).toContain('Could not load repository for search');
    });
  });

  it('hides results and warns explicitly when active index generation changes', async () => {
    let currentGen = 'gen-alpha-1';

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-gen')) {
          return jsonResponse(makeRepo('repo-gen', 'gen-repo'));
        }
        if (url.endsWith('/repositories/repo-gen/index/status')) {
          return jsonResponse(
            makeIndexStatus('repo-gen', { active_generation_id: currentGen }),
          );
        }
        if (url.endsWith('/repositories/repo-gen/search')) {
          return jsonResponse({
            repository_id: 'repo-gen',
            generation_id: currentGen,
            query: 'signer',
            top_k: 10,
            total_results: 1,
            results: [
              {
                vector_id: 1,
                score: 0.88,
                file_path: 'src/old.py',
                language: 'Python',
                symbol_name: currentGen === 'gen-alpha-1' ? 'OldSymbol' : 'NewSymbol',
                symbol_type: 'function',
                start_line: 2,
                end_line: 6,
                snippet: 'def sym(): pass',
              },
            ],
          } satisfies SemanticSearchResponse);
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-gen/search');

    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });

    await user.type(screen.getByLabelText('Semantic query'), 'signer{Enter}');
    await waitFor(() => {
      expect(screen.getByText('OldSymbol')).toBeInTheDocument();
    });

    // Rebuild produces a new active generation; refreshing status hides old-generation hits
    currentGen = 'gen-alpha-2';
    await user.click(screen.getByRole('button', { name: 'Refresh status' }));

    await waitFor(() => {
      expect(
        screen.getByText(/active faiss index generation changed — previous search results hidden/i),
      ).toBeInTheDocument();
    });
    expect(screen.queryByText('OldSymbol')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Search Updated Index' }));
    await waitFor(() => {
      expect(screen.getByText('NewSymbol')).toBeInTheDocument();
    });
  });
});
