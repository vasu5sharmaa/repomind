import {
  Check,
  Copy,
  FileCode2,
  FolderTree,
  Hash,
  WrapText,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ApiClientError } from '../../api/client';
import { formatBytes, formatNumber } from '../../lib/format';
import {
  getTokenClassName,
  tokenizeSourceLines,
} from '../../lib/syntaxHighlighter';
import type { RepositoryFileContentResponse } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Skeleton } from '../ui/Skeleton';

const LINE_HEIGHT_PX = 22;
const VIRTUALIZE_THRESHOLD = 450;
const OVERSCAN_LINES = 30;
const FALLBACK_WINDOW_SIZE = 450;

export interface SourceCodeViewerProps {
  filePath: string | null;
  contentResponse?: RepositoryFileContentResponse;
  isLoading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  highlightedLine?: number | null;
  onSelectLine?: (lineNumber: number) => void;
  onOpenMobileFiles?: () => void;
}

function getErrorTitle(error: unknown): string {
  if (!(error instanceof ApiClientError)) {
    return 'Unable to load source file';
  }
  switch (error.status) {
    case 400:
      return 'Unsafe or invalid file path';
    case 404:
      return 'Source file not found';
    case 409:
      return error.errorCode === 'source_file_stale'
        ? 'Source file modified since ingestion'
        : 'Repository workspace unavailable';
    case 413:
      return 'File exceeds safe viewing size cap';
    case 422:
      return 'Binary or unsupported source encoding';
    default:
      return 'Unable to load source file';
  }
}

export function SourceCodeViewer({
  filePath,
  contentResponse,
  isLoading = false,
  error,
  onRetry,
  highlightedLine = null,
  onSelectLine,
  onOpenMobileFiles,
}: SourceCodeViewerProps) {
  const [wordWrap, setWordWrap] = useState(false);
  const [lineJumpInput, setLineJumpInput] = useState('');
  const [copyState, setCopyState] = useState<'idle' | 'copied' | 'failed'>('idle');
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(0);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const highlightedRowRef = useRef<HTMLDivElement | null>(null);

  const isMatchedContent =
    Boolean(contentResponse) &&
    Boolean(filePath) &&
    contentResponse?.file_path === filePath;

  const activeContent = isMatchedContent ? contentResponse : undefined;

  const tokenized = useMemo(() => {
    if (!activeContent) {
      return { lines: [], highlighted: false, grammarKey: null };
    }
    return tokenizeSourceLines(
      activeContent.content,
      activeContent.language,
      activeContent.file_path,
    );
  }, [activeContent]);

  // Reset copy feedback and jump box cleanly when switching files
  useEffect(() => {
    setCopyState('idle');
    setLineJumpInput(highlightedLine ? String(highlightedLine) : '');
  }, [filePath, highlightedLine]);

  // Track container height for viewport-based virtualization on huge files
  useEffect(() => {
    const el = scrollContainerRef.current;
    if (!el) {
      return;
    }
    const updateHeight = () => {
      setViewportHeight(el.clientHeight);
    };
    updateHeight();
    window.addEventListener('resize', updateHeight);
    return () => window.removeEventListener('resize', updateHeight);
  }, [activeContent?.file_path]);

  // Scroll highlighted line into view cleanly when selected or jumped
  useEffect(() => {
    if (!highlightedLine || !activeContent || highlightedLine > tokenized.lines.length) {
      return;
    }
    const container = scrollContainerRef.current;
    if (container && container.clientHeight > 0 && tokenized.lines.length > VIRTUALIZE_THRESHOLD && !wordWrap) {
      const targetTop = Math.max(
        0,
        (highlightedLine - 1) * LINE_HEIGHT_PX - container.clientHeight / 2,
      );
      container.scrollTop = targetTop;
      setScrollTop(targetTop);
    }
    highlightedRowRef.current?.scrollIntoView?.({ block: 'center' });
  }, [highlightedLine, activeContent, tokenized.lines.length, wordWrap]);

  const totalLines = tokenized.lines.length;
  const shouldVirtualize = !wordWrap && totalLines > VIRTUALIZE_THRESHOLD;

  const { startIndex, endIndex } = useMemo(() => {
    if (!shouldVirtualize) {
      return { startIndex: 0, endIndex: totalLines };
    }

    if (viewportHeight > 0) {
      const firstVisible = Math.floor(scrollTop / LINE_HEIGHT_PX);
      const visibleCount = Math.ceil(viewportHeight / LINE_HEIGHT_PX);
      return {
        startIndex: Math.max(0, firstVisible - OVERSCAN_LINES),
        endIndex: Math.min(totalLines, firstVisible + visibleCount + OVERSCAN_LINES),
      };
    }

    // Headless/JSDOM fallback when clientHeight == 0: center window around highlighted line
    const anchor = highlightedLine && highlightedLine >= 1 ? highlightedLine - 1 : 0;
    const half = Math.floor(FALLBACK_WINDOW_SIZE / 2);
    const start = Math.max(0, anchor - half);
    const end = Math.min(totalLines, start + FALLBACK_WINDOW_SIZE);
    return { startIndex: start, endIndex: end };
  }, [shouldVirtualize, totalLines, viewportHeight, scrollTop, highlightedLine]);

  const handleCopy = async () => {
    if (!activeContent) {
      return;
    }
    try {
      await navigator.clipboard.writeText(activeContent.content);
      setCopyState('copied');
      window.setTimeout(() => setCopyState('idle'), 2000);
    } catch {
      setCopyState('failed');
      window.setTimeout(() => setCopyState('idle'), 2500);
    }
  };

  const handleJumpSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const parsed = Number.parseInt(lineJumpInput.trim(), 10);
    if (!Number.isFinite(parsed) || parsed < 1 || totalLines === 0) {
      return;
    }
    const clampedLine = Math.min(parsed, totalLines);
    onSelectLine?.(clampedLine);
  };

  if (!filePath) {
    return (
      <Card padding="lg" className="flex min-h-[420px] flex-col items-center justify-center text-center">
        <FileCode2 className="h-10 w-10 text-ink-subtle" aria-hidden="true" />
        <h2 className="mt-3 text-base font-semibold text-ink">
          Select a source file to inspect
        </h2>
        <p className="mt-1 max-w-md text-xs text-ink-muted">
          Choose any scanned file from the directory tree to inspect its syntax-highlighted
          source code, line numbers, extracted symbols, and imports.
        </p>
        {onOpenMobileFiles ? (
          <Button
            variant="secondary"
            size="sm"
            onClick={onOpenMobileFiles}
            className="mt-4 lg:hidden"
          >
            <FolderTree className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
            Browse Files
          </Button>
        ) : null}
      </Card>
    );
  }

  return (
    <div className="flex min-w-0 flex-col overflow-hidden rounded-xl border border-border-subtle bg-surface/90">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border-subtle px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-2">
          {onOpenMobileFiles ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={onOpenMobileFiles}
              aria-label="Open file tree"
              className="shrink-0 lg:hidden"
            >
              <FolderTree className="h-3.5 w-3.5" aria-hidden="true" />
            </Button>
          ) : null}

          <div className="min-w-0">
            <p className="truncate font-mono text-xs font-semibold text-ink" title={filePath}>
              {filePath}
            </p>
            {activeContent ? (
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[11px] text-ink-muted">
                <Badge variant="cyan">{activeContent.language ?? 'Plain Text'}</Badge>
                <span>{formatBytes(activeContent.size_bytes)}</span>
                <span aria-hidden="true">·</span>
                <span>{formatNumber(activeContent.line_count)} lines</span>
                {!tokenized.highlighted && activeContent.content.length > 0 ? (
                  <>
                    <span aria-hidden="true">·</span>
                    <span>Plain text mode</span>
                  </>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {activeContent && totalLines > 0 ? (
            <form onSubmit={handleJumpSubmit} className="flex items-center gap-1">
              <div className="relative">
                <Hash
                  className="pointer-events-none absolute left-2 top-2 h-3.5 w-3.5 text-ink-subtle"
                  aria-hidden="true"
                />
                <input
                  type="number"
                  min={1}
                  max={totalLines}
                  value={lineJumpInput}
                  onChange={(event) => setLineJumpInput(event.target.value)}
                  placeholder="Line"
                  aria-label="Jump to line number"
                  className="h-8 w-20 rounded-lg border border-border-strong bg-canvas pl-6 pr-2 font-mono text-xs text-ink placeholder:text-ink-subtle"
                />
              </div>
              <Button type="submit" variant="secondary" size="sm">
                Go
              </Button>
            </form>
          ) : null}

          <Button
            variant={wordWrap ? 'primary' : 'secondary'}
            size="sm"
            onClick={() => setWordWrap((prev) => !prev)}
            aria-pressed={wordWrap}
            aria-label="Toggle word wrap"
          >
            <WrapText className="mr-1 inline h-3.5 w-3.5" aria-hidden="true" />
            Wrap
          </Button>

          <Button
            variant="secondary"
            size="sm"
            onClick={() => void handleCopy()}
            disabled={!activeContent}
            aria-label="Copy source code"
          >
            {copyState === 'copied' ? (
              <>
                <Check className="mr-1 inline h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                Copied
              </>
            ) : copyState === 'failed' ? (
              'Copy failed'
            ) : (
              <>
                <Copy className="mr-1 inline h-3.5 w-3.5" aria-hidden="true" />
                Copy
              </>
            )}
          </Button>
        </div>
      </div>

      {isLoading ? (
        <div className="space-y-2 p-5" role="status" aria-label="Loading source file">
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-4 w-5/6" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-3/4" />
          <Skeleton className="h-4 w-4/5" />
        </div>
      ) : error ? (
        <div className="p-4">
          <ErrorPanel
            title={getErrorTitle(error)}
            error={error}
            onRetry={onRetry}
          />
        </div>
      ) : activeContent ? (
        activeContent.content === '' ? (
          <div className="p-8 text-center text-xs text-ink-muted">
            This file is empty (0 bytes, 0 lines).
          </div>
        ) : (
          <div
            ref={scrollContainerRef}
            onScroll={(event) => {
              if (shouldVirtualize) {
                setScrollTop(event.currentTarget.scrollTop);
              }
            }}
            className="max-h-[65vh] min-h-[320px] w-full overflow-auto bg-canvas/95 font-mono text-xs leading-[22px]"
          >
            <div
              className="min-w-full"
              style={
                shouldVirtualize
                  ? { height: `${totalLines * LINE_HEIGHT_PX}px`, position: 'relative' }
                  : undefined
              }
            >
              <div
                style={
                  shouldVirtualize
                    ? {
                        position: 'absolute',
                        top: `${startIndex * LINE_HEIGHT_PX}px`,
                        left: 0,
                        right: 0,
                      }
                    : undefined
                }
              >
                {tokenized.lines.slice(startIndex, endIndex).map((segments, offsetIndex) => {
                  const lineNumber = startIndex + offsetIndex + 1;
                  const isHighlighted = highlightedLine === lineNumber;

                  return (
                    <div
                      key={lineNumber}
                      ref={isHighlighted ? highlightedRowRef : undefined}
                      data-line-number={lineNumber}
                      data-highlighted={isHighlighted ? 'true' : undefined}
                      className={`flex min-w-full ${
                        isHighlighted
                          ? 'border-l-2 border-cyan-400 bg-cyan-500/15'
                          : 'border-l-2 border-transparent hover:bg-surface/60'
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => onSelectLine?.(lineNumber)}
                        aria-label={`Line ${lineNumber}`}
                        className={`w-12 shrink-0 select-none border-r border-border-subtle/70 px-2.5 text-right text-[11px] leading-[22px] ${
                          isHighlighted ? 'font-semibold text-cyan-300' : 'text-ink-subtle hover:text-ink-muted'
                        }`}
                      >
                        {lineNumber}
                      </button>

                      <pre
                        className={`m-0 min-w-0 flex-1 px-4 leading-[22px] text-ink ${
                          wordWrap ? 'whitespace-pre-wrap break-words' : 'whitespace-pre'
                        }`}
                      >
                        {segments.length === 0
                          ? '\u00A0'
                          : segments.map((segment, segIndex) => {
                              const tokenClass = getTokenClassName(segment.tokenType);
                              return tokenClass ? (
                                <span key={segIndex} className={tokenClass}>
                                  {segment.text}
                                </span>
                              ) : (
                                <span key={segIndex}>{segment.text}</span>
                              );
                            })}
                      </pre>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        )
      ) : null}
    </div>
  );
}
