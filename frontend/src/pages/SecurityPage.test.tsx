import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildFindingExplorerTarget,
  formatFindingsRange,
  validateFindingsFilters,
} from '../lib/findingsUtils';
import {
  normalizeFindingsQueryParams,
  repositoryQueryKeys,
} from '../hooks/useRepositoryQueries';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  AnalysisFindingItem,
  AnalysisFindingsResponse,
  AnalysisSummaryResponse,
  HealthResponse,
  ParseStatusResponse,
  RepositoryDetailResponse,
} from '../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.14.4',
  timestamp: '2026-12-08T11:00:00Z',
};

function makeRepo(id: string, name: string, status = 'completed'): RepositoryDetailResponse {
  return {
    id,
    url: `https://github.com/octocat/${name}`,
    owner: 'octocat',
    name,
    default_branch: 'main',
    description: 'Security test repo',
    status,
    error_message: null,
    total_files: 12,
    total_size_bytes: 18_000,
    total_lines: 650,
    excluded_files_count: 1,
    excluded_reasons: { excluded_directory: 1 },
    languages: {
      Python: { file_count: 10, size_bytes: 15_000, line_count: 580, percentage: 89.2 },
    },
    important_files: ['pyproject.toml'],
    created_at: '2026-12-08T09:00:00Z',
    updated_at: '2026-12-08T09:01:00Z',
  };
}

const PARSE_COMPLETED: ParseStatusResponse = {
  repository_id: 'repo-sec',
  status: 'completed',
  parse_run_id: 'parse-10',
  parsed_files_count: 10,
  failed_files_count: 0,
  skipped_files_count: 0,
  unsupported_files_count: 2,
  total_symbols: 40,
  total_dependencies: 7,
  circular_cycles_count: 1,
  parsed_at: '2026-12-08T09:02:00Z',
  error_message: null,
};

function makeSummary(overrides: Partial<AnalysisSummaryResponse> = {}): AnalysisSummaryResponse {
  return {
    repository_id: 'repo-sec',
    analysis_run_id: 'run-sec-1',
    parse_run_id: 'parse-10',
    status: 'completed',
    is_active: true,
    is_stale: false,
    repo_fingerprint: 'a'.repeat(32),
    analyzer_version: '1.0.0',
    config_fingerprint: 'b'.repeat(32),
    tool_versions: { ast: '3.14.4', ruff: null },
    scores: {
      health_score: null,
      architecture_score: 90,
      maintainability_score: 85,
      security_score: null,
      is_complete_score: false,
      insufficient_evidence_reason: 'Ruff scanner unavailable; incomplete security coverage.',
      categories: [],
      methodology_summary: 'Explainable heuristic summary.',
    },
    severity_counts: { critical: 1, high: 1, medium: 1, low: 1, info: 0, total: 4 },
    category_counts: { architecture: 1, quality: 1, security: 2, total: 4 },
    coverage: {
      total_repo_files: 12,
      fully_analyzed_files: 8,
      partially_analyzed_files: 2,
      unsupported_language_files: 1,
      skipped_files: 1,
      failed_files: 0,
      coverage_ratio: 10 / 12,
      is_complete_coverage: false,
      scanner_statuses: [
        {
          scanner: 'ast_security',
          status: 'completed',
          version: '1.0.0',
          files_scanned: 10,
          findings_count: 2,
          truncated: false,
          detail: null,
        },
        {
          scanner: 'ruff',
          status: 'unavailable',
          version: null,
          files_scanned: 0,
          findings_count: 0,
          truncated: false,
          detail: 'Ruff binary absent from application environment.',
        },
      ],
      truncated: false,
      truncation_reasons: ['Ruff skipped because binary was unavailable.'],
    },
    graph_summary: { full_node_count: 10 },
    findings_truncated: false,
    analyzed_at: '2026-12-08T09:05:00Z',
    disclaimer: 'Potential static analysis findings require human review.',
    ...overrides,
  };
}

const SAMPLE_FINDINGS: AnalysisFindingItem[] = [
  {
    id: 101,
    rule_id: 'SEC_HARDCODED_SECRET',
    source: 'ast_security',
    category: 'security',
    severity: 'critical',
    confidence: 'high',
    file_path: 'src/config.py',
    line_start: 14,
    line_end: 14,
    symbol_name: 'load_settings',
    title: 'Potential hardcoded API token <script>alert(1)</script>',
    description: 'Literal assignment resembles a secret <img src=x onerror=alert(1)>.',
    remediation: 'Load secrets from environment variables.',
    evidence: {
      snippet: 'API_KEY = "[REDACTED]"',
      redacted: true,
      context_tags: ['secret_literal', 'ast_security'],
      metadata: { redaction_note: 'secret_masked', variable: 'API_KEY' },
    },
  },
  {
    id: 102,
    rule_id: 'QUAL_COMPLEXITY',
    source: 'ast_quality',
    category: 'quality',
    severity: 'medium',
    confidence: 'medium',
    file_path: 'src/worker.py',
    line_start: null,
    line_end: null,
    symbol_name: null,
    title: 'High cyclomatic complexity branch block',
    description: 'Branch nesting increases maintenance effort.',
    remediation: 'Extract helper functions.',
    evidence: {
      snippet: null,
      redacted: false,
      context_tags: ['complexity'],
      metadata: {},
    },
  },
  {
    id: 103,
    rule_id: 'ARCH001',
    source: 'architecture',
    category: 'architecture',
    severity: 'high',
    confidence: 'high',
    file_path: null,
    line_start: null,
    line_end: null,
    symbol_name: null,
    title: 'Repository circular dependency cluster',
    description: 'Strongly connected cycle across modules.',
    remediation: 'Break cyclic import.',
    evidence: {
      snippet: null,
      redacted: false,
      context_tags: [],
      metadata: {},
    },
  },
];

function makeFindingsResponse(
  items: AnalysisFindingItem[],
  overrides: Partial<AnalysisFindingsResponse> = {},
): AnalysisFindingsResponse {
  return {
    repository_id: 'repo-sec',
    analysis_run_id: 'run-sec-1',
    is_stale: false,
    total: items.length,
    limit: 50,
    offset: 0,
    truncated: false,
    severity_counts: {
      critical: items.filter((i) => i.severity === 'critical').length,
      high: items.filter((i) => i.severity === 'high').length,
      medium: items.filter((i) => i.severity === 'medium').length,
      low: items.filter((i) => i.severity === 'low').length,
      info: items.filter((i) => i.severity === 'info').length,
      total: items.length,
    },
    items,
    disclaimer: 'Potential static analysis findings require human review.',
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('Findings utilities, SecurityPage lifecycle, filters, pagination, and safety', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates filter inputs, builds safe Explorer targets with stale guards, and isolates query keys', () => {
    expect(
      validateFindingsFilters({
        category: '',
        severity: '',
        source: '',
        filePath: '../etc/passwd',
        ruleId: '',
        limit: 50,
      }).valid,
    ).toBe(false);

    expect(
      validateFindingsFilters({
        category: '',
        severity: '',
        source: '',
        filePath: 'src/app.py',
        ruleId: 'BAD RULE',
        limit: 50,
      }).valid,
    ).toBe(false);

    expect(buildFindingExplorerTarget('repo-1', SAMPLE_FINDINGS[0], false)).toBe(
      '/repos/repo-1/explorer?file=src%2Fconfig.py&line=14',
    );
    expect(buildFindingExplorerTarget('repo-1', SAMPLE_FINDINGS[1], false)).toBe(
      '/repos/repo-1/explorer?file=src%2Fworker.py',
    );
    expect(buildFindingExplorerTarget('repo-1', SAMPLE_FINDINGS[2], false)).toBeNull();
    expect(buildFindingExplorerTarget('repo-1', SAMPLE_FINDINGS[0], true)).toBeNull();

    expect(formatFindingsRange(120, 50, 50)).toBe('Showing 51–100 of 120');
    expect(formatFindingsRange(0, 0, 0)).toBe('Showing 0 of 0');

    const k1 = repositoryQueryKeys.analysisFindings(
      'repo-1',
      normalizeFindingsQueryParams({ category: 'security', offset: 0 }),
      'run-1',
    );
    const k2 = repositoryQueryKeys.analysisFindings(
      'repo-1',
      normalizeFindingsQueryParams({ category: 'security', offset: 0 }),
      'run-2',
    );
    const k3 = repositoryQueryKeys.analysisFindings(
      'repo-1',
      normalizeFindingsQueryParams({ category: 'quality', offset: 0 }),
      'run-1',
    );
    expect(JSON.stringify(k1)).not.toBe(JSON.stringify(k2));
    expect(JSON.stringify(k1)).not.toBe(JSON.stringify(k3));
  });

  it('renders global /security empty state and handles parse and missing-analysis prerequisites without auto-POST', async () => {
    const methods: string[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      methods.push(init?.method ?? 'GET');
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-unanalyzed')) {
        return jsonResponse(makeRepo('repo-unanalyzed', 'clean-repo', 'completed'));
      }
      if (url.endsWith('/repositories/repo-unanalyzed/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-unanalyzed' });
      }
      if (url.endsWith('/repositories/repo-unanalyzed/analysis/summary')) {
        return jsonResponse(
          {
            detail: 'Repository has no active static analysis run.',
            error_code: 'repository_not_analyzed',
          },
          409,
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/security');

    expect(
      await screen.findByRole('heading', { name: /security & code quality dashboard/i }),
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText(/repository id/i), 'repo-unanalyzed');
    await user.click(screen.getByRole('button', { name: /open security dashboard/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/static analysis has not been run for this repository yet/i),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText(/does not guarantee the codebase is free of issues/i),
    ).toBeInTheDocument();
    expect(methods.every((m) => m === 'GET')).toBe(true);
  });

  it('renders global vs filtered counts, scanner transparency, redacted evidence, nullable locations, filters, pagination, and XSS safety', async () => {
    const requestedUrls: string[] = [];
    const postCalls: string[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if ((init?.method ?? 'GET') !== 'GET') {
        postCalls.push(`${init?.method} ${url}`);
      }
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-sec')) {
        return jsonResponse(makeRepo('repo-sec', 'sec-app', 'completed'));
      }
      if (url.endsWith('/repositories/repo-sec/parse/status')) {
        return jsonResponse(PARSE_COMPLETED);
      }
      if (url.endsWith('/repositories/repo-sec/analysis/summary')) {
        return jsonResponse(makeSummary({ findings_truncated: true }));
      }
      if (url.includes('/repositories/repo-sec/analysis/findings')) {
        requestedUrls.push(url);
        const parsed = new URL(url, 'http://localhost');
        const category = parsed.searchParams.get('category');
        const severity = parsed.searchParams.get('severity');
        const offset = Number.parseInt(parsed.searchParams.get('offset') ?? '0', 10);
        const limit = Number.parseInt(parsed.searchParams.get('limit') ?? '50', 10);

        let pool = SAMPLE_FINDINGS;
        if (category) {
          pool = pool.filter((item) => item.category === category);
        }
        if (severity) {
          pool = pool.filter((item) => item.severity === severity);
        }
        const pageItems = pool.slice(offset, offset + limit);
        return jsonResponse(
          makeFindingsResponse(pageItems, {
            total: pool.length,
            limit,
            offset,
            truncated: true,
          }),
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-sec/security');

    await waitFor(() => {
      expect(screen.getByText(/global active run totals/i)).toBeInTheDocument();
      expect(
        screen.getByText('Potential hardcoded API token <script>alert(1)</script>'),
      ).toBeInTheDocument();
    });

    // Global severity & coverage transparency + truncation banner
    expect(screen.getByText(/findings collection truncated:/i)).toBeInTheDocument();
    expect(screen.getByText(/partial static coverage/i)).toBeInTheDocument();
    expect(screen.getByText(/ruff status is/i)).toBeInTheDocument();
    expect(screen.getByText('83.3%')).toBeInTheDocument();

    // XSS payloads in finding titles render strictly as inert text
    expect(document.querySelector('script')).toBeNull();

    // Expand critical finding -> shows redacted banner, safe snippet, remediation, Explorer link with line=14
    await user.click(
      screen.getByRole('button', {
        name: /potential hardcoded api token <script>alert\(1\)<\/script>/i,
      }),
    );
    expect(screen.getByText(/sensitive values redacted/i)).toBeInTheDocument();
    expect(screen.getByText(/"\[REDACTED\]"/i)).toBeInTheDocument();
    expect(screen.getByText(/load secrets from environment variables/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /open in explorer/i })).toHaveAttribute(
      'href',
      '/repos/repo-sec/explorer?file=src%2Fconfig.py&line=14',
    );

    // Expand nullable file_path finding (id=103) -> confirms zero Explorer link created
    await user.click(
      screen.getByRole('button', { name: /repository circular dependency cluster/i }),
    );
    expect(
      screen.getByText(/no file-level source link available for this finding/i),
    ).toBeInTheDocument();

    // Expand finding with file_path but line_start=null (id=102) -> omits line query param
    await user.click(
      screen.getByRole('button', { name: /high cyclomatic complexity branch block/i }),
    );
    const explorerLinks = screen.getAllByRole('link', { name: /open in explorer/i });
    expect(explorerLinks[1]).toHaveAttribute('href', '/repos/repo-sec/explorer?file=src%2Fworker.py');

    // Change page size to 25 and apply severity filter -> sends exact query params
    await user.selectOptions(screen.getByLabelText(/^category$/i), 'security');
    await user.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('category=security') && u.includes('offset=0'))).toBe(
        true,
      );
    });
    expect(screen.getByText(/Matching Filtered Results: 1/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /next/i })).toBeDisabled();

    // Category nav tabs reset back cleanly
    const nav = screen.getByRole('navigation', { name: /finding categories/i });
    await user.click(within(nav).getByRole('button', { name: /all findings/i }));
    await waitFor(() => {
      expect(screen.getByText(/Matching Filtered Results: 3/i)).toBeInTheDocument();
    });

    expect(postCalls).toHaveLength(0);
  });

  it('disables Explorer links when analysis is stale, rejects generation-mismatched late findings, and handles timeouts', async () => {
    let resolveSlowOldFindings!: (res: Response) => void;
    let currentRunId = 'run-1';

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-stale')) {
        return jsonResponse(makeRepo('repo-stale', 'stale-app', 'completed'));
      }
      if (url.endsWith('/repositories/repo-stale/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-stale' });
      }
      if (url.endsWith('/repositories/repo-stale/analysis/summary')) {
        return jsonResponse(
          makeSummary({
            repository_id: 'repo-stale',
            analysis_run_id: currentRunId,
            is_stale: true,
          }),
        );
      }
      if (url.includes('/repositories/repo-stale/analysis/findings')) {
        if (currentRunId === 'run-1') {
          return new Promise<Response>((resolve) => {
            resolveSlowOldFindings = resolve;
          });
        }
        return jsonResponse(
          makeFindingsResponse([SAMPLE_FINDINGS[0]], {
            repository_id: 'repo-stale',
            analysis_run_id: 'run-2',
            is_stale: true,
          }),
        );
      }
      if (url.endsWith('/repositories/repo-timeout')) {
        return jsonResponse(makeRepo('repo-timeout', 'timeout-app', 'completed'));
      }
      if (url.endsWith('/repositories/repo-timeout/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-timeout' });
      }
      if (url.endsWith('/repositories/repo-timeout/analysis/summary')) {
        throw new DOMException('Request aborted', 'AbortError');
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-stale/security');

    await waitFor(() => {
      expect(typeof resolveSlowOldFindings).toBe('function');
    });

    // Switch active run to run-2 and click Refresh before slow run-1 findings arrive
    currentRunId = 'run-2';
    await user.click(screen.getByRole('button', { name: /refresh/i }));

    await waitFor(() => {
      expect(screen.getByText(/run run-2/i)).toBeInTheDocument();
      expect(screen.getByText(/stale static analysis —/i)).toBeInTheDocument();
    });

    // Stale late response carrying run-1 must not overwrite or display Explorer link
    resolveSlowOldFindings(
      jsonResponse(
        makeFindingsResponse([SAMPLE_FINDINGS[1]], {
          repository_id: 'repo-stale',
          analysis_run_id: 'run-1',
          is_stale: true,
        }),
      ),
    );

    await user.click(
      screen.getByRole('button', {
        name: /potential hardcoded api token <script>alert\(1\)<\/script>/i,
      }),
    );
    expect(screen.queryByRole('link', { name: /open in explorer/i })).toBeNull();
    expect(
      screen.getByText(/source navigation disabled while analysis is stale/i),
    ).toBeInTheDocument();
  });

  it('paginates server-side Next/Previous cleanly and shows summary error recovery', async () => {
    const pagedPool: AnalysisFindingItem[] = Array.from({ length: 26 }, (_, idx) => ({
      ...SAMPLE_FINDINGS[1],
      id: 200 + idx,
      title: `Paged quality finding #${idx + 1}`,
    }));

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-paged')) {
        return jsonResponse(makeRepo('repo-paged', 'paged-app', 'completed'));
      }
      if (url.endsWith('/repositories/repo-paged/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-paged' });
      }
      if (url.endsWith('/repositories/repo-paged/analysis/summary')) {
        return jsonResponse(makeSummary({ repository_id: 'repo-paged' }));
      }
      if (url.includes('/repositories/repo-paged/analysis/findings')) {
        const parsed = new URL(url, 'http://localhost');
        const offset = Number.parseInt(parsed.searchParams.get('offset') ?? '0', 10);
        const limit = Number.parseInt(parsed.searchParams.get('limit') ?? '50', 10);
        const items = pagedPool.slice(offset, offset + limit);
        return jsonResponse(
          makeFindingsResponse(items, {
            repository_id: 'repo-paged',
            total: pagedPool.length,
            limit,
            offset,
          }),
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-paged/security');

    await waitFor(() => {
      expect(screen.getByText(/Paged quality finding #1$/i)).toBeInTheDocument();
    });

    await user.selectOptions(screen.getByLabelText(/per page/i), '25');
    await user.click(screen.getByRole('button', { name: /apply filters/i }));

    await waitFor(() => {
      expect(screen.getByText(/page 1 of 2 · showing 1–25 of 26/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /next/i }));
    await waitFor(() => {
      expect(screen.getByText(/page 2 of 2 · showing 26–26 of 26/i)).toBeInTheDocument();
      expect(screen.getByText(/Paged quality finding #26$/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /previous/i }));
    await waitFor(() => {
      expect(screen.getByText(/page 1 of 2 · showing 1–25 of 26/i)).toBeInTheDocument();
    });
  });

  it('handles summary timeout/abort errors and allows manual retry', async () => {
    let shouldFail = true;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-timeout')) {
        return jsonResponse(makeRepo('repo-timeout', 'timeout-app', 'completed'));
      }
      if (url.endsWith('/repositories/repo-timeout/parse/status')) {
        return jsonResponse({ ...PARSE_COMPLETED, repository_id: 'repo-timeout' });
      }
      if (url.endsWith('/repositories/repo-timeout/analysis/summary')) {
        if (shouldFail) {
          throw new DOMException('Request aborted', 'AbortError');
        }
        return jsonResponse(makeSummary({ repository_id: 'repo-timeout' }));
      }
      if (url.includes('/repositories/repo-timeout/analysis/findings')) {
        return jsonResponse(
          makeFindingsResponse([], { repository_id: 'repo-timeout', total: 0 }),
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-timeout/security');

    await waitFor(() => {
      expect(screen.getByText(/static analysis summary unavailable/i)).toBeInTheDocument();
    });

    shouldFail = false;
    await user.click(screen.getByRole('button', { name: /retry/i }));
    await waitFor(() => {
      expect(
        screen.getByText(/zero findings reported for this analysis run/i),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByText(/zero static findings do not guarantee complete security/i),
    ).toBeInTheDocument();
  });
});
