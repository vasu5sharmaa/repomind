import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  HealthResponse,
  RepositoryDetailResponse,
  RepositoryFilesResponse,
  RepositoryStructureResponse,
} from '../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.12.2',
  timestamp: '2026-12-05T07:00:00Z',
};

const MOCK_REPO: RepositoryDetailResponse = {
  id: 'repo-xyz',
  url: 'https://github.com/example/very-long-repository-name',
  owner: 'example',
  name: 'very-long-repository-name',
  default_branch: 'main',
  description: 'A real FastAPI-indexed repository with multi-language metadata.',
  status: 'ready',
  error_message: null,
  total_files: 42,
  total_size_bytes: 102_400,
  total_lines: 3_210,
  excluded_files_count: 5,
  excluded_reasons: { secret_pattern: 3, binary_file: 2 },
  languages: {
    TypeScript: { file_count: 25, size_bytes: 70_000, line_count: 2_100, percentage: 65.4 },
    Python: { file_count: 17, size_bytes: 32_400, line_count: 1_110, percentage: 34.6 },
  },
  important_files: ['backend/pyproject.toml', 'frontend/package.json'],
  created_at: '2026-12-05T07:00:00Z',
  updated_at: '2026-12-05T07:01:00Z',
};

const MOCK_FILES: RepositoryFilesResponse = {
  repository_id: 'repo-xyz',
  total: 42,
  limit: 20,
  offset: 0,
  files: [
    {
      path: 'frontend/src/App.tsx',
      name: 'App.tsx',
      extension: '.tsx',
      language: 'TypeScript',
      size_bytes: 1850,
      line_count: 54,
      is_important: false,
      sha256: 'abc123',
    },
  ],
};

const MOCK_STRUCTURE: RepositoryStructureResponse = {
  repository_id: 'repo-xyz',
  name: 'very-long-repository-name',
  total_files: 42,
  total_size_bytes: 102_400,
  structure: {
    name: 'very-long-repository-name',
    path: '',
    type: 'directory',
    children: [
      { name: 'backend', path: 'backend', type: 'directory' },
      { name: 'README.md', path: 'README.md', type: 'file' },
    ],
  },
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('OverviewPage, Placeholders, Mobile Nav, and 404', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows honest empty workspace state and live backend health on /', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse(MOCK_HEALTH)),
    );

    renderAppAtRoute('/');

    expect(
      screen.getByText(/no repository is selected in this workspace/i),
    ).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('3.12.2')).toBeInTheDocument();
      expect(screen.getByText('API ok')).toBeInTheDocument();
    });
  });

  it('loads real repository overview, files preview, and directory root tabs', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) {
          return jsonResponse(MOCK_HEALTH);
        }
        if (url.endsWith('/repositories/repo-xyz')) {
          return jsonResponse(MOCK_REPO);
        }
        if (url.includes('/repositories/repo-xyz/files')) {
          return jsonResponse(MOCK_FILES);
        }
        if (url.endsWith('/repositories/repo-xyz/structure')) {
          return jsonResponse(MOCK_STRUCTURE);
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-xyz');

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: 'example/very-long-repository-name' }),
      ).toBeInTheDocument();
    });

    const metricsRegion = screen.getByLabelText('Repository summary metrics');
    expect(within(metricsRegion).getByText('42')).toBeInTheDocument();
    expect(within(metricsRegion).getByText('3,210')).toBeInTheDocument();
    expect(within(metricsRegion).getByText('100 KB')).toBeInTheDocument();
    expect(within(metricsRegion).getByText('Scanned Files')).toBeInTheDocument();
    expect(within(metricsRegion).getByText('Scanned Size')).toBeInTheDocument();
    const importantLink = screen.getByRole('link', { name: 'backend/pyproject.toml' });
    expect(importantLink).toHaveAttribute(
      'href',
      '/repos/repo-xyz/explorer?file=backend%2Fpyproject.toml',
    );
    expect(screen.getByText('TypeScript')).toBeInTheDocument();

    await user.click(screen.getByRole('tab', { name: /scanned files preview/i }));
    await waitFor(() => {
      expect(screen.getByText('frontend/src/App.tsx')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('tab', { name: /directory root/i }));
    await waitFor(() => {
      expect(screen.getByText('backend')).toBeInTheDocument();
      expect(screen.getByText('README.md')).toBeInTheDocument();
    });
  });

  it('renders unanalyzed security route honestly without fabricating finding data', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) {
          return jsonResponse(MOCK_HEALTH);
        }
        if (url.endsWith('/repositories/repo-xyz')) {
          return jsonResponse(MOCK_REPO);
        }
        if (url.endsWith('/repositories/repo-xyz/parse/status')) {
          return jsonResponse({
            repository_id: 'repo-xyz',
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
          });
        }
        return jsonResponse({}, 404);
      }),
    );

    renderAppAtRoute('/repos/repo-xyz/security');

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: /security & code quality/i }),
      ).toBeInTheDocument();
      expect(
        screen.getByText(/repository ingestion is incomplete/i),
      ).toBeInTheDocument();
    });
  });

  it('supports mobile menu drawer and renders branded 404 on unknown routes', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse(MOCK_HEALTH)),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/does-not-exist');

    expect(
      screen.getByRole('heading', { name: /page not found/i }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /open navigation menu/i }));
    expect(
      screen.getByRole('dialog', { name: /workspace navigation menu/i }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /close navigation menu/i }));
    expect(
      screen.queryByRole('dialog', { name: /workspace navigation menu/i }),
    ).not.toBeInTheDocument();
  });
});
