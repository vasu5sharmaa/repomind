import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ApiClientError } from '../../api/client';
import type { RepositoryFileContentResponse } from '../../types/api';
import { SourceCodeViewer } from './SourceCodeViewer';

function makeContentResponse(
  overrides: Partial<RepositoryFileContentResponse> = {},
): RepositoryFileContentResponse {
  return {
    repository_id: 'repo-1',
    file_path: 'src/app.py',
    language: 'Python',
    size_bytes: 42,
    line_count: 3,
    sha256: 'deadbeef',
    content: 'def alpha():\n    return 1\n\n',
    truncated: false,
    ...overrides,
  };
}

describe('SourceCodeViewer', () => {
  it('renders malicious script and event-handler source strictly as inert text', () => {
    const malicious =
      '<script>window.__executed = true;</script>\n<img src="x" onerror="window.__xss=1" />\n';
    const { container } = render(
      <SourceCodeViewer
        filePath="web/xss.html"
        contentResponse={makeContentResponse({
          file_path: 'web/xss.html',
          language: 'HTML',
          content: malicious,
          line_count: 2,
          size_bytes: malicious.length,
        })}
      />,
    );

    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toContain('window.__executed = true;');
    expect(container.textContent).toContain('onerror="window.__xss=1"');
  });

  it('handles empty files cleanly', () => {
    render(
      <SourceCodeViewer
        filePath="pkg/__init__.py"
        contentResponse={makeContentResponse({
          file_path: 'pkg/__init__.py',
          content: '',
          size_bytes: 0,
          line_count: 0,
        })}
      />,
    );

    expect(screen.getByText(/this file is empty \(0 bytes, 0 lines\)/i)).toBeInTheDocument();
  });

  it('supports line jump, word wrap toggle, highlighted lines, and clipboard copy', async () => {
    const user = userEvent.setup();
    const writeText = vi
      .spyOn(navigator.clipboard, 'writeText')
      .mockResolvedValue(undefined);

    const onSelectLine = vi.fn();
    const source = 'line1\nline2\nline3\n';

    render(
      <SourceCodeViewer
        filePath="src/app.py"
        contentResponse={makeContentResponse({ content: source, line_count: 3 })}
        highlightedLine={2}
        onSelectLine={onSelectLine}
      />,
    );

    const highlightedRow = document.querySelector('[data-line-number="2"]');
    expect(highlightedRow).toHaveAttribute('data-highlighted', 'true');

    await user.click(screen.getByRole('button', { name: /toggle word wrap/i }));
    expect(screen.getByRole('button', { name: /toggle word wrap/i })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    const jumpInput = screen.getByLabelText(/jump to line number/i);
    await user.clear(jumpInput);
    await user.type(jumpInput, '3');
    await user.click(screen.getByRole('button', { name: /^go$/i }));
    expect(onSelectLine).toHaveBeenCalledWith(3);

    await user.click(screen.getByRole('button', { name: /copy source code/i }));
    expect(writeText).toHaveBeenCalledWith(source);
    expect(screen.getByText(/copied/i)).toBeInTheDocument();
  });

  it('renders clear error headings for 404, 409, 413, and 422 API errors', () => {
    const cases: Array<[number, string, RegExp]> = [
      [404, 'repository_file_not_found', /source file not found/i],
      [409, 'source_file_stale', /source file modified since ingestion/i],
      [413, 'repository_limit_exceeded', /file exceeds safe viewing size cap/i],
      [422, 'unsupported_source_file', /binary or unsupported source encoding/i],
    ];

    for (const [status, errorCode, expectedTitle] of cases) {
      const { unmount } = render(
        <SourceCodeViewer
          filePath="src/file.bin"
          error={
            new ApiClientError({
              status,
              errorCode,
              detail: `Error detail for ${status}`,
            })
          }
        />,
      );

      expect(screen.getByText(expectedTitle)).toBeInTheDocument();
      expect(screen.getByText(`HTTP ${status}`)).toBeInTheDocument();
      unmount();
    }
  });
});
