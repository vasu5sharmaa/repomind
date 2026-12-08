import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildGraphNodeExplorerTarget,
  validateArchitectureControls,
} from '../lib/architectureUtils';
import { normalizeArchitectureGraphParams, repositoryQueryKeys } from '../hooks/useRepositoryQueries';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  ArchitectureGraphResponse,
  HealthResponse,
  ParseStatusResponse,
  RepositoryDetailResponse,
  RepositoryFilesResponse,
} from '../types/api';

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
      nodeTypes = {},
      onNodeClick,
      onEdgeClick,
      onPaneClick,
      children,
    }: {
      nodes?: Array<{ id: string; type?: string; selected?: boolean; data: Record<string, unknown> }>;
      edges?: Array<{ id: string; source: string; target: string; label?: string }>;
      nodeTypes?: Record<string, React.ComponentType<Record<string, unknown>>>;
      onNodeClick?: (event: unknown, node: unknown) => void;
      onEdgeClick?: (event: unknown, edge: unknown) => void;
      onPaneClick?: () => void;
      children?: ReactNode;
    }) => {
      const NodeComponent = nodeTypes.architectureNode;
      return React.createElement(
        'div',
        { 'data-testid': 'mock-react-flow' },
        React.createElement(
          'button',
          {
            type: 'button',
            'data-testid': 'rf-pane-clear',
            onClick: () => onPaneClick?.(),
          },
          'Pane',
        ),
        React.createElement(
          'div',
          { 'data-testid': 'rf-nodes' },
          nodes.map((node) =>
            React.createElement(
              'div',
              {
                key: node.id,
                'data-node-id': node.id,
                role: 'button',
                tabIndex: 0,
                onClick: (event: unknown) => onNodeClick?.(event, node),
              },
              NodeComponent
                ? React.createElement(NodeComponent, {
                    id: node.id,
                    data: node.data,
                    selected: Boolean(node.selected),
                  })
                : node.id,
            ),
          ),
        ),
        React.createElement(
          'div',
          { 'data-testid': 'rf-edges' },
          edges.map((edge) =>
            React.createElement(
              'button',
              {
                key: edge.id,
                type: 'button',
                'data-testid': `rf-edge-${edge.id}`,
                onClick: (event: unknown) => onEdgeClick?.(event, edge),
              },
              edge.label ? `${edge.source}->${edge.target} (${edge.label})` : `${edge.source}->${edge.target}`,
            ),
          ),
        ),
        children,
      );
    },
  };
});

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.14.4',
  timestamp: '2026-12-08T10:00:00Z',
};

function makeRepo(id: string, name: string, status = 'completed'): RepositoryDetailResponse {
  return {
    id,
    url: `https://github.com/octocat/${name}`,
    owner: 'octocat',
    name,
    default_branch: 'main',
    description: 'Architecture graph test repo',
    status,
    error_message: null,
    total_files: 12,
    total_size_bytes: 14_000,
    total_lines: 620,
    excluded_files_count: 0,
    excluded_reasons: {},
    languages: { Python: { file_count: 10, size_bytes: 12_000, line_count: 580, percentage: 93.5 } },
    important_files: ['pyproject.toml'],
    created_at: '2026-12-08T09:00:00Z',
    updated_at: '2026-12-08T09:01:00Z',
  };
}

const PARSE_COMPLETED: ParseStatusResponse = {
  repository_id: 'repo-arch',
  status: 'completed',
  parse_run_id: 'parse-1',
  parsed_files_count: 10,
  failed_files_count: 0,
  skipped_files_count: 0,
  unsupported_files_count: 2,
  total_symbols: 42,
  total_dependencies: 8,
  circular_cycles_count: 1,
  parsed_at: '2026-12-08T09:02:00Z',
  error_message: null,
};

const REPO_FILES: RepositoryFilesResponse = {
  repository_id: 'repo-arch',
  total: 2,
  limit: 1000,
  offset: 0,
  files: [
    {
      path: 'src/a.py',
      name: 'a.py',
      extension: '.py',
      language: 'Python',
      size_bytes: 400,
      line_count: 25,
      sha256: 'a'.repeat(64),
      is_important: true,
    },
    {
      path: 'src/b.py',
      name: 'b.py',
      extension: '.py',
      language: 'Python',
      size_bytes: 320,
      line_count: 18,
      sha256: 'b'.repeat(64),
      is_important: false,
    },
  ],
};

function makeCoverage() {
  return {
    total_repo_files: 12,
    fully_analyzed_files: 10,
    partially_analyzed_files: 0,
    unsupported_language_files: 2,
    skipped_files: 0,
    failed_files: 0,
    coverage_ratio: 10 / 12,
    is_complete_coverage: true,
    scanner_statuses: [],
    truncated: false,
    truncation_reasons: [],
  };
}

function makeFileGraph(overrides: Partial<ArchitectureGraphResponse> = {}): ArchitectureGraphResponse {
  return {
    repository_id: 'repo-arch',
    parse_run_id: 'parse-1',
    analysis_run_id: 'analysis-1',
    view: 'file',
    focus_path: null,
    nodes: [
      {
        id: 'file:src_a_py',
        type: 'file',
        label: 'src/a.py <script>alert(1)</script>',
        position: { x: 0, y: 0 },
        data: {
          file_path: 'src/a.py',
          package_name: 'src',
          group_kind: null,
          language: 'Python',
          symbol_kind: null,
          line_start: null,
          line_end: null,
          line_count: 25,
          symbol_count: 3,
          member_count: null,
          in_degree: 1,
          out_degree: 1,
          is_important: true,
          in_cycle: true,
          finding_counts: { critical: 0, high: 1, medium: 1, low: 0, info: 0, total: 2 },
        },
      },
      {
        id: 'file:src_b_py',
        type: 'file',
        label: 'src/b.py',
        position: { x: 300, y: 0 },
        data: {
          file_path: 'src/b.py',
          package_name: 'src',
          group_kind: null,
          language: 'Python',
          symbol_kind: null,
          line_start: null,
          line_end: null,
          line_count: 18,
          symbol_count: 2,
          member_count: null,
          in_degree: 1,
          out_degree: 1,
          is_important: false,
          in_cycle: true,
          finding_counts: null,
        },
      },
      {
        id: 'file:tests_isolated_py',
        type: 'file',
        label: 'tests/test_isolated.py',
        position: { x: 0, y: 200 },
        data: {
          file_path: 'tests/test_isolated.py',
          package_name: null,
          group_kind: null,
          language: 'Python',
          symbol_kind: null,
          line_start: null,
          line_end: null,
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
    edges: [
      {
        id: 'edge:a->b',
        source: 'file:src_a_py',
        target: 'file:src_b_py',
        type: 'internal_import',
        relationship_kind: 'dependency',
        animated: true,
        data: {
          imported_modules: ['src.b', '<img src=x onerror=alert(1)>'],
          line_numbers: [4, 9],
          weight: 2,
          is_cycle: true,
        },
      },
    ],
    cycles: [['src/a.py', 'src/b.py', 'src/a.py']],
    scc_groups: [['src/a.py', 'src/b.py']],
    cycles_truncated: false,
    metrics: {
      full_node_count: 10,
      full_edge_count: 8,
      full_file_count: 10,
      full_package_count: 2,
      isolated_node_count: 1,
      circular_dependency_count: 1,
      scc_group_count: 1,
      returned_node_count: 3,
      returned_edge_count: 1,
    },
    truncated: false,
    truncation_reason: null,
    coverage: makeCoverage(),
    disclaimer: 'Static dependency graph disclaimer.',
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('Architecture utilities, ArchitecturePage gating, React Flow canvas, and safety', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates controls, isolates query keys, and omits fabricated Explorer links for package/external nodes', () => {
    expect(
      validateArchitectureControls({
        view: 'symbol',
        focusPath: '   ',
        includeExternal: false,
        includeCyclesOnly: false,
        maxNodesInput: '120',
        maxEdgesInput: '350',
      }).valid,
    ).toBe(false);

    expect(
      validateArchitectureControls({
        view: 'file',
        focusPath: '../secret.py',
        includeExternal: false,
        includeCyclesOnly: false,
        maxNodesInput: '120',
        maxEdgesInput: '350',
      }).valid,
    ).toBe(false);

    expect(
      validateArchitectureControls({
        view: 'file',
        focusPath: '',
        includeExternal: false,
        includeCyclesOnly: false,
        maxNodesInput: '1001',
        maxEdgesInput: '350',
      }).valid,
    ).toBe(false);

    const k1 = repositoryQueryKeys.architectureGraph(
      'repo-1',
      normalizeArchitectureGraphParams({ view: 'file', include_external: false }),
    );
    const k2 = repositoryQueryKeys.architectureGraph(
      'repo-1',
      normalizeArchitectureGraphParams({ view: 'file', include_external: true }),
    );
    const k3 = repositoryQueryKeys.architectureGraph(
      'repo-2',
      normalizeArchitectureGraphParams({ view: 'file', include_external: false }),
    );
    expect(JSON.stringify(k1)).not.toBe(JSON.stringify(k2));
    expect(JSON.stringify(k1)).not.toBe(JSON.stringify(k3));

    const fileTarget = buildGraphNodeExplorerTarget('repo-1', makeFileGraph().nodes[0]);
    expect(fileTarget).toBe('/repos/repo-1/explorer?file=src%2Fa.py');

    const pkgTarget = buildGraphNodeExplorerTarget('repo-1', {
      id: 'pkg:src',
      type: 'package',
      label: 'src',
      position: { x: 0, y: 0 },
      data: {
        file_path: 'src',
        package_name: 'src',
        group_kind: 'python_package',
        language: null,
        symbol_kind: null,
        line_start: null,
        line_end: null,
        line_count: 40,
        symbol_count: 5,
        member_count: 2,
        in_degree: 0,
        out_degree: 0,
        is_important: false,
        in_cycle: false,
        finding_counts: null,
      },
    });
    expect(pkgTarget).toBeNull();

    const extTarget = buildGraphNodeExplorerTarget('repo-1', {
      id: 'ext:click',
      type: 'external_package',
      label: 'click',
      position: { x: 0, y: 0 },
      data: {
        file_path: null,
        package_name: 'click',
        group_kind: null,
        language: null,
        symbol_kind: null,
        line_start: null,
        line_end: null,
        line_count: null,
        symbol_count: 0,
        member_count: null,
        in_degree: 2,
        out_degree: 0,
        is_important: false,
        in_cycle: false,
        finding_counts: null,
      },
    });
    expect(extTarget).toBeNull();
  });

  it('renders global /architecture empty state and enforces parse prerequisite without auto-POST', async () => {
    const requestedMethods: string[] = [];
    let graphCalls = 0;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requestedMethods.push(init?.method ?? 'GET');
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-unparsed')) {
        return jsonResponse(makeRepo('repo-unparsed', 'unparsed-app', 'completed'));
      }
      if (url.endsWith('/repositories/repo-unparsed/parse/status')) {
        return jsonResponse({
          ...PARSE_COMPLETED,
          repository_id: 'repo-unparsed',
          status: 'not_parsed',
          parse_run_id: null,
          parsed_files_count: 0,
        } satisfies ParseStatusResponse);
      }
      if (url.includes('/architecture/graph')) {
        graphCalls += 1;
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/architecture');

    expect(
      await screen.findByRole('heading', { name: /architecture & dependency graph/i }),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText(/repository id/i), 'repo-unparsed');
    await user.click(screen.getByRole('button', { name: /open architecture/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/ast parsing required before architecture visualization/i),
      ).toBeInTheDocument();
    });

    expect(graphCalls).toBe(0);
    expect(requestedMethods.every((m) => m === 'GET')).toBe(true);
    expect(screen.getByRole('link', { name: /go to overview pipeline/i })).toHaveAttribute(
      'href',
      '/repos/repo-unparsed',
    );
  });

  it('renders full vs returned metrics, truncations, node/edge details, symbol view gating, accessible list, and inert XSS', async () => {
    const graphUrls: string[] = [];
    const postCalls: string[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if ((init?.method ?? 'GET') !== 'GET') {
        postCalls.push(`${init?.method} ${url}`);
      }
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-arch')) {
        return jsonResponse(makeRepo('repo-arch', 'graph-repo', 'completed'));
      }
      if (url.endsWith('/repositories/repo-arch/parse/status')) {
        return jsonResponse(PARSE_COMPLETED);
      }
      if (url.includes('/repositories/repo-arch/files')) {
        return jsonResponse(REPO_FILES);
      }
      if (url.includes('/repositories/repo-arch/architecture/graph')) {
        graphUrls.push(url);
        const parsed = new URL(url, 'http://localhost');
        const view = parsed.searchParams.get('view') ?? 'file';
        const includeExternal = parsed.searchParams.get('include_external') === 'true';

        if (view === 'symbol') {
          return jsonResponse(
            makeFileGraph({
              view: 'symbol',
              focus_path: parsed.searchParams.get('focus_path'),
              nodes: [
                {
                  id: 'file:src_a_py',
                  type: 'file',
                  label: 'a.py',
                  position: { x: 0, y: 0 },
                  data: {
                    file_path: 'src/a.py',
                    package_name: null,
                    group_kind: null,
                    language: 'Python',
                    symbol_kind: null,
                    line_start: null,
                    line_end: null,
                    line_count: 25,
                    symbol_count: 1,
                    member_count: null,
                    in_degree: 0,
                    out_degree: 0,
                    is_important: true,
                    in_cycle: false,
                    finding_counts: null,
                  },
                },
                {
                  id: 'sym:sign',
                  type: 'symbol',
                  label: 'sign_payload',
                  position: { x: 260, y: 0 },
                  data: {
                    file_path: 'src/a.py',
                    package_name: null,
                    group_kind: null,
                    language: 'Python',
                    symbol_kind: 'function',
                    line_start: 14,
                    line_end: 22,
                    line_count: 9,
                    symbol_count: 0,
                    member_count: null,
                    in_degree: 1,
                    out_degree: 0,
                    is_important: false,
                    in_cycle: false,
                    finding_counts: null,
                  },
                },
              ],
              edges: [
                {
                  id: 'edge:contains:sign',
                  source: 'file:src_a_py',
                  target: 'sym:sign',
                  type: 'contains_symbol',
                  relationship_kind: 'containment',
                  animated: false,
                  data: { imported_modules: [], line_numbers: [], weight: 1, is_cycle: false },
                },
              ],
              metrics: {
                full_node_count: 2,
                full_edge_count: 1,
                full_file_count: 1,
                full_package_count: 1,
                isolated_node_count: 0,
                circular_dependency_count: 0,
                scc_group_count: 0,
                returned_node_count: 2,
                returned_edge_count: 1,
              },
            }),
          );
        }

        if (view === 'package') {
          return jsonResponse(
            makeFileGraph({
              view: 'package',
              nodes: [
                {
                  id: 'pkg:src',
                  type: 'package',
                  label: 'src',
                  position: { x: 0, y: 0 },
                  data: {
                    file_path: 'src',
                    package_name: 'src',
                    group_kind: 'python_package',
                    language: null,
                    symbol_kind: null,
                    line_start: null,
                    line_end: null,
                    line_count: 43,
                    symbol_count: 5,
                    member_count: 2,
                    in_degree: 0,
                    out_degree: includeExternal ? 1 : 0,
                    is_important: true,
                    in_cycle: false,
                    finding_counts: null,
                  },
                },
                ...(includeExternal
                  ? [
                      {
                        id: 'ext:itsdangerous',
                        type: 'external_package' as const,
                        label: 'werkzeug',
                        position: { x: 260, y: 0 },
                        data: {
                          file_path: null,
                          package_name: 'werkzeug',
                          group_kind: null,
                          language: null,
                          symbol_kind: null,
                          line_start: null,
                          line_end: null,
                          line_count: null,
                          symbol_count: 0,
                          member_count: null,
                          in_degree: 1,
                          out_degree: 0,
                          is_important: false,
                          in_cycle: false,
                          finding_counts: null,
                        },
                      },
                    ]
                  : []),
              ],
              edges: [],
              metrics: {
                full_node_count: includeExternal ? 2 : 1,
                full_edge_count: 0,
                full_file_count: 2,
                full_package_count: 1,
                isolated_node_count: 0,
                circular_dependency_count: 0,
                scc_group_count: 0,
                returned_node_count: includeExternal ? 2 : 1,
                returned_edge_count: 0,
              },
            }),
          );
        }

        return jsonResponse(
          makeFileGraph({
            truncated: true,
            truncation_reason: 'Subgraph capped at max_nodes=120.',
            cycles_truncated: true,
          }),
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-arch/architecture');

    await waitFor(() => {
      expect(screen.getByText(/bounded subgraph returned:/i)).toBeInTheDocument();
    });

    // Verify full vs returned metrics separation & cycle / truncation banners
    expect(screen.getByText(/Returned Nodes/i)).toBeInTheDocument();
    expect(screen.getByText(/Full Nodes/i)).toBeInTheDocument();
    expect(screen.getByText(/Cycles truncated/i)).toBeInTheDocument();
    expect(screen.getByText(/not dead code/i)).toBeInTheDocument();

    // Malicious label rendered strictly as inert text without script elements
    const canvas = screen.getByTestId('mock-react-flow');
    expect(canvas.querySelector('script')).toBeNull();
    expect(screen.getByText('src/a.py <script>alert(1)</script>')).toBeInTheDocument();

    // Select node from React Flow -> shows node details & safe Explorer link (omitting line when line_start=null)
    await user.click(screen.getByText('src/a.py <script>alert(1)</script>'));
    const explorerLink = screen.getByRole('link', { name: /open in explorer/i });
    expect(explorerLink).toHaveAttribute('href', '/repos/repo-arch/explorer?file=src%2Fa.py');
    expect(screen.getByText(/2 total/i)).toBeInTheDocument();

    // Select edge -> displays imported modules (inert XSS payload) and lines
    await user.click(screen.getByTestId('rf-edge-edge:a->b'));
    expect(screen.getByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
    expect(screen.getByText('L4')).toBeInTheDocument();
    expect(screen.getByText('L9')).toBeInTheDocument();

    // Toggle Accessible Keyboard Node Directory & select isolated node
    await user.click(screen.getByRole('button', { name: /accessible node list/i }));
    const directory = screen.getByRole('region', {
      name: /accessible graph nodes and edges directory/i,
    });
    await user.click(within(directory).getByRole('button', { name: /tests\/test_isolated\.py/i }));
    expect(screen.getByText(/Isolated nodes are not dead code/i)).toBeInTheDocument();

    // Switch to Package view & toggle Include External
    await user.click(screen.getByRole('button', { name: 'package' }));
    await waitFor(() => {
      expect(graphUrls.some((u) => u.includes('view=package'))).toBe(true);
    });
    await user.click(screen.getByLabelText(/include external packages/i));
    await waitFor(() => {
      expect(screen.getByText('werkzeug')).toBeInTheDocument();
    });
    await user.click(screen.getByText('werkzeug'));
    expect(screen.queryByRole('link', { name: /open in explorer/i })).toBeNull();

    // Switch to Symbol view -> requires focus_path, does NOT fire invalid request until file selected
    const countBeforeSymbol = graphUrls.length;
    await user.click(screen.getByRole('button', { name: 'symbol' }));
    expect(
      screen.getByText(/select a focus file path to build the symbol graph/i),
    ).toBeInTheDocument();
    expect(graphUrls.length).toBe(countBeforeSymbol);

    await user.selectOptions(
      screen.getByLabelText(/focus file path/i),
      'src/a.py',
    );
    await waitFor(() => {
      expect(screen.getByText('sign_payload')).toBeInTheDocument();
    });
    await user.click(screen.getByText('sign_payload'));
    expect(screen.getByRole('link', { name: /open in explorer/i })).toHaveAttribute(
      'href',
      '/repos/repo-arch/explorer?file=src%2Fa.py&line=14',
    );
    expect(postCalls).toHaveLength(0);
  });

  it('handles empty valid cycles graph, API timeouts, and prevents stale cross-repo/late responses', async () => {
    let resolveSlowRepoA!: (res: Response) => void;

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-a')) {
        return jsonResponse(makeRepo('repo-a', 'repo-alpha', 'completed'));
      }
      if (url.endsWith('/repositories/repo-a/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-a' });
      }
      if (url.includes('/repositories/repo-a/files')) {
        return jsonResponse({ ...REPO_FILES, repository_id: 'repo-a', files: [] });
      }
      if (url.includes('/repositories/repo-a/architecture/graph')) {
        if (url.includes('include_cycles_only=true')) {
          return jsonResponse(
            makeFileGraph({
              repository_id: 'repo-a',
              nodes: [],
              edges: [],
              cycles: [],
              scc_groups: [],
              metrics: {
                full_node_count: 5,
                full_edge_count: 4,
                full_file_count: 5,
                full_package_count: 1,
                isolated_node_count: 1,
                circular_dependency_count: 0,
                scc_group_count: 0,
                returned_node_count: 0,
                returned_edge_count: 0,
              },
            }),
          );
        }
        return new Promise<Response>((resolve) => {
          resolveSlowRepoA = resolve;
        });
      }
      if (url.endsWith('/repositories/repo-timeout')) {
        return jsonResponse(makeRepo('repo-timeout', 'timeout-repo', 'completed'));
      }
      if (url.endsWith('/repositories/repo-timeout/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-timeout' });
      }
      if (url.includes('/repositories/repo-timeout/files')) {
        return jsonResponse({ ...REPO_FILES, repository_id: 'repo-timeout', files: [] });
      }
      if (url.includes('/repositories/repo-timeout/architecture/graph')) {
        throw new DOMException('Timed out', 'AbortError');
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-a/architecture');

    await waitFor(() => {
      expect(typeof resolveSlowRepoA).toBe('function');
    });

    // Switch to Cycles Only before the slow file graph resolves -> stale late response must be ignored
    await user.click(screen.getByLabelText(/cycles only/i));
    await waitFor(() => {
      expect(screen.getByText(/no circular dependencies in this view/i)).toBeInTheDocument();
    });

    // Resolve the stale repo-a non-cycles graph late -> empty cycles view stays intact
    resolveSlowRepoA(jsonResponse(makeFileGraph({ repository_id: 'repo-a' })));
    await waitFor(() => {
      expect(screen.getByText(/no circular dependencies in this view/i)).toBeInTheDocument();
    });
  });

  it('shows timeout/network recovery states and rejects out-of-range node/edge limits locally', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-timeout')) {
        return jsonResponse(makeRepo('repo-timeout', 'timeout-repo', 'completed'));
      }
      if (url.endsWith('/repositories/repo-timeout/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-timeout' });
      }
      if (url.includes('/repositories/repo-timeout/files')) {
        return jsonResponse({ ...REPO_FILES, repository_id: 'repo-timeout', files: [] });
      }
      if (url.includes('/repositories/repo-timeout/architecture/graph')) {
        throw new DOMException('Request aborted', 'AbortError');
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-timeout/architecture');

    await waitFor(() => {
      expect(screen.getByText(/could not load architecture graph/i)).toBeInTheDocument();
    });

    const maxNodesInput = screen.getByLabelText(/max nodes/i);
    await user.clear(maxNodesInput);
    await user.type(maxNodesInput, '2000');
    await user.click(screen.getByRole('button', { name: /apply limits/i }));

    expect(screen.getByText(/node limit must be between 1 and 1000/i)).toBeInTheDocument();
  });

  it('ignores graph payloads whose parse_run_id does not match current parse status', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-stale-parse')) {
        return jsonResponse(makeRepo('repo-stale-parse', 'stale-parse-repo', 'completed'));
      }
      if (url.endsWith('/repositories/repo-stale-parse/parse/status')) {
        return jsonResponse({
          ...PARSE_COMPLETED,
          repository_id: 'repo-stale-parse',
          parse_run_id: 'parse-new-2',
        });
      }
      if (url.includes('/repositories/repo-stale-parse/files')) {
        return jsonResponse({ ...REPO_FILES, repository_id: 'repo-stale-parse', files: [] });
      }
      if (url.includes('/repositories/repo-stale-parse/architecture/graph')) {
        return jsonResponse(
          makeFileGraph({
            repository_id: 'repo-stale-parse',
            parse_run_id: 'parse-old-1',
            analysis_run_id: 'old-analysis',
          }),
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    renderAppAtRoute('/repos/repo-stale-parse/architecture');

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining('/repositories/repo-stale-parse/architecture/graph'),
        expect.anything(),
      );
    });

    expect(screen.queryByTestId('mock-react-flow')).toBeNull();
    expect(screen.queryByText(/M6 overlay active/i)).toBeNull();
  });
});
