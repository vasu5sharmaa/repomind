import { Check, ChevronDown, ChevronRight, Copy, ExternalLink, FileCode2 } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { formatQaCitation } from '../../lib/qaUtils';
import { buildExplorerTarget } from '../../lib/searchUtils';
import { getTokenClassName, tokenizeSourceLines } from '../../lib/syntaxHighlighter';
import type { QaCitationItem } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';

export interface QaCitationCardProps {
  repositoryId: string;
  citation: QaCitationItem;
  isFocused?: boolean;
  isHistoricalGeneration?: boolean;
}

export function QaCitationCard({
  repositoryId,
  citation,
  isFocused = false,
  isHistoricalGeneration = false,
}: QaCitationCardProps) {
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (isFocused) {
      setExpanded(true);
    }
  }, [isFocused]);

  const tokenized = useMemo(() => {
    if (!expanded) {
      return null;
    }
    return tokenizeSourceLines(citation.snippet, citation.language, citation.file_path);
  }, [expanded, citation.snippet, citation.language, citation.file_path]);

  const explorerTo = buildExplorerTarget(
    repositoryId,
    citation.file_path,
    citation.start_line,
  );
  const citationLabel = formatQaCitation(citation);

  const handleCopyCitation = async () => {
    try {
      await navigator.clipboard.writeText(citationLabel);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div
      data-evidence-id={citation.evidence_id}
      className={`overflow-hidden rounded-lg border transition-colors ${
        isFocused
          ? 'border-cyan-400/70 bg-cyan-950/15'
          : 'border-border-subtle bg-canvas/70'
      }`}
    >
      <div className="flex flex-col gap-2 px-3 py-2.5 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="cyan">
              <span className="font-mono font-semibold">{citation.evidence_id}</span>
            </Badge>
            <FileCode2 className="h-3.5 w-3.5 shrink-0 text-violet-300" aria-hidden="true" />
            <span
              className="min-w-0 break-all font-mono text-xs font-medium text-ink"
              title={citation.file_path}
            >
              {citation.file_path}
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
            <span className="font-mono text-ink-muted">
              L{citation.start_line}
              {citation.end_line > citation.start_line ? `–${citation.end_line}` : ''}
            </span>
            {citation.symbol_name ? (
              <Badge variant="violet">
                <span className="font-mono">{citation.symbol_name}</span>
              </Badge>
            ) : null}
            {citation.symbol_type ? <Badge variant="neutral">{citation.symbol_type}</Badge> : null}
            {citation.language ? <Badge variant="neutral">{citation.language}</Badge> : null}
            <Badge variant="success">Score {citation.score.toFixed(3)}</Badge>
          </div>
        </div>

        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setExpanded((prev) => !prev)}
            aria-expanded={expanded}
            aria-label={`${expanded ? 'Hide' : 'Show'} snippet for ${citation.evidence_id}`}
          >
            <span className="inline-flex items-center gap-1">
              {expanded ? (
                <ChevronDown className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              <span>{expanded ? 'Hide snippet' : 'Snippet'}</span>
            </span>
          </Button>

          <Button
            variant="secondary"
            size="sm"
            onClick={() => void handleCopyCitation()}
            aria-label={`Copy citation ${citation.evidence_id}`}
          >
            {copied ? (
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                <span>Copied</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5">
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy</span>
              </span>
            )}
          </Button>

          <Link
            to={explorerTo}
            title={
              isHistoricalGeneration
                ? 'Opens current scanned source (historical snapshot viewer is not stored)'
                : undefined
            }
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-violet-500/50 bg-violet-600 px-2.5 text-xs font-medium text-white transition-colors hover:bg-violet-500"
          >
            <span>Open in Explorer</span>
            <ExternalLink className="h-3 w-3" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {isHistoricalGeneration ? (
        <div className="border-t border-amber-500/25 bg-amber-950/15 px-3 py-1.5 text-[11px] text-amber-200">
          Cited from earlier generation{' '}
          <span className="font-mono">{citation.generation_id.slice(0, 8)}</span> — Open in Explorer
          displays the current scanned source.
        </div>
      ) : null}

      {expanded && tokenized ? (
        <div className="max-h-56 w-full overflow-auto border-t border-border-subtle bg-canvas/95 font-mono text-xs leading-[22px]">
          <div className="min-w-full">
            {tokenized.lines.map((segments, lineIndex) => {
              const lineNumber = citation.start_line + lineIndex;
              return (
                <div
                  key={`${citation.evidence_id}-${lineNumber}`}
                  className="flex min-w-full hover:bg-surface/60"
                >
                  <span className="w-11 shrink-0 select-none border-r border-border-subtle/70 px-2 text-right text-[11px] leading-[22px] text-ink-subtle">
                    {lineNumber}
                  </span>
                  <pre className="m-0 min-w-0 flex-1 whitespace-pre px-3 leading-[22px] text-ink">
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
      ) : null}
    </div>
  );
}
