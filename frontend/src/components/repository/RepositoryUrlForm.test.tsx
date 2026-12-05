import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderAppAtRoute } from '../../test/testUtils';
import type { HealthResponse, RepositoryDetailResponse } from '../../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.12.0',
  timestamp: '2026-12-05T07:00:00Z',
};

const MOCK_REPO: RepositoryDetailResponse = {
  id: 'repo-123',
  url: 'https://github.com/pallets/flask',
  owner: 'pallets',
  name: 'flask',
  default_branch: 'main',
  description: 'The Python micro framework for building web applications.',
  status: 'ready',
  error_message: null,
  total_files: 84,
  total_size_bytes: 512_000,
  total_lines: 12_400,
  excluded_files_count: 3,
  excluded_reasons: { binary_file: 2, lockfile: 1 },
  languages: {
    Python: { file_count: 70, size_bytes: 450_000, line_count: 11_000, percentage: 88.7 },
    Markdown: { file_count: 14, size_bytes: 62_000, line_count: 1_400, percentage: 11.3 },
  },
  important_files: ['pyproject.toml', 'README.md'],
  created_at: '2026-12-05T07:00:00Z',
  updated_at: '2026-12-05T07:00:05Z',
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('RepositoryUrlForm', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('rejects invalid repository URLs locally before calling fetch', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).includes('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      throw new Error(`Unexpected fetch to ${String(input)}`);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/');

    const input = screen.getByLabelText(/github repository url/i);
    await user.type(input, 'git@github.com:pallets/flask.git');
    await user.click(screen.getByRole('button', { name: /analyze repository/i }));

    expect(
      screen.getByText(/use a public https github url/i),
    ).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith(
      expect.stringContaining('/repositories/analyze'),
      expect.anything(),
    );
  });

  it('prevents duplicate submissions while in-flight and navigates on completion', async () => {
    let resolveAnalyze!: (response: Response) => void;
    let analyzeCalls = 0;

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return Promise.resolve(jsonResponse(MOCK_HEALTH));
      }
      if (url.endsWith('/repositories/analyze')) {
        analyzeCalls += 1;
        return new Promise<Response>((resolve) => {
          resolveAnalyze = resolve;
        });
      }
      if (url.endsWith('/repositories/repo-123')) {
        return Promise.resolve(jsonResponse(MOCK_REPO));
      }
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/');

    await user.type(
      screen.getByLabelText(/github repository url/i),
      'https://github.com/pallets/flask.git',
    );

    const submitButton = screen.getByRole('button', { name: /analyze repository/i });
    await user.click(submitButton);

    await waitFor(() => {
      expect(analyzeCalls).toBe(1);
      expect(screen.getByRole('button', { name: /analyzing/i })).toBeDisabled();
    });

    await user.click(screen.getByRole('button', { name: /analyzing/i }));
    expect(analyzeCalls).toBe(1);

    resolveAnalyze(jsonResponse(MOCK_REPO, 201));

    await waitFor(() => {
      expect(
        screen.getByRole('heading', { name: 'pallets/flask' }),
      ).toBeInTheDocument();
    });
  });

  it('surfaces backend API error responses cleanly inside ErrorPanel', async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/health')) {
        return jsonResponse(MOCK_HEALTH);
      }
      if (url.endsWith('/repositories/analyze')) {
        return jsonResponse(
          {
            detail: 'Repository clone already running for another request.',
            error_code: 'repository_already_in_progress',
          },
          409,
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal('fetch', fetchMock);

    const user = userEvent.setup();
    renderAppAtRoute('/');

    await user.type(
      screen.getByLabelText(/github repository url/i),
      'https://github.com/pallets/flask',
    );
    await user.click(screen.getByRole('button', { name: /analyze repository/i }));

    await waitFor(() => {
      expect(
        screen.getByText('Repository clone already running for another request.'),
      ).toBeInTheDocument();
      expect(screen.getByText('HTTP 409')).toBeInTheDocument();
    });
  });
});
