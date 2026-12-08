import {
  AlertTriangle,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  FileCode2,
  Lock,
  ShieldAlert,
  Wrench,
} from 'lucide-react';
import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  buildFindingExplorerTarget,
  formatConfidenceLabel,
  formatFindingCategoryLabel,
  formatFindingSeverityLabel,
  formatFindingSourceLabel,
} from '../../lib/findingsUtils';
import { getTokenClassName, tokenizeSourceLines } from '../../lib/syntaxHighlighter';
import type { AnalysisFindingItem, FindingSeverity } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Card } from '../ui/Card';

export interface FindingCardProps {
  repositoryId: string;
  finding: AnalysisFindingItem;
  isStaleAnalysis: boolean;
}

function getSeverityBadgeVariant(
  severity: FindingSeverity | string,
): 'danger' | 'warning' | 'cyan' | 'neutral' {
  switch (severity) {
    case 'critical':
    case 'high':
      return 'danger';
    case 'medium':
      return 'warning';
    case 'low':
      return 'cyan';
    default:
      return 'neutral';
  }
}

export function FindingCard({ repositoryId, finding, isStaleAnalysis }: FindingCardProps) {
  const [expanded, setExpanded] = useState(false);

  const explorerUrl = buildFindingExplorerTarget(repositoryId, finding, isStaleAnalysis);
  const metadataEntries = Object.entries(finding.evidence.metadata ?? {});

  const tokenizedSnippet = useMemo(() => {
    if (!expanded || !finding.evidence.snippet) {
      return null;
    }
    return tokenizeSourceLines(finding.evidence.snippet, null, finding.file_path ?? '');
  }, [expanded, finding.evidence.snippet, finding.file_path]);

  return (
    <Card
      padding="none"
      className="overflow-hidden border-border-subtle transition-colors hover:border-border-strong"
    >
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((prev) => !prev)}
        className="flex w-full items-start justify-between gap-3 px-4 py-3 text-left transition-colors hover:bg-elevated/40"
      >
        <div className="min-w-0 flex-1 space-y-1.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant={getSeverityBadgeVariant(finding.severity)}>
              {formatFindingSeverityLabel(finding.severity)}
            </Badge>
            <Badge variant="violet">
              <span className="font-mono">{finding.rule_id}</span>
            </Badge>
            <Badge variant="neutral">{formatConfidenceLabel(finding.confidence)}</Badge>
            <Badge variant="neutral">{formatFindingCategoryLabel(finding.category)}</Badge>
            <Badge variant="cyan">{formatFindingSourceLabel(finding.source)}</Badge>
            {finding.evidence.redacted ? (
              <Badge variant="warning">
                <Lock className="h-3 w-3" aria-hidden="true" />
                <span>Redacted evidence</span>
              </Badge>
            ) : null}
          </div>

          <h3 className="break-words text-sm font-semibold text-ink">{finding.title}</h3>

          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-muted">
            <span className="inline-flex min-w-0 items-center gap-1.5 font-mono">
              <FileCode2 className="h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
              <span className="break-all">
                {finding.file_path ?? 'Repository-level finding (no single file path)'}
              </span>
            </span>
            {finding.line_start !== null ? (
              <span className="font-mono text-cyan-200">
                L{finding.line_start}
                {finding.line_end && finding.line_end > finding.line_start
                  ? `–L${finding.line_end}`
                  : ''}
              </span>
            ) : null}
            {finding.symbol_name ? (
              <span className="font-mono text-violet-200">{finding.symbol_name}</span>
            ) : null}
          </div>
        </div>

        <span className="mt-1 shrink-0 text-ink-subtle" aria-hidden="true">
          {expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        </span>
      </button>

      {expanded ? (
        <div className="space-y-3 border-t border-border-subtle bg-canvas/55 px-4 py-3 text-xs">
          <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-950/15 px-3 py-2 text-[11px] text-amber-100">
            <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-300" aria-hidden="true" />
            <span>
              Potential static-analysis finding requiring human review — not a confirmed exploitable
              vulnerability or automated code modification.
            </span>
          </div>

          <div className="space-y-1">
            <p className="font-semibold text-ink">Description</p>
            <p className="break-words leading-relaxed text-ink-muted">{finding.description}</p>
          </div>

          <div className="space-y-1 rounded-lg border border-border-subtle bg-surface/80 p-3">
            <p className="inline-flex items-center gap-1.5 font-semibold text-ink">
              <Wrench className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
              <span>Recommended Remediation</span>
            </p>
            <p className="break-words leading-relaxed text-ink-muted">{finding.remediation}</p>
          </div>

          {(finding.evidence.snippet ||
            finding.evidence.redacted ||
            finding.evidence.context_tags.length > 0 ||
            metadataEntries.length > 0) ? (
            <div className="space-y-2 rounded-lg border border-border-subtle bg-surface/80 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-semibold text-ink">Evidence &amp; Context</span>
                {finding.evidence.redacted ? (
                  <Badge variant="warning">
                    <Lock className="h-3 w-3" aria-hidden="true" />
                    <span>Sensitive values redacted</span>
                  </Badge>
                ) : null}
              </div>

              {finding.evidence.snippet && tokenizedSnippet ? (
                <div className="max-w-full overflow-x-auto rounded-lg border border-border-subtle bg-canvas p-2.5 font-mono text-[11px]">
                  <pre className="m-0">
                    <code>
                      {tokenizedSnippet.lines.map((segments, lineIdx) => (
                        <div key={lineIdx} className="whitespace-pre">
                          {segments.length === 0
                            ? ' '
                            : segments.map((segment, segIdx) => {
                                const tokenClass = getTokenClassName(segment.tokenType);
                                return tokenClass ? (
                                  <span key={segIdx} className={tokenClass}>
                                    {segment.text}
                                  </span>
                                ) : (
                                  <span key={segIdx}>{segment.text}</span>
                                );
                              })}
                        </div>
                      ))}
                    </code>
                  </pre>
                </div>
              ) : null}

              {finding.evidence.context_tags.length > 0 ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-ink-subtle">Tags:</span>
                  {finding.evidence.context_tags.map((tag) => (
                    <Badge key={tag} variant="neutral">
                      <span className="font-mono">{tag}</span>
                    </Badge>
                  ))}
                </div>
              ) : null}

              {metadataEntries.length > 0 ? (
                <dl className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                  {metadataEntries.map(([key, value]) => (
                    <div
                      key={key}
                      className="flex items-center justify-between gap-2 rounded border border-border-subtle bg-canvas/70 px-2.5 py-1 text-[11px]"
                    >
                      <dt className="font-mono text-ink-subtle">{key}</dt>
                      <dd className="break-all font-mono text-ink">{String(value)}</dd>
                    </div>
                  ))}
                </dl>
              ) : null}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            {explorerUrl ? (
              <Link
                to={explorerUrl}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-600 px-3 text-xs font-medium text-white transition-colors hover:bg-violet-500"
              >
                <span>Open in Explorer</span>
                <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            ) : isStaleAnalysis && finding.file_path ? (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-amber-200">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-300" aria-hidden="true" />
                <span>
                  Source navigation disabled while analysis is stale — refresh or rerun analysis on
                  Overview first.
                </span>
              </span>
            ) : (
              <span className="text-[11px] text-ink-subtle">
                No file-level source link available for this finding.
              </span>
            )}

            <span className="font-mono text-[11px] text-ink-subtle">Finding #{finding.id}</span>
          </div>
        </div>
      ) : null}
    </Card>
  );
}
