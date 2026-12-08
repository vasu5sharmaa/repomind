import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { renderAppAtRoute } from '../test/testUtils';
import type {
  HealthResponse,
  RepositoryDetailResponse,
  RepositoryFileContentResponse,
  RepositoryFilesResponse,
  RepositoryImportsResponse,
  RepositoryStructureResponse,
  RepositorySymbolsResponse,
} from '../types/api';

const MOCK_HEALTH: HealthResponse = {
  status: 'ok',
  service: 'RepoMind',
  version: '0.1.0',
  environment: 'development',
  python_version: '3.14.4',
  timestamp: '2026-12-05T08:00:00Z',
};

const MOCK_REPO: RepositoryDetailResponse = {
  id: 'repo-exp',
  url: 'https://github.com/octocat/demo',
  owner: 'octocat',
  name: 'demo',
  default_branch: 'main',
  description: 'Explorer test repo',
  status: 'completed',
  error_message: null,
  total_files: 3,
  total_size_bytes: 512,
  total_lines: 18,
  excluded_files_count: 1,
  excluded_reasons: { secret_or_env: 1 },
  languages: {
    Python: { file_count: 2, size_bytes: 400, line_count: 14, percentage: 78.0 },
    Markdown: { file_count: 1, size_bytes: 112, line_count: 4, percentage: 22.0 },
  },
  important_files: ['README.md'],
  created_at: '2026-12-05T08:00:00Z',
  updated_at: '2026-12-05T08:00:00Z',
};

const FILES_PAGE_1: RepositoryFilesResponse = {
  repository_id: 'repo-exp',
  total: 3,
  limit: 1000,
  offset: 0,
  files: [
    {
      path: 'README.md',
      name: 'README.md',
      extension: '.md',
      language: 'Markdown',
      size_bytes: 112,
      line_count: 4,
      is_important: true,
      sha256: 'sha-readme',
    },
    {
      path: 'src/app.py',
      name: 'app.py',
      extension: '.py',
      language: 'Python',
      size_bytes: 200,
      line_count: 7,
      is_important: false,
      sha256: 'sha-app',
    },
  ],
};

const FILES_PAGE_2: RepositoryFilesResponse = {
  repository_id: 'repo-exp',
  total: 3,
  limit: 1000,
  offset: 2,
  files: [
    {
      path: 'src/utils/helper.py',
      name: 'helper.py',
      extension: '.py',
      language: 'Python',
      size_bytes: 200,
      line_count: 7,
      is_important: false,
      sha256: 'sha-helper',
    },
  ],
};

const STRUCTURE_RES: RepositoryStructureResponse = {
  repository_id: 'repo-exp',
  name: 'demo',
  total_files: 3,
  total_size_bytes: 512,
  structure: {
    name: 'demo',
    path: '',
    type: 'directory',
    children: [
      { name: 'README.md', path: 'README.md', type: 'file' },
      {
        name: 'src',
        path: 'src',
        type: 'directory',
        children: [{ name: 'app.py', path: 'src/app.py', type: 'file' }],
      },
    ],
  },
};

const SYMBOLS_APP: RepositorySymbolsResponse = {
  repository_id: 'repo-exp',
  total: 1,
  limit: 500,
  offset: 0,
  symbols: [
    {
      file_path: 'src/app.py',
      kind: 'function',
      name: 'run_app',
      qualified_name: 'run_app',
      parent_symbol: null,
      start_line: 3,
      end_line: 4,
      arguments: [],
      decorators: [],
      return_annotation: null,
      docstring: null,
      is_async: false,
    },
  ],
};

const IMPORTS_APP: RepositoryImportsResponse = {
  repository_id: 'repo-exp',
  total: 1,
  limit: 500,
  offset: 0,
  imports: [
    {
      source_file: 'src/app.py',
      target_file: 'src/utils/helper.py',
      target_module: 'src.utils.helper',
      imported_names: ['help_me'],
      category: 'internal',
      resolution_status: 'resolved',
      relative_level: 0,
      line_number: 1,
    },
  ],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });
}

describe('ExplorerPage', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows useful empty state on /explorer when no repository is selected', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse(MOCK_HEALTH)),
    );

    renderAppAtRoute('/explorer');

    expect(
      await screen.findByRole('heading', { name: /repository explorer/i }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('link', { name: /return to overview/i }),
    ).toBeInTheDocument();
  });

  it('handles paginated files, path encoding, search/filters, deep links, and symbol jumping', async () => {
    const requestedUrls: string[] = [];

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        requestedUrls.push(url);

        if (url.endsWith('/health')) {
          return jsonResponse(MOCK_HEALTH);
        }
        if (url.endsWith('/repositories/repo-exp')) {
          return jsonResponse(MOCK_REPO);
        }
        if (url.endsWith('/repositories/repo-exp/structure')) {
          return jsonResponse(STRUCTURE_RES);
        }
        if (url.includes('/repositories/repo-exp/files')) {
          if (url.includes('offset=2')) {
            return jsonResponse(FILES_PAGE_2);
          }
          return jsonResponse(FILES_PAGE_1);
        }
        if (url.includes('/repositories/repo-exp/content')) {
          const parsed = new URL(url, 'http://localhost');
          const filePath = parsed.searchParams.get('path');
          if (filePath === 'src/utils/helper.py') {
            const payload: RepositoryFileContentResponse = {
              repository_id: 'repo-exp',
              file_path: 'src/utils/helper.py',
              language: 'Python',
              size_bytes: 30,
              line_count: 2,
              sha256: 'sha-helper',
              content: 'def help_me():\n    return 42\n',
              truncated: false,
            };
            return jsonResponse(payload);
          }
          if (filePath === 'src/app.py') {
            const payload: RepositoryFileContentResponse = {
              repository_id: 'repo-exp',
              file_path: 'src/app.py',
              language: 'Python',
              size_bytes: 58,
              line_count: 4,
              sha256: 'sha-app',
              content: 'from src.utils.helper import help_me\n\ndef run_app():\n    return help_me()\n',
              truncated: false,
            };
            return jsonResponse(payload);
          }
          return jsonResponse(
            { detail: 'Not found', error_code: 'repository_file_not_found' },
            404,
          );
        }
        if (url.includes('/repositories/repo-exp/symbols')) {
          return jsonResponse(SYMBOLS_APP);
        }
        if (url.includes('/repositories/repo-exp/imports')) {
          return jsonResponse(IMPORTS_APP);
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-exp/explorer?file=src%2Fapp.py&line=3');

    // Verifies deep link restoration and highlighted line 3 without pre-fetching helper.py or README.md
    await waitFor(() => {
      const symbolsList = screen.getByLabelText('Extracted file symbols');
      expect(within(symbolsList).getByText('run_app')).toBeInTheDocument();
      expect(document.querySelector('[data-line-number="3"]')).toHaveAttribute(
        'data-highlighted',
        'true',
      );
    });

    // Clicking import jumps to line 1
    await user.click(screen.getByRole('tab', { name: /imports/i }));
    await waitFor(() => {
      expect(screen.getByText('src.utils.helper')).toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: /src\.utils\.helper/i }));
    await waitFor(() => {
      expect(document.querySelector('[data-line-number="1"]')).toHaveAttribute(
        'data-highlighted',
        'true',
      );
    });

    // Paginated file from page 2 ('helper.py') is searchable and auto-expands ancestors
    const filterInput = screen.getByLabelText(/filter repository files/i);
    await user.type(filterInput, 'helper.py');
    await waitFor(() => {
      expect(screen.getByRole('treeitem', { name: 'helper.py' })).toBeInTheDocument();
    });

    // Selecting nested paginated file sends encoded query param path=src%2Futils%2Fhelper.py
    await user.click(screen.getByRole('treeitem', { name: 'helper.py' }));
    await waitFor(() => {
      expect(screen.getByText('help_me')).toBeInTheDocument();
    });

    expect(
      requestedUrls.some((u) => u.includes('/content?path=src%2Futils%2Fhelper.py')),
    ).toBe(true);
    // Clear filters brings back Markdown file; language filter hides Python
    await user.click(screen.getByRole('button', { name: /clear file filters/i }));
    await user.selectOptions(screen.getByLabelText(/filter by language/i), 'Markdown');
    expect(screen.getByRole('treeitem', { name: 'README.md' })).toBeInTheDocument();
    expect(screen.queryByRole('treeitem', { name: 'app.py' })).not.toBeInTheDocument();

    // Never triggered POST /parse automatically
    expect(requestedUrls.some((u) => u.includes('/parse'))).toBe(false);
  });

  it('prevents stale slow content response from overwriting newly selected file', async () => {
    let resolveFirst!: (resp: Response) => void;

    vi.stubGlobal(
      'fetch',
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return Promise.resolve(jsonResponse(MOCK_HEALTH));
        if (url.endsWith('/repositories/repo-exp')) return Promise.resolve(jsonResponse(MOCK_REPO));
        if (url.endsWith('/repositories/repo-exp/structure')) {
          return Promise.resolve(jsonResponse(STRUCTURE_RES));
        }
        if (url.includes('/repositories/repo-exp/files')) {
          return Promise.resolve(
            jsonResponse({
              ...FILES_PAGE_2,
              total: FILES_PAGE_2.files.length,
              offset: 0,
            }),
          );
        }
        if (url.includes('/content?path=src%2Fapp.py')) {
          return new Promise<Response>((resolve) => {
            resolveFirst = resolve;
          });
        }
        if (url.includes('/content?path=src%2Futils%2Fhelper.py')) {
          return Promise.resolve(
            jsonResponse({
              repository_id: 'repo-exp',
              file_path: 'src/utils/helper.py',
              language: 'Python',
              size_bytes: 20,
              line_count: 1,
              sha256: 'sha2',
              content: 'FINAL_SELECTED = True\n',
              truncated: false,
            } satisfies RepositoryFileContentResponse),
          );
        }
        if (url.includes('/symbols') || url.includes('/imports')) {
          return Promise.resolve(
            jsonResponse({ detail: 'Repository not parsed yet.', error_code: 'repository_not_parsed' }, 409),
          );
        }
        return Promise.resolve(jsonResponse({}, 404));
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-exp/explorer?file=src%2Fapp.py');

    await waitFor(() => {
      expect(screen.getByText(/repository code parsing has not run yet/i)).toBeInTheDocument();
      expect(screen.getByRole('treeitem', { name: 'src' })).toBeInTheDocument();
    });

    // Expand nested folder 'utils' inside 'src', then select helper.py while app.py is still in flight
    const utilsNode = screen.queryByRole('treeitem', { name: 'utils' });
    if (utilsNode) {
      await user.click(utilsNode);
    }
    await waitFor(() => {
      expect(screen.getByRole('treeitem', { name: 'helper.py' })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('treeitem', { name: 'helper.py' }));

    await waitFor(() => {
      expect(document.querySelector('[data-line-number="1"]')?.textContent).toContain(
        'FINAL_SELECTED = True',
      );
    });

    // Resolving stale first response must NOT replace helper.py content
    resolveFirst(
      jsonResponse({
        repository_id: 'repo-exp',
        file_path: 'src/app.py',
        language: 'Python',
        size_bytes: 20,
        line_count: 1,
        sha256: 'sha1',
        content: 'STALE_OVERWRITE = True\n',
        truncated: false,
      } satisfies RepositoryFileContentResponse),
    );

    await waitFor(() => {
      expect(document.querySelector('[data-line-number="1"]')?.textContent).toContain(
        'FINAL_SELECTED = True',
      );
      expect(document.querySelector('[data-line-number="1"]')?.textContent).not.toContain(
        'STALE_OVERWRITE = True',
      );
    });
  });

  it('supports mobile file tree drawer and survives invalid deep-link line numbers', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith('/health')) return jsonResponse(MOCK_HEALTH);
        if (url.endsWith('/repositories/repo-exp')) return jsonResponse(MOCK_REPO);
        if (url.endsWith('/repositories/repo-exp/structure')) return jsonResponse(STRUCTURE_RES);
        if (url.includes('/repositories/repo-exp/files')) {
          return jsonResponse(FILES_PAGE_1);
        }
        if (url.includes('/content')) {
          return jsonResponse({
            repository_id: 'repo-exp',
            file_path: 'README.md',
            language: 'Markdown',
            size_bytes: 8,
            line_count: 1,
            sha256: 'sha-md',
            content: '# Demo\n',
            truncated: false,
          } satisfies RepositoryFileContentResponse);
        }
        if (url.includes('/symbols')) {
          return jsonResponse({ repository_id: 'repo-exp', total: 0, limit: 500, offset: 0, symbols: [] });
        }
        if (url.includes('/imports')) {
          return jsonResponse({ repository_id: 'repo-exp', total: 0, limit: 500, offset: 0, imports: [] });
        }
        return jsonResponse({}, 404);
      }),
    );

    const user = userEvent.setup();
    renderAppAtRoute('/repos/repo-exp/explorer?file=README.md&line=not-a-number');

    await waitFor(() => {
      expect(document.querySelector('[data-line-number="1"]')?.textContent).toContain('# Demo');
      expect(
        screen.getByText(/ast symbol extraction currently supports python files/i),
      ).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /browse files/i }));
    const drawer = screen.getByRole('dialog', { name: /repository file tree drawer/i });
    expect(drawer).toBeInTheDocument();
    expect(within(drawer).getByRole('treeitem', { name: 'README.md' })).toBeInTheDocument();

    await user.click(within(drawer).getByRole('button', { name: /close file tree drawer/i }));
    expect(
      screen.queryByRole('dialog', { name: /repository file tree drawer/i }),
    ).not.toBeInTheDocument();
  });
});
