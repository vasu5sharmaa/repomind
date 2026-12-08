import { Check, Copy, ExternalLink, FileCode2 } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { buildExplorerTarget, formatSearchCitation } from '../../lib/searchUtils';
import { getTokenClassName, tokenizeSourceLines } from '../../lib/syntaxHighlighter';
import type { SemanticSearchResultItem } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

export interface SearchResultCardProps {
  repositoryId: string;
  item: SemanticSearchResultItem;
  rank: number;
}

export function SearchResultCard({ repositoryId, item, rank }: SearchResultCardProps) {
  const [copiedKind, setCopiedKind] = useState<'path' | 'citation' | null>(null);
  const copyTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const explorerTo = buildExplorerTarget(repositoryId, item.file_path, item.start_line);
  const tokenized = useMemo(
    () => tokenizeSourceLines(item.snippet, item.language, item.file_path),
    [item.snippet, item.language, item.file_path],
  );

  const copyText = async (value: string, kind: 'path' | 'citation') => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedKind(kind);
      if (copyTimerRef.current !== null) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        copyTimerRef.current = null;
        setCopiedKind(null);
      }, 2000);
    } catch {
      setCopiedKind(null);
    }
  };

  return (
    <Card
      padding="none"
      className="overflow-hidden border-border-subtle transition-colors hover:border-border-strong"
    >
      <div className="flex flex-col gap-3 border-b border-border-subtle bg-surface/90 px-4 py-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex h-5 min-w-[1.5rem] items-center justify-center rounded bg-elevated px-1.5 font-mono text-[11px] font-semibold text-ink-muted">
              #{rank}
            </span>
            <FileCode2 className="h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
            <span
              className="min-w-0 break-all font-mono text-xs font-semibold text-ink"
              title={item.file_path}
            >
              {item.file_path}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            {item.symbol_name ? (
              <Badge variant="violet">
                <span className="font-mono">{item.symbol_name}</span>
              </Badge>
            ) : null}
            {item.symbol_type ? <Badge variant="neutral">{item.symbol_type}</Badge> : null}
            <Badge variant="cyan">{item.language ?? 'Plain Text'}</Badge>
            <Badge variant="success">Score {item.score.toFixed(3)}</Badge>
            <span className="font-mono text-ink-muted">
              L{item.start_line}
              {item.end_line > item.start_line ? `–${item.end_line}` : ''}
            </span>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void copyText(item.file_path, 'path')}
            aria-label={`Copy path ${item.file_path}`}
          >
            {copiedKind === 'path' ? (
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                <span>Path copied</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5">
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy path</span>
              </span>
            )}
          </Button>

          <Button
            variant="secondary"
            size="sm"
            onClick={() => void copyText(formatSearchCitation(item), 'citation')}
            aria-label={`Copy citation ${formatSearchCitation(item)}`}
          >
            {copiedKind === 'citation' ? (
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                <span>Citation copied</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5">
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy citation</span>
              </span>
            )}
          </Button>

          <Link
            to={explorerTo}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-600 px-3 text-xs font-medium text-white shadow-sm transition-colors hover:bg-violet-500"
          >
            <span>Open in Explorer</span>
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      </div>

      <div className="max-h-72 w-full overflow-auto bg-canvas/95 font-mono text-xs leading-[22px]">
        <div className="min-w-full">
          {tokenized.lines.map((segments, lineIndex) => {
            const lineNumber = item.start_line + lineIndex;
            return (
              <div key={`${item.vector_id}-${lineNumber}`} className="flex min-w-full hover:bg-surface/60">
                <span className="w-12 shrink-0 select-none border-r border-border-subtle/70 px-2.5 text-right text-[11px] leading-[22px] text-ink-subtle">
                  {lineNumber}
                </span>
                <pre className="m-0 min-w-0 flex-1 whitespace-pre px-4 leading-[22px] text-ink">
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
    </Card>
  );
}
