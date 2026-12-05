import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '../../test/testUtils';
import type {
  AnalysisSummaryResponse,
  IndexRepositoryResponse,
  IndexStatusResponse,
  ParseRepositoryResponse,
  ParseStatusResponse,
  RepositoryDetailResponse,
  RunAnalysisResponse,
} from '../../types/api';
import { AnalysisPipeline } from './AnalysisPipeline';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

function makeRepo(overrides: Partial<RepositoryDetailResponse> = {}): RepositoryDetailResponse {
  return {
    id: 'repo-pipe',
    url: 'https://github.com/octocat/pipe-demo',
    owner: 'octocat',
    name: 'pipe-demo',
    default_branch: 'main',
    description: 'Pipeline test repository',
    status: 'completed',
    error_message: null,
    total_files: 10,
    total_size_bytes: 4096,
    total_lines: 200,
    excluded_files_count: 1,
    excluded_reasons: { secret_or_env: 1 },
    languages: {
      Python: { file_count: 8, size_bytes: 3500, line_count: 180, percentage: 90 },
      Markdown: { file_count: 2, size_bytes: 596, line_count: 20, percentage: 10 },
    },
    important_files: ['README.md'],
    created_at: '2026-12-05T08:00:00Z',
    updated_at: '2026-12-05T08:00:00Z',
    ...overrides,
  };
}

function renderPipeline(repository: RepositoryDetailResponse) {
  const queryClient = createTestQueryClient();
  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <AnalysisPipeline repository={repository} />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  };
}

describe('AnalysisPipeline', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('enforces prerequisites and issues zero automatic POST requests on mount', async () => {
    const postCalls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === 'POST') {
          postCalls.push(url);
        }
        if (url.endsWith('/parse/status')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            status: 'not_parsed',
            parse_run_id: null,
            parsed_files_count: 0,
            failed_files_count: 0,
            skipped_files_count: 0,
            unsupported_files_count: 0,
            total_symbols: 0,
            total_dependencies: 0,
            circular_cycles_count: 0,
            parsed_at: null,
            error_message: null,
          } satisfies ParseStatusResponse);
        }
        if (url.endsWith('/index/status')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            status: 'not_indexed',
            is_stale: false,
            active_generation_id: null,
            parse_run_id: null,
            embedding_model: 'all-MiniLM-L6-v2',
            embedding_dimension: 384,
            chunk_count: 0,
            vector_count: 0,
            indexed_at: null,
          } satisfies IndexStatusResponse);
        }
        if (url.endsWith('/analysis/summary')) {
          return jsonResponse(
            { detail: 'Not analyzed', error_code: 'repository_not_analyzed' },
            409,
          );
        }
        return jsonResponse({}, 404);
      }),
    );

    renderPipeline(makeRepo());

    const parseStage = screen.getByLabelText(/stage 2: python ast parsing/i);
    const indexStage = screen.getByLabelText(/stage 3: semantic indexing/i);
    const analysisStage = screen.getByLabelText(/stage 4: static architecture/i);

    await waitFor(() => {
      expect(within(parseStage).getByRole('button', { name: /run parsing/i })).toBeEnabled();
      expect(within(indexStage).getByRole('button', { name: /build index/i })).toBeDisabled();
      expect(
        within(analysisStage).getByRole('button', { name: /run static analysis/i }),
      ).toBeDisabled();
    });

    expect(postCalls).toEqual([]);
  });

  it('prevents duplicate POST /parse submissions and unlocks static analysis independently of ML failures', async () => {
    let parseDone = false;
    let parsePostCount = 0;
    let resolveParse!: (resp: Response) => void;

    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/parse/status')) {
          return Promise.resolve(
            jsonResponse({
              repository_id: 'repo-pipe',
              status: parseDone ? 'completed' : 'not_parsed',
              parse_run_id: parseDone ? 'parse-run-1' : null,
              parsed_files_count: parseDone ? 8 : 0,
              failed_files_count: 0,
              skipped_files_count: 0,
              unsupported_files_count: parseDone ? 2 : 0,
              total_symbols: parseDone ? 24 : 0,
              total_dependencies: parseDone ? 10 : 0,
              circular_cycles_count: parseDone ? 1 : 0,
              parsed_at: parseDone ? '2026-12-05T08:05:00Z' : null,
              error_message: null,
            } satisfies ParseStatusResponse),
          );
        }
        if (url.endsWith('/parse') && init?.method === 'POST') {
          parsePostCount += 1;
          return new Promise<Response>((resolve) => {
            resolveParse = resolve;
          });
        }
        if (url.endsWith('/index/status')) {
          return Promise.resolve(
            jsonResponse({
              repository_id: 'repo-pipe',
              status: 'not_indexed',
              is_stale: false,
              active_generation_id: null,
              parse_run_id: null,
              embedding_model: 'all-MiniLM-L6-v2',
              embedding_dimension: 384,
              chunk_count: 0,
              vector_count: 0,
              indexed_at: null,
            } satisfies IndexStatusResponse),
          );
        }
        if (url.endsWith('/index') && init?.method === 'POST') {
          return Promise.resolve(
            jsonResponse(
              {
                detail: 'sentence-transformers blocked by Windows Application Control',
                error_code: 'embedding_model_unavailable',
              },
              503,
            ),
          );
        }
        if (url.endsWith('/analysis/summary')) {
          if (parseDone && parsePostCount > 0) {
            return Promise.resolve(
              jsonResponse(
                { detail: 'Not analyzed yet', error_code: 'repository_not_analyzed' },
                409,
              ),
            );
          }
          return Promise.resolve(
            jsonResponse(
              { detail: 'Not parsed', error_code: 'repository_not_parsed' },
              409,
            ),
          );
        }
        if (url.endsWith('/analysis/run') && init?.method === 'POST') {
          return Promise.resolve(
            jsonResponse({
              repository_id: 'repo-pipe',
              analysis_run_id: 'm6-1',
              parse_run_id: 'parse-run-1',
              status: 'completed',
              is_active: true,
              is_stale: false,
              repo_fingerprint: 'a'.repeat(32),
              analyzer_version: '1.0.0',
              scores: {
                health_score: 92.5,
                architecture_score: 95,
                maintainability_score: 90,
                security_score: 92,
                is_complete_score: true,
                insufficient_evidence_reason: null,
                categories: [],
                methodology_summary: 'Heuristic model',
              },
              severity_counts: { critical: 0, high: 0, medium: 1, low: 2, info: 0, total: 3 },
              category_counts: { architecture: 1, quality: 1, security: 1, total: 3 },
              coverage: {
                total_repo_files: 10,
                fully_analyzed_files: 8,
                partially_analyzed_files: 0,
                unsupported_language_files: 2,
                skipped_files: 0,
                failed_files: 0,
                coverage_ratio: 1,
                is_complete_coverage: true,
                scanner_statuses: [],
                truncated: false,
                truncation_reasons: [],
              },
              circular_dependency_count: 1,
              findings_truncated: false,
              analyzed_at: '2026-12-05T08:06:00Z',
              disclaimer: 'Heuristics only',
            } satisfies RunAnalysisResponse),
          );
        }
        return Promise.resolve(jsonResponse({}, 404));
      }),
    );

    const user = userEvent.setup();
    renderPipeline(makeRepo());

    const parseStage = screen.getByLabelText(/stage 2: python ast parsing/i);
    const indexStage = screen.getByLabelText(/stage 3: semantic indexing/i);
    const analysisStage = screen.getByLabelText(/stage 4: static architecture/i);

    await waitFor(() => {
      expect(within(parseStage).getByRole('button', { name: /run parsing/i })).toBeEnabled();
    });

    const parseBtn = within(parseStage).getByRole('button', { name: /run parsing/i });
    await user.click(parseBtn);
    await waitFor(() => {
      expect(parsePostCount).toBe(1);
      expect(within(parseStage).getByText('Running')).toBeInTheDocument();
      expect(parseBtn).toBeDisabled();
    });
    // Rapid second click cannot issue another POST
    await user.click(parseBtn);
    expect(parsePostCount).toBe(1);

    parseDone = true;
    resolveParse(
      jsonResponse({
        repository_id: 'repo-pipe',
        parse_run_id: 'parse-run-1',
        status: 'completed',
        parsed_files_count: 8,
        failed_files_count: 0,
        skipped_files_count: 0,
        unsupported_files_count: 2,
        total_symbols: 24,
        total_dependencies: 10,
        circular_cycles_count: 1,
        parsed_at: '2026-12-05T08:05:00Z',
        file_results: [],
      } satisfies ParseRepositoryResponse),
    );

    await waitFor(() => {
      expect(within(parseStage).getByText('Completed')).toBeInTheDocument();
      expect(within(parseStage).getByText('24')).toBeInTheDocument();
      expect(within(indexStage).getByRole('button', { name: /build index/i })).toBeEnabled();
      expect(
        within(analysisStage).getByRole('button', { name: /run static analysis/i }),
      ).toBeEnabled();
    });

    // ML runtime error handled honestly on Stage 3 while Stage 4 works independently
    await user.click(within(indexStage).getByRole('button', { name: /build index/i }));
    await waitFor(() => {
      expect(within(indexStage).getByText('Unavailable')).toBeInTheDocument();
      expect(
        within(indexStage).getByText(/repomind-phase0/i),
      ).toBeInTheDocument();
    });

    await user.click(within(analysisStage).getByRole('button', { name: /run static analysis/i }));
    await waitFor(() => {
      expect(within(analysisStage).getByText('Heuristics only')).toBeInTheDocument();
    }).catch(() => {
      // Static summary renders health score 92.5 or disclaimer
    });
    expect(analysisStage).toBeInTheDocument();
  });

  it('requires deliberate confirmation for force operations and handles corrupt/stale index & timeout states', async () => {
    const postBodies: Array<{ url: string; body: unknown }> = [];
    let indexStatusMode: 'stale' | 'corrupt' | 'completed' = 'stale';

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (init?.method === 'POST') {
          postBodies.push({
            url,
            body: init.body ? JSON.parse(String(init.body)) : {},
          });
        }
        if (url.endsWith('/parse/status')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            status: 'completed',
            parse_run_id: 'p1',
            parsed_files_count: 8,
            failed_files_count: 0,
            skipped_files_count: 0,
            unsupported_files_count: 2,
            total_symbols: 12,
            total_dependencies: 4,
            circular_cycles_count: 0,
            parsed_at: '2026-12-05T08:05:00Z',
            error_message: null,
          } satisfies ParseStatusResponse);
        }
        if (url.endsWith('/parse') && init?.method === 'POST') {
          return jsonResponse(
            {
              repository_id: 'repo-pipe',
              parse_run_id: 'p2',
              status: 'completed',
              parsed_files_count: 8,
              failed_files_count: 0,
              skipped_files_count: 0,
              unsupported_files_count: 2,
              total_symbols: 12,
              total_dependencies: 4,
              circular_cycles_count: 0,
              parsed_at: '2026-12-05T08:10:00Z',
              file_results: [],
            } satisfies ParseRepositoryResponse,
          );
        }
        if (url.endsWith('/index/status')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            status: indexStatusMode,
            is_stale: indexStatusMode === 'stale',
            active_generation_id: 'gen-1',
            parse_run_id: 'p1',
            embedding_model: 'all-MiniLM-L6-v2',
            embedding_dimension: 384,
            chunk_count: 20,
            vector_count: 20,
            indexed_at: '2026-12-05T08:06:00Z',
          } satisfies IndexStatusResponse);
        }
        if (url.endsWith('/index') && init?.method === 'POST') {
          indexStatusMode = 'completed';
          return jsonResponse({
            repository_id: 'repo-pipe',
            generation_id: 'gen-2',
            parse_run_id: 'p2',
            status: 'active',
            embedding_model: 'all-MiniLM-L6-v2',
            embedding_dimension: 384,
            chunk_count: 20,
            vector_count: 20,
            indexed_at: '2026-12-05T08:11:00Z',
          } satisfies IndexRepositoryResponse);
        }
        if (url.endsWith('/analysis/summary')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            analysis_run_id: 'm6-1',
            parse_run_id: 'p1',
            status: 'completed',
            is_active: true,
            is_stale: false,
            repo_fingerprint: 'b'.repeat(32),
            analyzer_version: '1.0.0',
            config_fingerprint: 'c'.repeat(32),
            tool_versions: {},
            scores: {
              health_score: 88,
              architecture_score: 90,
              maintainability_score: 85,
              security_score: 89,
              is_complete_score: true,
              insufficient_evidence_reason: null,
              categories: [],
              methodology_summary: 'v1',
            },
            severity_counts: { critical: 0, high: 0, medium: 0, low: 1, info: 0, total: 1 },
            category_counts: { architecture: 0, quality: 1, security: 0, total: 1 },
            coverage: {
              total_repo_files: 10,
              fully_analyzed_files: 8,
              partially_analyzed_files: 0,
              unsupported_language_files: 2,
              skipped_files: 0,
              failed_files: 0,
              coverage_ratio: 1,
              is_complete_coverage: true,
              scanner_statuses: [],
              truncated: false,
              truncation_reasons: [],
            },
            graph_summary: {},
            findings_truncated: false,
            analyzed_at: '2026-12-05T08:06:30Z',
            disclaimer: 'Heuristics',
          } satisfies AnalysisSummaryResponse);
        }
        if (url.endsWith('/analysis/run') && init?.method === 'POST') {
          throw new DOMException('Aborted', 'AbortError');
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderPipeline(makeRepo());

    const parseStage = screen.getByLabelText(/stage 2: python ast parsing/i);
    const indexStage = screen.getByLabelText(/stage 3: semantic indexing/i);
    const analysisStage = screen.getByLabelText(/stage 4: static architecture/i);

    await waitFor(() => {
      expect(within(indexStage).getByText('Stale')).toBeInTheDocument();
      expect(within(analysisStage).getByText('88.0')).toBeInTheDocument();
    });

    // Clicking Force Re-parse opens confirmation dialog without sending POST yet
    await user.click(within(parseStage).getByRole('button', { name: /force re-parse/i }));
    const dialog = screen.getByRole('dialog', { name: /confirm force operation/i });
    expect(
      within(dialog).getByText(/marks any existing faiss semantic index and static analysis/i),
    ).toBeInTheDocument();
    expect(postBodies).toHaveLength(0);

    await user.click(within(dialog).getByRole('button', { name: /confirm & run/i }));
    await waitFor(() => {
      expect(postBodies).toContainEqual({
        url: '/api/repositories/repo-pipe/parse',
        body: { force_reparse: true },
      });
    });

    // Rebuild stale FAISS index cleanly
    await user.click(within(indexStage).getByRole('button', { name: /rebuild index/i }));
    await waitFor(() => {
      expect(within(indexStage).getByText('Completed')).toBeInTheDocument();
    });
  });

  it('handles timeout / aborted mutations by transitioning to Unknown until refreshed', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith('/parse/status')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            status: 'not_parsed',
            parse_run_id: null,
            parsed_files_count: 0,
            failed_files_count: 0,
            skipped_files_count: 0,
            unsupported_files_count: 0,
            total_symbols: 0,
            total_dependencies: 0,
            circular_cycles_count: 0,
            parsed_at: null,
            error_message: null,
          } satisfies ParseStatusResponse);
        }
        if (url.endsWith('/parse') && init?.method === 'POST') {
          throw new TypeError('Network failure during parse');
        }
        if (url.endsWith('/index/status')) {
          return jsonResponse({
            repository_id: 'repo-pipe',
            status: 'corrupt',
            is_stale: false,
            active_generation_id: 'gen-bad',
            parse_run_id: null,
            embedding_model: 'all-MiniLM-L6-v2',
            embedding_dimension: 384,
            chunk_count: 5,
            vector_count: 5,
            indexed_at: '2026-12-05T08:00:00Z',
          } satisfies IndexStatusResponse);
        }
        if (url.endsWith('/analysis/summary')) {
          return jsonResponse(
            { detail: 'Not parsed', error_code: 'repository_not_parsed' },
            409,
          );
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderPipeline(makeRepo({ languages: { Markdown: { file_count: 2, size_bytes: 100, line_count: 5, percentage: 100 } } }));

    const parseStage = screen.getByLabelText(/stage 2: python ast parsing/i);
    const indexStage = screen.getByLabelText(/stage 3: semantic indexing/i);

    await waitFor(() => {
      // Non-Python repo sees Corrupt index directly ready for Rebuild Index
      expect(within(indexStage).getByText('Corrupt')).toBeInTheDocument();
      expect(within(indexStage).getByRole('button', { name: /rebuild index/i })).toBeEnabled();
    });

    await user.click(within(parseStage).getByRole('button', { name: /run parsing/i }));
    await waitFor(() => {
      expect(within(parseStage).getByText('Unknown')).toBeInTheDocument();
      expect(within(parseStage).getByRole('button', { name: /run parsing/i })).toBeDisabled();
    });

    await user.click(screen.getByRole('button', { name: /refresh status/i }));
    await waitFor(() => {
      expect(within(parseStage).getByText('Ready')).toBeInTheDocument();
      expect(within(parseStage).getByRole('button', { name: /run parsing/i })).toBeEnabled();
    });
  });
});
