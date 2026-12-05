import { describe, expect, it } from 'vitest';
import { splitSourceLines, tokenizeSourceLines } from './syntaxHighlighter';

describe('syntaxHighlighter', () => {
  it('preserves exact line counts for LF, CRLF, empty lines, and trailing newlines', () => {
    expect(splitSourceLines('')).toEqual([]);
    expect(splitSourceLines('single')).toEqual(['single']);
    expect(splitSourceLines('one\ntwo\n')).toEqual(['one', 'two']);
    expect(splitSourceLines('one\r\ntwo\r\n')).toEqual(['one', 'two']);
    expect(splitSourceLines('a\n\nb\n')).toEqual(['a', '', 'b']);
  });

  it('tokenizes Python and HTML as non-HTML segment arrays without altering malicious text', () => {
    const htmlWithScript =
      '<div>\n  <script>window.__xss=true</script>\n  <img src="x" onerror="alert(1)" />\n</div>\n';
    const result = tokenizeSourceLines(htmlWithScript, 'HTML', 'public/index.html');

    expect(result.highlighted).toBe(true);
    expect(result.grammarKey).toBe('markup');
    expect(result.lines).toHaveLength(4);
    const reconstructed = result.lines
      .map((line) => line.map((seg) => seg.text).join(''))
      .join('\n');
    expect(reconstructed).toBe(
      '<div>\n  <script>window.__xss=true</script>\n  <img src="x" onerror="alert(1)" />\n</div>',
    );
  });

  it('falls back cleanly to plain text for unknown languages or oversized buffers', () => {
    const unknown = tokenizeSourceLines('alpha\nbeta\n', null, 'LICENSE');
    expect(unknown.highlighted).toBe(false);
    expect(unknown.lines).toHaveLength(2);

    const oversized = 'x'.repeat(260_000);
    const guarded = tokenizeSourceLines(oversized, 'Python', 'huge.py');
    expect(guarded.highlighted).toBe(false);
    expect(guarded.lines).toHaveLength(1);
  });
});
