import { AlertTriangle, ArrowUpRight, Network, ShieldAlert } from 'lucide-react';
import { Link } from 'react-router-dom';
import { ApiClientError } from '../../api/client';
import {
  formatCoveragePercent,
  formatScoreCategoryTitle,
  formatScoreValue,
  getOrderedCategoryDetails,
  getScorePresentation,
} from '../../lib/healthUtils';
import {
  useAnalysisSummaryQuery,
  useParseStatusQuery,
} from '../../hooks/useRepositoryQueries';
import { formatNumber } from '../../lib/format';
import type { RepositoryDetailResponse } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Skeleton } from '../ui/Skeleton';
import { HealthScoreGauge } from './HealthScoreGauge';

export interface RepositoryHealthOverviewCardProps {
  repository: RepositoryDetailResponse;
}

export function RepositoryHealthOverviewCard({ repository }: RepositoryHealthOverviewCardProps) {
  const isIngestCompleted = repository.status === 'completed';
  const parseStatusQuery = useParseStatusQuery(repository.id, isIngestCompleted);
  const parseStatus = parseStatusQuery.data;
  const isParseCompleted = Boolean(isIngestCompleted && parseStatus?.status === 'completed');

  const summaryQuery = useAnalysisSummaryQuery(repository.id, isParseCompleted);
  const rawSummary = summaryQuery.data;
  const summary =
    rawSummary && rawSummary.repository_id === repository.id && rawSummary.status === 'completed'
      ? rawSummary
      : undefined;

  const summaryError = summaryQuery.isError ? summaryQuery.error : null;
  const isNotAnalyzed =
    summaryError instanceof ApiClientError &&
    summaryError.errorCode === 'repository_not_analyzed';
  const isInProgress =
    (summaryError instanceof ApiClientError &&
      summaryError.errorCode === 'analysis_in_progress') ||
    rawSummary?.status === 'pending' ||
    rawSummary?.status === 'running';

  return (
    <Card className="space-y-4">
      <CardHeader
        title="Repository Health Overview"
        description="Explainable static health indicators from active M6 analysis"
        action={
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to={`/repos/${encodeURIComponent(repository.id)}/architecture`}
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2.5 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
            >
              <Network className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
              <span>Architecture</span>
            </Link>
            <Link
              to={`/repos/${encodeURIComponent(repository.id)}/security?tab=analytics`}
              className="inline-flex h-8 items-center gap-1 rounded-lg border border-violet-500/50 bg-violet-600 px-2.5 text-xs font-medium text-white transition-colors hover:bg-violet-500"
            >
              <span>Detailed Analytics</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        }
      />

      {!isIngestCompleted || parseStatusQuery.isLoading || !isParseCompleted || isNotAnalyzed ? (
        <div className="flex flex-col gap-2 rounded-lg border border-dashed border-border-strong bg-canvas/55 p-4 text-xs sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-semibold text-ink">
                {!isIngestCompleted
                  ? 'Complete repository ingestion before static health scoring'
                  : !isParseCompleted
                    ? 'Run Stage 2 AST parsing and Stage 4 static analysis for health scoring'
                    : 'Static health score not yet computed'}
              </p>
              <p className="text-ink-muted">
                Use the Analysis Pipeline controls above to parse and run static analysis on demand.
                Missing health scores never imply the codebase is free of issues.
              </p>
            </div>
          </div>
        </div>
      ) : summaryQuery.isLoading ? (
        <div className="flex items-center gap-4" role="status" aria-label="Loading health overview">
          <Skeleton className="h-24 w-24 rounded-full" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-48" />
            <Skeleton className="h-4 w-full" />
          </div>
        </div>
      ) : isInProgress ? (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-cyan-500/35 bg-cyan-950/20 p-3 text-xs">
          <p className="text-cyan-100">
            Static analysis is currently running — refresh once completed to view health scores.
          </p>
          <Button variant="secondary" size="sm" onClick={() => void summaryQuery.refetch()}>
            Refresh
          </Button>
        </div>
      ) : summaryError ? (
        <ErrorPanel
          title="Could not load repository health overview"
          error={summaryError}
          onRetry={() => void summaryQuery.refetch()}
        />
      ) : summary ? (
        <div className="space-y-3">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-center">
            <HealthScoreGauge score={summary.scores.health_score} compact />

            <div className="min-w-0 flex-1 space-y-2.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge variant={summary.is_stale ? 'warning' : 'cyan'}>
                  {summary.is_stale ? 'Stale' : 'Current'}
                </Badge>
                <Badge variant={summary.scores.is_complete_score ? 'success' : 'warning'}>
                  {summary.scores.is_complete_score ? 'Complete Score' : 'Incomplete Score'}
                </Badge>
                <Badge variant={summary.coverage.is_complete_coverage ? 'success' : 'warning'}>
                  {summary.coverage.is_complete_coverage
                    ? 'Complete Coverage'
                    : `Partial Coverage (${formatCoveragePercent(summary.coverage)})`}
                </Badge>
                <span className="font-mono text-[11px] text-ink-subtle">
                  {formatNumber(summary.severity_counts.total)} findings · run{' '}
                  {summary.analysis_run_id.slice(0, 8)}
                </span>
              </div>

              <div className="grid grid-cols-1 gap-2 lg:grid-cols-3">
                {getOrderedCategoryDetails(summary.scores).map((cat) => {
                  const tone = getScorePresentation(cat.score);
                  return (
                    <div
                      key={cat.category}
                      className="rounded-lg border border-border-subtle bg-canvas/65 px-3 py-2 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <span className="text-ink-muted">
                          {formatScoreCategoryTitle(cat.category)}
                        </span>
                        <Badge variant={tone.badgeVariant}>
                          {cat.score !== null ? formatScoreValue(cat.score) : 'Unavailable'}
                        </Badge>
                      </div>
                    </div>
                  );
                })}
              </div>

              {summary.scores.insufficient_evidence_reason ? (
                <p className="flex items-start gap-1.5 text-[11px] text-amber-200">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                  <span className="break-words">{summary.scores.insufficient_evidence_reason}</span>
                </p>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </Card>
  );
}
