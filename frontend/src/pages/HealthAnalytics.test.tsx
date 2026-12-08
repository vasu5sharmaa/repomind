import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  formatScoreValue,
  getScorePresentation,
  readGraphSummaryMetric,
} from '../lib/healthUtils';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  AnalysisFindingsResponse,
  AnalysisSummaryResponse,
  HealthResponse,
  IndexStatusResponse,
  ParseStatusResponse,
  RepositoryDetailResponse,
} from '../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.14.4',
  timestamp: '2026-12-08T12:00:00Z',
};

function makeRepo(id: string, name: string): RepositoryDetailResponse {
  return {
    id,
    url: `https://github.com/octocat/${name}`,
    owner: 'octocat',
    name,
    default_branch: 'main',
    description: 'Health analytics test repository',
    status: 'completed',
    error_message: null,
    total_files: 20,
    total_size_bytes: 24_000,
    total_lines: 980,
    excluded_files_count: 1,
    excluded_reasons: { binary_file: 1 },
    languages: {
      Python: { file_count: 14, size_bytes: 19_000, line_count: 820, percentage: 83.7 },
      Markdown: { file_count: 6, size_bytes: 5_000, line_count: 160, percentage: 16.3 },
    },
    important_files: ['pyproject.toml', 'README.md'],
    created_at: '2026-12-08T09:00:00Z',
    updated_at: '2026-12-08T09:05:00Z',
  };
}

const PARSE_DONE: ParseStatusResponse = {
  repository_id: 'repo-health',
  status: 'completed',
  parse_run_id: 'parse-h1',
  parsed_files_count: 14,
  failed_files_count: 0,
  skipped_files_count: 0,
  unsupported_files_count: 6,
  total_symbols: 85,
  total_dependencies: 12,
  circular_cycles_count: 1,
  parsed_at: '2026-12-08T09:06:00Z',
  error_message: null,
};

const INDEX_EMPTY: IndexStatusResponse = {
  repository_id: 'repo-health',
  status: 'not_indexed',
  is_stale: false,
  active_generation_id: null,
  parse_run_id: 'parse-h1',
  embedding_model: 'sentence-transformers/all-MiniLM-L6-v2',
  embedding_dimension: 384,
  chunk_count: 0,
  vector_count: 0,
  indexed_at: null,
};

function makeSummary(overrides: Partial<AnalysisSummaryResponse> = {}): AnalysisSummaryResponse {
  return {
    repository_id: 'repo-health',
    analysis_run_id: 'run-health-1',
    parse_run_id: 'parse-h1',
    status: 'completed',
    is_active: true,
    is_stale: false,
    repo_fingerprint: 'c'.repeat(32),
    analyzer_version: '1.0.0',
    config_fingerprint: 'd'.repeat(32),
    tool_versions: { ast: '3.14.4', ruff: '0.17.6' },
    scores: {
      health_score: 84.5,
      architecture_score: 92.0,
      maintainability_score: 78.5,
      security_score: 85.0,
      is_complete_score: true,
      insufficient_evidence_reason: null,
      categories: [
        {
          category: 'security',
          score: 85.0,
          weight: 0.4,
          status: 'scored',
          deduction_points: 15.0,
          factors: ['SEC_WEAK_CRYPTO: 1 finding(s), -5.25 pts (cap 30.0)'],
          rationale: 'Computed from AST security and Ruff rules (deductions: -15.0 pts).',
        },
        {
          category: 'maintainability',
          score: 78.5,
          weight: 0.35,
          status: 'scored',
          deduction_points: 21.5,
          factors: ['QUAL_COMPLEXITY: 2 finding(s), -14.0 pts (cap 30.0)'],
          rationale: 'Computed from quality & Ruff rules (deductions: -21.5 pts).',
        },
        {
          category: 'architecture',
          score: 92.0,
          weight: 0.25,
          status: 'scored',
          deduction_points: 8.0,
          factors: ['ARCH001: 1 finding(s), -8.0 pts (cap 30.0)'],
          rationale: 'Computed from M3 architecture indicators (isolated files excluded).',
        },
      ],
      methodology_summary: 'Heuristic model v1.0.0: 40% security, 35% maintainability, 25% architecture.',
    },
    severity_counts: { critical: 0, high: 1, medium: 2, low: 5, info: 3, total: 11 },
    category_counts: { architecture: 1, quality: 7, security: 3, total: 11 },
    coverage: {
      total_repo_files: 20,
      fully_analyzed_files: 14,
      partially_analyzed_files: 0,
      unsupported_language_files: 6,
      skipped_files: 0,
      failed_files: 0,
      coverage_ratio: 0.7,
      is_complete_coverage: false,
      scanner_statuses: [
        {
          scanner: 'ruff',
          status: 'completed',
          version: '0.17.6',
          files_scanned: 14,
          findings_count: 4,
          truncated: false,
          detail: null,
        },
      ],
      truncated: false,
      truncation_reasons: [],
    },
    graph_summary: {
      full_node_count: 14,
      full_edge_count: 12,
      file_count: 14,
      python_module_count: 14,
      verified_package_count: 2,
      directory_group_count: 3,
      internal_dependency_count: 12,
      external_package_count: 1,
      isolated_file_count: 4,
      circular_dependency_count: 1,
      scc_group_count: 1,
    },
    findings_truncated: false,
    analyzed_at: '2026-12-08T09:10:00Z',
    disclaimer: 'Potential static findings require manual engineering review.',
    ...overrides,
  };
}

function makeEmptyFindings(): AnalysisFindingsResponse {
  return {
    repository_id: 'repo-health',
    analysis_run_id: 'run-health-1',
    is_stale: false,
    total: 0,
    limit: 50,
    offset: 0,
    truncated: false,
    severity_counts: { critical: 0, high: 0, medium: 0, low: 0, info: 0, total: 0 },
    items: [],
    disclaimer: 'Potential static findings require manual engineering review.',
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('Health utilities, Overview health card, Security analytics tab, and null-vs-zero semantics', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('distinguishes explicit zero score (0.0) from unavailable (null) and safely reads graph_summary', () => {
    expect(formatScoreValue(0)).toBe('0.0');
    expect(formatScoreValue(null)).toBe('Unavailable');
    expect(formatScoreValue(undefined)).toBe('Unavailable');
    expect(getScorePresentation(0).label).toBe('Elevated Findings');
    expect(getScorePresentation(null).label).toBe('Insufficient Evidence');
    expect(readGraphSummaryMetric({ file_count: 14 }, 'file_count')).toBe(14);
    expect(readGraphSummaryMetric({}, 'file_count')).toBeNull();
  });

  it('renders compact Overview Health card and links cleanly to Detailed Analytics & Architecture without auto-POST', async () => {
    const methods: string[] = [];

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      methods.push(init?.method ?? 'GET');
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-health')) {
        return jsonResponse(makeRepo('repo-health', 'health-app'));
      }
      if (url.includes('/repositories/repo-health/files')) {
        return jsonResponse({
          repository_id: 'repo-health',
          total: 0,
          limit: 10,
          offset: 0,
          files: [],
        });
      }
      if (url.endsWith('/repositories/repo-health/parse/status')) {
        return jsonResponse(PARSE_DONE);
      }
      if (url.endsWith('/repositories/repo-health/index/status')) {
        return jsonResponse(INDEX_EMPTY);
      }
      if (url.endsWith('/repositories/repo-health/analysis/summary')) {
        return jsonResponse(makeSummary());
      }
      if (url.includes('/repositories/repo-health/analysis/findings')) {
        return jsonResponse(makeEmptyFindings());
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-health');

    await waitFor(() => {
      expect(screen.getByText('Repository Health Overview')).toBeInTheDocument();
      expect(screen.getAllByText('84.5').length).toBeGreaterThanOrEqual(2);
    });

    expect(screen.getByText('85.0')).toBeInTheDocument();
    expect(screen.getByText('78.5')).toBeInTheDocument();
    expect(screen.getByText('92.0')).toBeInTheDocument();
    expect(screen.getByText(/partial coverage \(70\.0%\)/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /detailed analytics/i })).toHaveAttribute(
      'href',
      '/repos/repo-health/security?tab=analytics',
    );
    const archLinks = screen.getAllByRole('link', { name: /^architecture$/i });
    expect(archLinks.length).toBeGreaterThanOrEqual(2);
    for (const link of archLinks) {
      expect(link).toHaveAttribute('href', '/repos/repo-health/architecture');
    }

    // Click Detailed Analytics -> switches to Security workspace directly on Health Analytics tab
    await user.click(screen.getByRole('link', { name: /detailed analytics/i }));

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /overall repository health score/i }),
      ).toBeInTheDocument();
    });
    expect(
      screen.getByRole('img', {
        name: /overall repository health score: 84\.5 out of 100/i,
      }),
    ).toBeInTheDocument();
    expect(screen.getByText(/architecture summary metrics/i)).toBeInTheDocument();
    expect(screen.getByText(/isolated files report modules/i)).toBeInTheDocument();
    expect(screen.getByText(/findings distribution by severity/i)).toBeInTheDocument();
    expect(methods.every((m) => m === 'GET')).toBe(true);
  });

  it('renders nullable scores as Unavailable without coercion, supports 0.0 score cleanly, and renders XSS safely', async () => {
    const incompleteSummary = makeSummary({
      is_stale: true,
      findings_truncated: true,
      scores: {
        health_score: null,
        architecture_score: 0,
        maintainability_score: null,
        security_score: null,
        is_complete_score: false,
        insufficient_evidence_reason: 'Ruff unavailable <script>alert(1)</script>',
        categories: [
          {
            category: 'security',
            score: null,
            weight: 0.4,
            status: 'insufficient_evidence',
            deduction_points: 0,
            factors: ['Ruff scanner unavailable <img src=x onerror=alert(1)>'],
            rationale: 'Missing Ruff diagnostics.',
          },
          {
            category: 'maintainability',
            score: null,
            weight: 0.35,
            status: 'insufficient_evidence',
            deduction_points: 0,
            factors: ['Ruff scanner unavailable'],
            rationale: 'Missing Ruff diagnostics.',
          },
          {
            category: 'architecture',
            score: 0,
            weight: 0.25,
            status: 'scored',
            deduction_points: 100,
            factors: ['ARCH001: capped -100.0 pts'],
            rationale: 'Computed from M3 architecture indicators.',
          },
        ],
        methodology_summary: 'Weighted 40/35/25 heuristic <script>xss()</script>.',
      },
      severity_counts: { critical: 0, high: 0, medium: 0, low: 0, info: 0, total: 0 },
      category_counts: { architecture: 0, quality: 0, security: 0, total: 0 },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-health')) {
        return jsonResponse(makeRepo('repo-health', 'edge-health-repo'));
      }
      if (url.endsWith('/repositories/repo-health/parse/status')) {
        return jsonResponse(PARSE_DONE);
      }
      if (url.endsWith('/repositories/repo-health/analysis/summary')) {
        return jsonResponse(incompleteSummary);
      }
      if (url.includes('/repositories/repo-health/analysis/findings')) {
        return jsonResponse(makeEmptyFindings());
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    renderAppAtRoute('/repos/repo-health/security?tab=analytics');

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /overall repository health score/i }),
      ).toBeInTheDocument();
    });

    // Null overall score displays Unavailable & never 0
    expect(
      screen.getByRole('img', { name: /overall repository health score: unavailable/i }),
    ).toBeInTheDocument();
    expect(screen.getByText('Incomplete Score')).toBeInTheDocument();
    expect(screen.getByText('Stale Analysis')).toBeInTheDocument();
    expect(screen.getByText(/findings collection truncated/i)).toBeInTheDocument();

    // True zero score (0.0) renders explicitly on Architecture card alongside progressbar
    const archProgress = screen.getByRole('progressbar', { name: /architecture score/i });
    expect(archProgress).toHaveAttribute('aria-valuenow', '0');
    expect(archProgress).toHaveAttribute('aria-valuetext', '0.0 out of 100');

    // Nullable categories show Insufficient Evidence cleanly
    expect(screen.getAllByText('Insufficient Evidence').length).toBeGreaterThanOrEqual(2);

    // Malicious XSS payloads rendered strictly as inert text
    expect(document.querySelector('script')).toBeNull();
    expect(
      screen.getByText(/Ruff unavailable <script>alert\(1\)<\/script>/i),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Ruff scanner unavailable <img src=x onerror=alert\(1\)>/i),
    ).toBeInTheDocument();
  });

  it('preserves active Findings filters when toggling between Findings and Health Analytics tabs', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-health')) {
        return jsonResponse(makeRepo('repo-health', 'tab-state-repo'));
      }
      if (url.endsWith('/repositories/repo-health/parse/status')) {
        return jsonResponse(PARSE_DONE);
      }
      if (url.endsWith('/repositories/repo-health/analysis/summary')) {
        return jsonResponse(makeSummary());
      }
      if (url.includes('/repositories/repo-health/analysis/findings')) {
        return jsonResponse(makeEmptyFindings());
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-health/security');

    await waitFor(() => {
      expect(screen.getByLabelText(/^severity$/i)).toBeInTheDocument();
    });

    await user.selectOptions(screen.getByLabelText(/^severity$/i), 'high');
    await user.click(screen.getByRole('button', { name: /apply filters/i }));
    await waitFor(() => {
      expect(screen.getByText('Severity: High')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /health analytics/i }));
    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /overall repository health score/i }),
      ).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /findings/i }));
    expect(screen.getByLabelText(/^severity$/i)).toHaveValue('high');
    expect(screen.getByText('Severity: High')).toBeInTheDocument();
  });

  it('shows honest empty health state on Overview when analysis has not run yet', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/repo-empty-health')) {
        return jsonResponse(makeRepo('repo-empty-health', 'no-analysis-repo'));
      }
      if (url.includes('/repositories/repo-empty-health/files')) {
        return jsonResponse({
          repository_id: 'repo-empty-health',
          total: 0,
          limit: 10,
          offset: 0,
          files: [],
        });
      }
      if (url.endsWith('/repositories/repo-empty-health/parse/status')) {
        return jsonResponse({ ...PARSE_DONE, repository_id: 'repo-empty-health' });
      }
      if (url.endsWith('/repositories/repo-empty-health/index/status')) {
        return jsonResponse({ ...INDEX_EMPTY, repository_id: 'repo-empty-health' });
      }
      if (url.endsWith('/repositories/repo-empty-health/analysis/summary')) {
        return jsonResponse(
          { detail: 'Not analyzed', error_code: 'repository_not_analyzed' },
          409,
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    renderAppAtRoute('/repos/repo-empty-health');

    await waitFor(() => {
      expect(screen.getByText(/static health score not yet computed/i)).toBeInTheDocument();
    });
    expect(
      screen.getByText(/missing health scores never imply the codebase is free of issues/i),
    ).toBeInTheDocument();
  });
});
