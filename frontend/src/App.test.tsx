import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Suspense, lazy } from 'react';
import type { ReactNode } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { RouteErrorBoundary } from './components/layout/RouteErrorBoundary';
import { RouteLoadingFallback } from './components/layout/RouteLoadingFallback';
import { createAppQueryClient } from './lib/queryClient';
import { RouteChunkLoadError, isRouteChunkError } from './lib/routeError';
import { OverviewPage } from './pages/OverviewPage';
import { renderAppAtRoute } from './test/testUtils';
import type {
  AnalysisFindingsResponse,
  AnalysisSummaryResponse,
  ArchitectureGraphResponse,
  HealthResponse,
  IndexStatusResponse,
  ParseStatusResponse,
  QaSessionDetailResponse,
  QaSessionListResponse,
  RepositoryDetailResponse,
  RepositoryFileContentResponse,
  RepositoryFilesResponse,
  RepositoryImportsResponse,
  RepositoryStructureResponse,
  RepositorySymbolsResponse,
} from './types/api';

vi.mock('@xyflow/react', async () => {
  const React = await import('react');
  const fitViewMock = vi.fn().mockResolvedValue(true);

  return {
    Position: { Left: 'left', Right: 'right', Top: 'top', Bottom: 'bottom' },
    MarkerType: { ArrowClosed: 'arrowclosed' },
    Handle: ({ type }: { type: string }) =>
      React.createElement('span', { 'data-handle': type }),
    ReactFlowProvider: ({ children }: { children: ReactNode }) =>
      React.createElement('div', { 'data-testid': 'rf-provider' }, children),
    useReactFlow: () => ({ fitView: fitViewMock }),
    Background: () => React.createElement('div', { 'data-testid': 'rf-background' }),
    Controls: () => React.createElement('div', { 'data-testid': 'rf-controls' }),
    MiniMap: () => React.createElement('div', { 'data-testid': 'rf-minimap' }),
    ReactFlow: ({
      nodes = [],
      edges = [],
      children,
    }: {
      nodes?: Array<{ id: string; data: { label?: string } }>;
      edges?: Array<{ id: string }>;
      children?: ReactNode;
    }) =>
      React.createElement(
        'div',
        { 'data-testid': 'mock-react-flow' },
        React.createElement(
          'div',
          { 'data-testid': 'rf-node-count' },
          `${nodes.length} nodes / ${edges.length} edges`,
        ),
        children,
      ),
  };
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind API',
  version: '0.1.0',
  environment: 'test',
  python_version: '3.12.0',
  timestamp: '2026-12-08T12:00:00Z',
};

const MOCK_REPO: RepositoryDetailResponse = {
  id: 'repo-m81',
  url: 'https://github.com/octocat/m81-demo',
  owner: 'octocat',
  name: 'm81-demo',
  default_branch: 'main',
  description: 'M8.1 route splitting verification repository',
  status: 'completed',
  error_message: null,
  total_files: 3,
  total_size_bytes: 1200,
  total_lines: 60,
  excluded_files_count: 0,
  excluded_reasons: {},
  languages: {
    Python: { file_count: 2, size_bytes: 900, line_count: 45, percentage: 75 },
    Markdown: { file_count: 1, size_bytes: 300, line_count: 15, percentage: 25 },
  },
  important_files: ['README.md'],
  created_at: '2026-12-08T11:00:00Z',
  updated_at: '2026-12-08T11:30:00Z',
};

const MOCK_PARSE_STATUS: ParseStatusResponse = {
  repository_id: 'repo-m81',
  status: 'completed',
  parse_run_id: 'parse-m81',
  parsed_files_count: 2,
  failed_files_count: 0,
  skipped_files_count: 0,
  unsupported_files_count: 1,
  total_symbols: 3,
  total_dependencies: 1,
  circular_cycles_count: 0,
  parsed_at: '2026-12-08T11:35:00Z',
  error_message: null,
};

const MOCK_INDEX_STATUS: IndexStatusResponse = {
  repository_id: 'repo-m81',
  status: 'completed',
  is_stale: false,
  active_generation_id: 'gen-m81',
  parse_run_id: 'parse-m81',
  embedding_model: 'all-MiniLM-L6-v2',
  embedding_dimension: 384,
  chunk_count: 4,
  vector_count: 4,
  indexed_at: '2026-12-08T11:40:00Z',
};

const MOCK_COVERAGE = {
  total_repo_files: 3,
  fully_analyzed_files: 2,
  partially_analyzed_files: 0,
  unsupported_language_files: 1,
  skipped_files: 0,
  failed_files: 0,
  coverage_ratio: 1,
  is_complete_coverage: true,
  scanner_statuses: [],
  truncated: false,
  truncation_reasons: [],
};

const MOCK_SUMMARY: AnalysisSummaryResponse = {
  repository_id: 'repo-m81',
  analysis_run_id: 'run-m81',
  parse_run_id: 'parse-m81',
  status: 'completed',
  is_active: true,
  is_stale: false,
  repo_fingerprint: 'fp-m81',
  analyzer_version: 'm6.0',
  config_fingerprint: 'cfg-m81',
  tool_versions: { ast_security: '1.0' },
  scores: {
    health_score: 94.2,
    architecture_score: 96,
    maintainability_score: 93,
    security_score: 94,
    is_complete_score: true,
    insufficient_evidence_reason: null,
    categories: [
      {
        category: 'architecture',
        score: 96,
        weight: 0.35,
        status: 'scored',
        deduction_points: 4,
        factors: ['Zero circular dependency cycles detected'],
        rationale: 'Clean layered internal imports.',
      },
      {
        category: 'maintainability',
        score: 93,
        weight: 0.3,
        status: 'scored',
        deduction_points: 7,
        factors: ['Low average function complexity'],
        rationale: 'Functions stay concise.',
      },
      {
        category: 'security',
        score: 94,
        weight: 0.35,
        status: 'scored',
        deduction_points: 6,
        factors: ['1 low-severity pattern noted'],
        rationale: 'No critical or high findings detected.',
      },
    ],
    methodology_summary: 'Deterministic weighted static analysis score.',
  },
  severity_counts: { critical: 0, high: 0, medium: 0, low: 1, info: 0, total: 1 },
  category_counts: { architecture: 0, quality: 0, security: 1, total: 1 },
  coverage: MOCK_COVERAGE,
  graph_summary: { node_count: 1, edge_count: 0 },
  findings_truncated: false,
  analyzed_at: '2026-12-08T11:45:00Z',
  disclaimer: 'Static heuristic findings require engineering review.',
};

const MOCK_FINDINGS: AnalysisFindingsResponse = {
  repository_id: 'repo-m81',
  analysis_run_id: 'run-m81',
  is_stale: false,
  total: 1,
  limit: 20,
  offset: 0,
  truncated: false,
  severity_counts: { critical: 0, high: 0, medium: 0, low: 1, info: 0, total: 1 },
  items: [
    {
      id: 1,
      rule_id: 'RM-SEC-001',
      source: 'ast_security',
      category: 'security',
      severity: 'low',
      confidence: 'medium',
      file_path: 'src/app.py',
      line_start: 2,
      line_end: 2,
      symbol_name: 'run_app',
      title: 'Example static finding',
      description: 'Low severity demonstration finding.',
      remediation: 'Validate configuration values explicitly.',
      evidence: {
        snippet: 'return True',
        redacted: false,
        context_tags: ['app'],
        metadata: {},
      },
    },
  ],
  disclaimer: 'Static heuristic findings require engineering review.',
};

const MOCK_GRAPH: ArchitectureGraphResponse = {
  repository_id: 'repo-m81',
  parse_run_id: 'parse-m81',
  analysis_run_id: 'run-m81',
  view: 'file',
  focus_path: null,
  nodes: [
    {
      id: 'file:src/app.py',
      type: 'file',
      label: 'src/app.py',
      position: { x: 0, y: 0 },
      data: {
        file_path: 'src/app.py',
        package_name: 'src',
        group_kind: 'python_package',
        language: 'Python',
        symbol_kind: null,
        line_start: 1,
        line_end: 10,
        line_count: 10,
        symbol_count: 1,
        member_count: null,
        in_degree: 0,
        out_degree: 0,
        is_important: false,
        in_cycle: false,
        finding_counts: null,
      },
    },
  ],
  edges: [],
  cycles: [],
  scc_groups: [],
  cycles_truncated: false,
  metrics: {
    full_node_count: 1,
    full_edge_count: 0,
    full_file_count: 1,
    full_package_count: 1,
    isolated_node_count: 1,
    circular_dependency_count: 0,
    scc_group_count: 0,
    returned_node_count: 1,
    returned_edge_count: 0,
  },
  truncated: false,
  truncation_reason: null,
  coverage: MOCK_COVERAGE,
  disclaimer: 'Static AST dependency graph.',
};

const MOCK_FILES: RepositoryFilesResponse = {
  repository_id: 'repo-m81',
  total: 1,
  limit: 200,
  offset: 0,
  files: [
    {
      path: 'src/app.py',
      name: 'app.py',
      extension: '.py',
      language: 'Python',
      size_bytes: 120,
      line_count: 3,
      is_important: false,
      sha256: 'sha-app',
    },
  ],
};

const MOCK_STRUCTURE: RepositoryStructureResponse = {
  repository_id: 'repo-m81',
  name: 'm81-demo',
  total_files: 1,
  total_size_bytes: 120,
  structure: {
    name: 'm81-demo',
    path: '',
    type: 'directory',
    children: [
      {
        name: 'src',
        path: 'src',
        type: 'directory',
        children: [
          {
            name: 'app.py',
            path: 'src/app.py',
            type: 'file',
            language: 'Python',
            size_bytes: 120,
            line_count: 3,
          },
        ],
      },
    ],
  },
};

const MOCK_CONTENT: RepositoryFileContentResponse = {
  repository_id: 'repo-m81',
  file_path: 'src/app.py',
  language: 'Python',
  size_bytes: 40,
  line_count: 3,
  sha256: 'sha-app',
  content: 'def run_app():\n    return True\n',
  truncated: false,
};

const MOCK_SYMBOLS: RepositorySymbolsResponse = {
  repository_id: 'repo-m81',
  total: 1,
  limit: 200,
  offset: 0,
  symbols: [
    {
      file_path: 'src/app.py',
      kind: 'function',
      name: 'run_app',
      qualified_name: 'run_app',
      parent_symbol: null,
      start_line: 1,
      end_line: 2,
      arguments: [],
      decorators: [],
      return_annotation: null,
      docstring: null,
      is_async: false,
    },
  ],
};

const MOCK_IMPORTS: RepositoryImportsResponse = {
  repository_id: 'repo-m81',
  total: 0,
  limit: 200,
  offset: 0,
  imports: [],
};

const MOCK_QA_SESSIONS: QaSessionListResponse = {
  repository_id: 'repo-m81',
  total: 1,
  limit: 20,
  offset: 0,
  sessions: [
    {
      session_id: 'sess-1',
      repository_id: 'repo-m81',
      title: 'How does run_app work?',
      message_count: 2,
      created_at: '2026-12-08T11:50:00Z',
      updated_at: '2026-12-08T11:51:00Z',
    },
  ],
};

const MOCK_QA_SESSION_DETAIL: QaSessionDetailResponse = {
  session_id: 'sess-1',
  repository_id: 'repo-m81',
  title: 'How does run_app work?',
  total_messages: 2,
  limit: 50,
  offset: 0,
  messages: [
    {
      turn_index: 1,
      role: 'user',
      content: 'How does run_app work?',
      answer_mode: null,
      used_llm: false,
      model_name: null,
      generation_id: null,
      citations: [],
      created_at: '2026-12-08T11:50:00Z',
    },
    {
      turn_index: 2,
      role: 'assistant',
      content: 'run_app returns True in src/app.py.',
      answer_mode: 'extractive',
      used_llm: false,
      model_name: null,
      generation_id: 'gen-m81',
      citations: [],
      created_at: '2026-12-08T11:51:00Z',
    },
  ],
  created_at: '2026-12-08T11:50:00Z',
  updated_at: '2026-12-08T11:51:00Z',
};

function createRepositoryFetchMock() {
  const requestedUrls: string[] = [];
  const requestedMethods: string[] = [];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = (init?.method ?? 'GET').toUpperCase();
    requestedUrls.push(url);
    requestedMethods.push(method);

    if (method !== 'GET') {
      throw new Error(`Unexpected ${method} request to ${url}`);
    }

    if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
    if (url.endsWith('/repositories/repo-m81')) return jsonResponse(MOCK_REPO);
    if (url.endsWith('/repositories/repo-m81/parse/status')) {
      return jsonResponse(MOCK_PARSE_STATUS);
    }
    if (url.endsWith('/repositories/repo-m81/index/status')) {
      return jsonResponse(MOCK_INDEX_STATUS);
    }
    if (url.endsWith('/repositories/repo-m81/analysis/summary')) {
      return jsonResponse(MOCK_SUMMARY);
    }
    if (url.includes('/repositories/repo-m81/analysis/findings')) {
      return jsonResponse(MOCK_FINDINGS);
    }
    if (url.includes('/repositories/repo-m81/architecture/graph')) {
      return jsonResponse(MOCK_GRAPH);
    }
    if (url.endsWith('/repositories/repo-m81/structure')) {
      return jsonResponse(MOCK_STRUCTURE);
    }
    if (url.includes('/repositories/repo-m81/files')) {
      return jsonResponse(MOCK_FILES);
    }
    if (url.includes('/repositories/repo-m81/content')) {
      return jsonResponse(MOCK_CONTENT);
    }
    if (url.includes('/repositories/repo-m81/symbols')) {
      return jsonResponse(MOCK_SYMBOLS);
    }
    if (url.includes('/repositories/repo-m81/imports')) {
      return jsonResponse(MOCK_IMPORTS);
    }
    if (url.includes('/repositories/repo-m81/qa/sessions/sess-1')) {
      return jsonResponse(MOCK_QA_SESSION_DETAIL);
    }
    if (url.includes('/repositories/repo-m81/qa/sessions')) {
      return jsonResponse(MOCK_QA_SESSIONS);
    }
    return jsonResponse({}, 404);
  });

  return { fetchMock, requestedUrls, requestedMethods };
}

describe('M8.1 route-level code splitting, loading fallback, and error recovery', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    if (typeof window !== 'undefined') {
      window.history.replaceState(null, '', '/');
    }
  });

  it('renders the eager initial Overview route immediately with zero POST requests', async () => {
    const { fetchMock, requestedMethods } = createRepositoryFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    renderAppAtRoute('/');

    expect(
      screen.getByRole('heading', { name: /repository intelligence workspace/i }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: /loading workspace/i })).not.toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText(/repomind api/i)).toBeInTheDocument();
    });

    expect(requestedMethods.every((method) => method === 'GET')).toBe(true);
  });

  it('renders accessible reduced-motion RouteLoadingFallback without flashing unrelated repo data while a lazy chunk loads', async () => {
    const { fetchMock } = createRepositoryFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    let resolveChunk: ((mod: typeof import('./pages/ArchitecturePage')) => void) | undefined;
    const deferredChunk = new Promise<typeof import('./pages/ArchitecturePage')>((resolve) => {
      resolveChunk = resolve;
    });

    const actualArchitecturePage = await vi.importActual<
      typeof import('./pages/ArchitecturePage')
    >('./pages/ArchitecturePage');

    vi.resetModules();
    vi.doMock('./pages/ArchitecturePage', () => deferredChunk);

    const { renderAppAtRoute: renderSplitApp } = await import('./test/testUtils');
    renderSplitApp('/repos/repo-m81/architecture');

    const status = await screen.findByRole('status', {
      name: /loading architecture graph/i,
    });
    expect(status).toHaveAttribute('aria-live', 'polite');
    expect(status).toHaveAttribute('aria-busy', 'true');
    expect(status.textContent).toContain('Loading Architecture Graph');
    expect(status.textContent).not.toContain('No repository loaded yet');
    expect(status.textContent).not.toContain('pallets/flask');
    expect(status.innerHTML).toContain('motion-reduce:animate-none');

    resolveChunk?.(actualArchitecturePage);

    expect(
      await screen.findByRole('heading', { name: /architecture & dependency graph/i }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('status', { name: /loading architecture graph/i }),
    ).not.toBeInTheDocument();

    vi.doUnmock('./pages/ArchitecturePage');
    vi.resetModules();
  });

  it(
    'loads all lazy routes with deep links, single-mount behavior, and zero auto-POST calls',
    { timeout: 15_000 },
    async () => {
    const { fetchMock, requestedMethods } = createRepositoryFetchMock();
    vi.stubGlobal('fetch', fetchMock);

    // 1. Explorer with file + line deep link
    const explorerView = renderAppAtRoute('/repos/repo-m81/explorer?file=src%2Fapp.py&line=2');
    expect(
      await screen.findByRole('heading', { name: /code explorer/i }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    await waitFor(() => {
      expect(document.querySelector('[data-line-number="2"]')).toHaveAttribute(
        'data-highlighted',
        'true',
      );
    });
    explorerView.unmount();

    // 2. Semantic Search (repo-scoped)
    const searchView = renderAppAtRoute('/repos/repo-m81/search');
    expect(
      await screen.findByRole('heading', { name: 'Semantic Code Search' }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    await waitFor(() => {
      expect(screen.getByText('Index Ready')).toBeInTheDocument();
    });
    searchView.unmount();

    // 3. Repository AI Assistant with session deep link
    const qaView = renderAppAtRoute('/repos/repo-m81/qa?session=sess-1');
    expect(
      await screen.findByRole('heading', { name: 'Repository AI Assistant' }, { timeout: 5000 }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    await waitFor(() => {
      expect(screen.getByText(/run_app returns True in src\/app\.py\./i)).toBeInTheDocument();
    });
    qaView.unmount();

    // 4. Architecture Graph
    const archView = renderAppAtRoute('/repos/repo-m81/architecture');
    expect(
      await screen.findByRole(
        'heading',
        { name: /architecture & dependency graph/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    await waitFor(() => {
      expect(screen.getByTestId('mock-react-flow')).toBeInTheDocument();
    });
    archView.unmount();

    // 5. Security & Health Analytics tab deep link
    const secView = renderAppAtRoute('/repos/repo-m81/security?tab=analytics');
    expect(
      await screen.findByRole(
        'heading',
        { name: /^security & code quality$/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /overall repository health score/i }),
      ).toBeInTheDocument();
    });
    secView.unmount();

    // 6. Shared global routes reuse the same page modules cleanly without duplication
    const globalArch = renderAppAtRoute('/architecture');
    expect(
      await screen.findByRole(
        'heading',
        { name: /architecture & dependency graph/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1);
    globalArch.unmount();

    expect(requestedMethods.every((method) => method === 'GET')).toBe(true);
  });

  it(
    'preserves QueryClient cache across forward/back navigation between eager and lazy routes',
    { timeout: 15_000 },
    async () => {
    const { fetchMock, requestedUrls, requestedMethods } = createRepositoryFetchMock();
    vi.stubGlobal('fetch', fetchMock);
    window.history.replaceState(null, '', '/repos/repo-m81');

    const { App } = await import('./App');
    const user = userEvent.setup();
    render(<App />);

    expect(
      await screen.findByRole('heading', { name: /octocat\/m81-demo/i }, { timeout: 5000 }),
    ).toBeInTheDocument();

    const repoFetchCountAfterOverview = requestedUrls.filter((url) =>
      url.endsWith('/repositories/repo-m81'),
    ).length;
    const healthFetchCountAfterOverview = requestedUrls.filter((url) =>
      url.endsWith('/health'),
    ).length;

    const nav = screen.getByRole('navigation', { name: /workspace navigation/i });
    await user.click(within(nav).getByRole('link', { name: /architecture/i }));

    expect(
      await screen.findByRole(
        'heading',
        { name: /architecture & dependency graph/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe('/repos/repo-m81/architecture');

    await user.click(
      within(screen.getByRole('navigation', { name: /workspace navigation/i })).getByRole(
        'link',
        { name: /security/i },
      ),
    );
    expect(
      await screen.findByRole(
        'heading',
        { name: /^security & code quality$/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();
    expect(window.location.pathname).toBe('/repos/repo-m81/security');

    // Cache owned by the single top-level QueryClient prevents refetching fresh repo/health data
    expect(
      requestedUrls.filter((url) => url.endsWith('/repositories/repo-m81')).length,
    ).toBe(repoFetchCountAfterOverview);
    expect(requestedUrls.filter((url) => url.endsWith('/health')).length).toBe(
      healthFetchCountAfterOverview,
    );

    // Browser back/forward works across lazy route transitions
    window.history.back();
    expect(
      await screen.findByRole(
        'heading',
        { name: /architecture & dependency graph/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();

    window.history.forward();
    expect(
      await screen.findByRole(
        'heading',
        { name: /^security & code quality$/i },
        { timeout: 5000 },
      ),
    ).toBeInTheDocument();

    expect(requestedMethods.every((method) => method === 'GET')).toBe(true);
  });

  it('classifies rejected chunk imports separately from ordinary render errors and uses honest manual reload recovery', async () => {
    expect(isRouteChunkError(new RouteChunkLoadError(new TypeError('Failed to fetch')))).toBe(true);
    expect(
      isRouteChunkError(new Error('Failed to fetch dynamically imported module: /assets/x.js')),
    ).toBe(true);
    expect(isRouteChunkError(new Error('Unable to preload CSS for /assets/x.css'))).toBe(true);
    expect(isRouteChunkError(new Error('Unexpected state property read'))).toBe(false);

    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const suppressExpectedBoundaryError = (event: ErrorEvent) => {
      if (
        event.error instanceof RouteChunkLoadError ||
        (event.error instanceof Error &&
          (event.error.message.includes('Failed to load workspace route bundle') ||
            event.error.message.includes('secret-internal-token-stack')))
      ) {
        event.preventDefault();
      }
    };
    window.addEventListener('error', suppressExpectedBoundaryError);

    const { fetchMock } = createRepositoryFetchMock();
    vi.stubGlobal('fetch', fetchMock);
    const onReloadSpy = vi.fn();

    try {
      const RejectedLazyArchitecture = lazy(() =>
        Promise.reject(new TypeError('Failed to fetch')).catch((cause) => {
          throw new RouteChunkLoadError(cause);
        }),
      );

      function TestChunkErrorHarness() {
        const location = useLocation();
        return (
          <RouteErrorBoundary resetKey={location.pathname} onReload={onReloadSpy}>
            <Suspense fallback={<RouteLoadingFallback />}>
              <Routes>
                <Route path="/" element={<OverviewPage />} />
                <Route
                  path="/repos/:repositoryId/architecture"
                  element={<RejectedLazyArchitecture />}
                />
              </Routes>
            </Suspense>
          </RouteErrorBoundary>
        );
      }

      const queryClient = createAppQueryClient();
      const user = userEvent.setup();
      render(
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={['/repos/repo-m81/architecture?view=file']}>
            <TestChunkErrorHarness />
          </MemoryRouter>
        </QueryClientProvider>,
      );

      const alert = await screen.findByRole('alert', undefined, { timeout: 5000 });
      expect(alert).toBeInTheDocument();
      expect(alert.textContent).toContain('Unable to load workspace bundle');
      expect(alert.textContent).not.toContain('secret-internal-token-stack');
      // Must NOT offer a misleading Try Again button for cached React.lazy / stale chunk rejections
      expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument();
      expect(onReloadSpy).not.toHaveBeenCalled();

      await user.click(screen.getByRole('button', { name: /reload page/i }));
      expect(onReloadSpy).toHaveBeenCalledTimes(1);

      // Navigating via "Return to Overview" recovers automatically via resetKey={location.pathname}
      await user.click(screen.getByRole('link', { name: /return to overview/i }));
      expect(
        await screen.findByRole(
          'heading',
          { name: /repository intelligence workspace/i },
          { timeout: 5000 },
        ),
      ).toBeInTheDocument();
      expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    } finally {
      window.removeEventListener('error', suppressExpectedBoundaryError);
      consoleErrorSpy.mockRestore();
    }
  });

  it('recovers from ordinary component render errors via Try Again without reloading', async () => {
    const consoleErrorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
    const suppressExpectedRenderError = (event: ErrorEvent) => {
      if (
        event.error instanceof Error &&
        event.error.message.includes('secret-render-stack-detail')
      ) {
        event.preventDefault();
      }
    };
    window.addEventListener('error', suppressExpectedRenderError);

    const { fetchMock } = createRepositoryFetchMock();
    vi.stubGlobal('fetch', fetchMock);
    const onReloadSpy = vi.fn();
    let shouldThrowRenderError = true;

    function TransientFailingRoute() {
      if (shouldThrowRenderError) {
        throw new Error('Transient error: secret-render-stack-detail');
      }
      return <h1>Recovered Workspace Child</h1>;
    }

    function TestRenderErrorHarness() {
      const location = useLocation();
      return (
        <RouteErrorBoundary resetKey={location.pathname} onReload={onReloadSpy}>
          <Routes>
            <Route path="/" element={<OverviewPage />} />
            <Route path="/broken" element={<TransientFailingRoute />} />
          </Routes>
        </RouteErrorBoundary>
      );
    }

    try {
      const queryClient = createAppQueryClient();
      const user = userEvent.setup();
      render(
        <QueryClientProvider client={queryClient}>
          <MemoryRouter initialEntries={['/broken']}>
            <TestRenderErrorHarness />
          </MemoryRouter>
        </QueryClientProvider>,
      );

      const alert = await screen.findByRole('alert');
      expect(alert.textContent).toContain('Unable to render workspace view');
      expect(alert.textContent).not.toContain('secret-render-stack-detail');
      expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();

      shouldThrowRenderError = false;
      await user.click(screen.getByRole('button', { name: /try again/i }));

      expect(
        await screen.findByRole('heading', { name: /recovered workspace child/i }),
      ).toBeInTheDocument();
      expect(onReloadSpy).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('error', suppressExpectedRenderError);
      consoleErrorSpy.mockRestore();
    }
  });
});
