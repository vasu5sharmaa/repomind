import {
  AlertTriangle,
  ArrowLeft,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Clock,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ApiClientError } from '../api/client';
import { HealthAnalyticsPanel } from '../components/health/HealthAnalyticsPanel';
import { AppShell } from '../components/layout/AppShell';
import { AnalysisCoverageCard } from '../components/security/AnalysisCoverageCard';
import { FindingCard } from '../components/security/FindingCard';
import { FindingsFilterBar } from '../components/security/FindingsFilterBar';
import { FindingsSummaryBar } from '../components/security/FindingsSummaryBar';
import { Badge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ErrorPanel } from '../components/ui/ErrorPanel';
import { Skeleton } from '../components/ui/Skeleton';
import { Tabs } from '../components/ui/Tabs';
import {
  normalizeFindingsQueryParams,
  useAnalysisFindingsQuery,
  useAnalysisSummaryQuery,
  useParseStatusQuery,
  useRepositoryQuery,
} from '../hooks/useRepositoryQueries';
import type { NormalizedFindingsQueryParams } from '../hooks/useRepositoryQueries';
import {
  DEFAULT_FINDINGS_LIMIT,
  formatFindingsRange,
  validateFindingsFilters,
} from '../lib/findingsUtils';
import type { FindingsFilterDraft } from '../lib/findingsUtils';
import { formatNumber, formatTimestamp } from '../lib/format';
import { formatScoreValue } from '../lib/healthUtils';
import type { FindingCategory } from '../types/api';

const INITIAL_DRAFT: FindingsFilterDraft = {
  category: '',
  severity: '',
  source: '',
  filePath: '',
  ruleId: '',
  limit: DEFAULT_FINDINGS_LIMIT,
};

const INITIAL_PARAMS: NormalizedFindingsQueryParams = normalizeFindingsQueryParams({
  limit: DEFAULT_FINDINGS_LIMIT,
  offset: 0,
});

function GlobalSecurityEmptyState() {
  const navigate = useNavigate();
  const [repoIdInput, setRepoIdInput] = useState('');

  const handleOpenRepo = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = repoIdInput.trim();
    if (!trimmed) {
      return;
    }
    navigate(`/repos/${encodeURIComponent(trimmed)}/security`);
  };

  return (
    <Card padding="lg" className="mx-auto max-w-2xl">
      <div className="flex flex-col items-start gap-4">
        <div className="flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-amber-500/35 bg-amber-500/15 text-amber-300">
            <ShieldAlert className="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-ink">
              Security &amp; Code Quality Dashboard
            </h1>
            <p className="mt-1 text-sm text-ink-muted">
              Review static security, code quality, architecture findings, and scanner coverage
              produced by RepoMind without executing repository code.
            </p>
          </div>
        </div>

        <div className="w-full space-y-2 rounded-lg border border-border-subtle bg-canvas/60 p-4 text-xs leading-relaxed text-ink-muted">
          <p className="font-semibold text-ink">How static analysis findings work:</p>
          <ol className="list-inside list-decimal space-y-1">
            <li>Ingest a public GitHub repository on Overview.</li>
            <li>Run Stage 2 Python AST parsing cleanly on Windows or WSL2.</li>
            <li>Trigger Stage 4 Static Analysis to inspect findings, remediation, and coverage.</li>
          </ol>
        </div>

        <form onSubmit={handleOpenRepo} className="flex w-full flex-col gap-2 sm:flex-row">
          <input
            type="text"
            value={repoIdInput}
            onChange={(event) => setRepoIdInput(event.target.value)}
            placeholder="Or enter an analyzed repository UUID..."
            aria-label="Repository ID"
            className="h-9 min-w-0 flex-1 rounded-lg border border-border-strong bg-canvas px-3 font-mono text-xs text-ink placeholder:text-ink-subtle"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={!repoIdInput.trim()}>
            Open Security Dashboard
          </Button>
        </form>

        <Link
          to="/"
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-600 px-3.5 text-xs font-medium text-white transition-colors hover:bg-violet-500"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Go to Repository Overview</span>
        </Link>
      </div>
    </Card>
  );
}

interface RepositorySecurityWorkspaceProps {
  repositoryId: string;
}

function RepositorySecurityWorkspace({ repositoryId }: RepositorySecurityWorkspaceProps) {
  const [searchParams, setSearchParams] = useSearchParams();
  const activeWorkspaceTab =
    searchParams.get('tab') === 'analytics' ? 'analytics' : 'findings';

  const repositoryQuery = useRepositoryQuery(repositoryId);
  const repository = repositoryQuery.data;
  const isIngestCompleted = repository?.status === 'completed';

  const parseStatusQuery = useParseStatusQuery(repositoryId, Boolean(isIngestCompleted));
  const parseStatus = parseStatusQuery.data;
  const isParseCompleted = Boolean(isIngestCompleted && parseStatus?.status === 'completed');

  const summaryQuery = useAnalysisSummaryQuery(repositoryId, isParseCompleted);
  const rawSummary = summaryQuery.data;
  const validSummary =
    rawSummary && rawSummary.repository_id === repositoryId ? rawSummary : undefined;
  const isCompletedSummary = validSummary?.status === 'completed';

  const [draft, setDraft] = useState<FindingsFilterDraft>(INITIAL_DRAFT);
  const [appliedParams, setAppliedParams] = useState<NormalizedFindingsQueryParams>(INITIAL_PARAMS);
  const [validationError, setValidationError] = useState<string | null>(null);

  const lastRunIdRef = useRef<string | null>(null);

  // Reset to page 1 when the active analysis generation changes
  useEffect(() => {
    const nextRunId = validSummary?.analysis_run_id ?? null;
    if (nextRunId && lastRunIdRef.current && lastRunIdRef.current !== nextRunId) {
      setAppliedParams((prev) => ({ ...prev, offset: 0 }));
    }
    if (nextRunId) {
      lastRunIdRef.current = nextRunId;
    }
  }, [validSummary?.analysis_run_id]);

  const findingsQuery = useAnalysisFindingsQuery(repositoryId, appliedParams, {
    enabled: Boolean(isCompletedSummary && activeWorkspaceTab === 'findings'),
    analysisRunId: validSummary?.analysis_run_id ?? null,
  });

  const rawFindings = findingsQuery.data;
  const validFindings =
    rawFindings &&
    validSummary &&
    rawFindings.repository_id === repositoryId &&
    rawFindings.analysis_run_id === validSummary.analysis_run_id
      ? rawFindings
      : undefined;

  // Handle shrinking totals without leaving user stranded on an out-of-range page
  useEffect(() => {
    if (
      validFindings &&
      appliedParams.offset > 0 &&
      (validFindings.total === 0 || appliedParams.offset >= validFindings.total)
    ) {
      setAppliedParams((prev) => ({ ...prev, offset: 0 }));
    }
  }, [appliedParams.offset, validFindings]);

  const handleApplyFilters = () => {
    const checked = validateFindingsFilters(draft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }
    setValidationError(null);
    setAppliedParams({
      ...checked.filters,
      offset: 0,
    });
  };

  const handleResetFilters = () => {
    setDraft(INITIAL_DRAFT);
    setValidationError(null);
    setAppliedParams(INITIAL_PARAMS);
  };

  const handleCategoryTabSelect = (category: FindingCategory | '') => {
    const nextDraft: FindingsFilterDraft = { ...draft, category };
    setDraft(nextDraft);
    const checked = validateFindingsFilters(nextDraft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }
    setValidationError(null);
    setAppliedParams({
      ...checked.filters,
      offset: 0,
    });
  };

  const handleClearSingleFilter = (
    field: 'category' | 'severity' | 'source' | 'file_path' | 'rule_id',
  ) => {
    const nextDraft: FindingsFilterDraft = {
      ...draft,
      category: field === 'category' ? '' : draft.category,
      severity: field === 'severity' ? '' : draft.severity,
      source: field === 'source' ? '' : draft.source,
      filePath: field === 'file_path' ? '' : draft.filePath,
      ruleId: field === 'rule_id' ? '' : draft.ruleId,
    };
    setDraft(nextDraft);
    const checked = validateFindingsFilters(nextDraft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }
    setValidationError(null);
    setAppliedParams({
      ...checked.filters,
      offset: 0,
    });
  };

  const handleRefreshAll = () => {
    void summaryQuery.refetch();
    if (isCompletedSummary) {
      void findingsQuery.refetch();
    }
  };

  if (repositoryQuery.isLoading) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading security dashboard">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-28 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }

  if (repositoryQuery.isError || !repository) {
    return (
      <div className="space-y-4">
        <ErrorPanel
          title="Could not load repository for security dashboard"
          error={repositoryQuery.error}
          onRetry={() => void repositoryQuery.refetch()}
        />
        <Link
          to="/"
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3.5 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Return to Overview</span>
        </Link>
      </div>
    );
  }

  const summaryError = summaryQuery.isError ? summaryQuery.error : null;
  const isSummaryTimeout = summaryError instanceof ApiClientError && summaryError.isTimeout;
  const isNotAnalyzed =
    summaryError instanceof ApiClientError &&
    summaryError.errorCode === 'repository_not_analyzed';
  const isAnalysisInProgress =
    (summaryError instanceof ApiClientError &&
      summaryError.errorCode === 'analysis_in_progress') ||
    validSummary?.status === 'pending' ||
    validSummary?.status === 'running';

  const isStaleAnalysis = Boolean(validSummary?.is_stale || validFindings?.is_stale);
  const findingsError = findingsQuery.isError ? findingsQuery.error : null;
  const isFindingsTimeout = findingsError instanceof ApiClientError && findingsError.isTimeout;

  const hasActiveFilters = Boolean(
    appliedParams.category ||
      appliedParams.severity ||
      appliedParams.source ||
      appliedParams.file_path ||
      appliedParams.rule_id,
  );

  const totalFiltered = validFindings?.total ?? 0;
  const currentLimit = validFindings?.limit ?? appliedParams.limit;
  const currentOffset = validFindings?.offset ?? appliedParams.offset;
  const totalPages = totalFiltered > 0 ? Math.ceil(totalFiltered / currentLimit) : 0;
  const currentPage = totalFiltered > 0 ? Math.floor(currentOffset / currentLimit) + 1 : 0;
  const hasPreviousPage = currentOffset > 0;
  const hasNextPage =
    Boolean(validFindings) && currentOffset + (validFindings?.items.length ?? 0) < totalFiltered;

  return (
    <div className="min-w-0 space-y-4">
      {/* A. Analysis Status Header */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-ink sm:text-xl">
              Security &amp; Code Quality
            </h1>
            {validSummary ? (
              <>
                <Badge variant={validSummary.status === 'completed' ? 'success' : 'warning'}>
                  {validSummary.status}
                </Badge>
                {isStaleAnalysis ? (
                  <Badge variant="warning">Stale analysis</Badge>
                ) : validSummary.status === 'completed' ? (
                  <Badge variant="cyan">Current</Badge>
                ) : null}
              </>
            ) : null}
          </div>
          <p className="mt-0.5 text-xs text-ink-muted">
            Static findings and scanner transparency for{' '}
            <span className="font-mono text-ink">
              {repository.owner}/{repository.name}
            </span>
            {validSummary?.analyzed_at
              ? ` · analyzed ${formatTimestamp(validSummary.analyzed_at)}`
              : ''}
            {validSummary?.analyzer_version
              ? ` · v${validSummary.analyzer_version}`
              : ''}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
          {isParseCompleted ? (
            <Button
              variant="secondary"
              size="sm"
              isLoading={summaryQuery.isFetching}
              onClick={handleRefreshAll}
            >
              <span className="inline-flex items-center gap-1.5">
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Refresh</span>
              </span>
            </Button>
          ) : null}

          <Link
            to={`/repos/${encodeURIComponent(repositoryId)}`}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Overview Pipeline</span>
          </Link>
        </div>
      </div>

      {/* Prerequisite Gate: Ingestion & Parsing */}
      {!isIngestCompleted ? (
        <Card padding="md" className="border-amber-500/40 bg-amber-950/20">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1 text-xs">
              <p className="font-semibold text-amber-100">
                Repository ingestion is incomplete ({repository.status})
              </p>
              <p className="text-amber-200/85">
                Complete repository ingestion, AST parsing, and Stage 4 static analysis on Overview
                before reviewing findings. Missing analysis does not imply the repository is secure.
              </p>
            </div>
            <Link
              to={`/repos/${encodeURIComponent(repositoryId)}`}
              className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-500/15 px-3 text-xs font-medium text-amber-100 hover:bg-amber-500/25"
            >
              <span>Open Overview Pipeline</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </Card>
      ) : parseStatusQuery.isLoading ? (
        <Card padding="md" role="status" aria-label="Checking parse readiness">
          <Skeleton className="h-12 w-full" />
        </Card>
      ) : parseStatusQuery.isError ? (
        <ErrorPanel
          title="Could not check Stage 2 AST parse status"
          error={parseStatusQuery.error}
          onRetry={() => void parseStatusQuery.refetch()}
        />
      ) : !isParseCompleted ? (
        <Card padding="md" className="border-amber-500/40 bg-amber-950/20">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-semibold text-amber-100">
                  AST parsing required before static analysis
                </p>
                <Badge variant={parseStatus?.status === 'failed' ? 'danger' : 'warning'}>
                  {parseStatus?.status ?? 'not_parsed'}
                </Badge>
              </div>
              <p className="text-amber-200/85">
                {parseStatus?.error_message
                  ? parseStatus.error_message
                  : 'Run Stage 2 Python AST parsing and Stage 4 Static Analysis on Overview first (no FAISS, MiniLM, or Ollama required). Missing analysis never proves a repository is secure.'}
              </p>
            </div>
            <Link
              to={`/repos/${encodeURIComponent(repositoryId)}`}
              className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-500/15 px-3 text-xs font-medium text-amber-100 hover:bg-amber-500/25"
            >
              <span>Go to Overview Pipeline</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </Card>
      ) : summaryQuery.isLoading ? (
        <div className="space-y-3" role="status" aria-label="Loading static analysis summary">
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-44 w-full" />
        </div>
      ) : isAnalysisInProgress ? (
        <Card padding="md" className="border-cyan-500/40 bg-cyan-950/20">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <p className="font-semibold text-cyan-100">
                  Static quality &amp; security analysis is currently running
                </p>
                <Badge variant="cyan">Running</Badge>
              </div>
              <p className="text-cyan-200/85">
                Wait for the active Stage 4 scan on Overview to complete, then click Refresh to load
                verified findings.
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => void summaryQuery.refetch()}
              >
                Refresh Status
              </Button>
              <Link
                to={`/repos/${encodeURIComponent(repositoryId)}`}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink"
              >
                <span>Open Overview Pipeline</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          </div>
        </Card>
      ) : isNotAnalyzed ? (
        <Card padding="md" className="border-amber-500/40 bg-amber-950/20">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1 text-xs">
              <p className="font-semibold text-amber-100">
                Static analysis has not been run for this repository yet
              </p>
              <p className="text-amber-200/85">
                Go to the Overview Analysis Pipeline and run Stage 4 Static Analysis to scan Python
                AST quality, potential security patterns, and isolated Ruff checks. Absence of an
                analysis run does not guarantee the codebase is free of issues.
              </p>
            </div>
            <Link
              to={`/repos/${encodeURIComponent(repositoryId)}`}
              className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-500/15 px-3 text-xs font-medium text-amber-100 hover:bg-amber-500/25"
            >
              <span>Run on Overview Pipeline</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </Card>
      ) : isSummaryTimeout ? (
        <div
          role="alert"
          className="rounded-xl border border-amber-500/40 bg-amber-950/25 p-4 text-xs"
        >
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-start gap-2.5">
              <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="font-semibold text-amber-100">
                    Analysis summary request timed out
                  </h2>
                  <Badge variant="warning">Timeout</Badge>
                </div>
                <p className="text-amber-200/85">
                  The client timed out waiting for the active static analysis summary. Retry cleanly
                  to verify backend availability.
                </p>
              </div>
            </div>
            <Button variant="secondary" size="sm" onClick={() => void summaryQuery.refetch()}>
              Retry Summary
            </Button>
          </div>
        </div>
      ) : summaryError ? (
        <ErrorPanel
          title="Static analysis summary unavailable"
          error={summaryError}
          onRetry={() => void summaryQuery.refetch()}
        />
      ) : validSummary && validSummary.status !== 'completed' ? (
        <Card padding="md" className="border-rose-500/40 bg-rose-950/20">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1 text-xs">
              <p className="font-semibold text-rose-100">
                Active static analysis unavailable (status: {validSummary.status})
              </p>
              <p className="text-rose-200/85">
                Re-run Stage 4 Static Analysis from the Overview Pipeline before reviewing findings.
              </p>
            </div>
            <Link
              to={`/repos/${encodeURIComponent(repositoryId)}`}
              className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink"
            >
              <span>Open Overview Pipeline</span>
              <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        </Card>
      ) : validSummary ? (
        <>
          {/* Stale & Truncation Warnings */}
          {isStaleAnalysis ? (
            <div
              role="alert"
              className="flex flex-col gap-3 rounded-xl border border-amber-500/45 bg-amber-950/25 px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between"
            >
              <div className="flex items-start gap-2.5">
                <AlertTriangle
                  className="mt-0.5 h-4 w-4 shrink-0 text-amber-300"
                  aria-hidden="true"
                />
                <div className="space-y-0.5">
                  <p className="font-semibold text-amber-100">
                    Stale static analysis — files, parse run, or configuration changed
                  </p>
                  <p className="text-amber-200/85">
                    Displayed findings belong to an outdated analysis run. Refresh status or re-run
                    Stage 4 Static Analysis on Overview for up-to-date results; Open in Explorer
                    links are disabled until analysis is current.
                  </p>
                </div>
              </div>
              <Link
                to={`/repos/${encodeURIComponent(repositoryId)}`}
                className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-500/15 px-3 font-medium text-amber-100 hover:bg-amber-500/25"
              >
                <span>Re-run on Overview</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          ) : null}

          {validSummary.findings_truncated || validFindings?.truncated ? (
            <div
              role="status"
              className="flex items-start gap-2.5 rounded-xl border border-amber-500/40 bg-amber-950/20 px-4 py-2.5 text-xs text-amber-100"
            >
              <AlertTriangle
                className="mt-0.5 h-4 w-4 shrink-0 text-amber-300"
                aria-hidden="true"
              />
              <p>
                <span className="font-semibold">Findings collection truncated:</span> Backend
                reached the configured maximum findings cap for this analysis run, so additional
                lower-priority findings may exist beyond the stored set.
              </p>
            </div>
          ) : null}

          <Tabs
            ariaLabel="Security and health workspace sections"
            activeId={activeWorkspaceTab}
            onChange={(nextTab) => {
              const nextParams = new URLSearchParams(searchParams);
              if (nextTab === 'analytics') {
                nextParams.set('tab', 'analytics');
              } else {
                nextParams.delete('tab');
              }
              setSearchParams(nextParams, { replace: true });
            }}
            items={[
              {
                id: 'findings',
                label: 'Findings',
                badge: formatNumber(validSummary.severity_counts.total),
              },
              {
                id: 'analytics',
                label: 'Health Analytics',
                badge: formatScoreValue(validSummary.scores.health_score),
              },
            ]}
          />

          {activeWorkspaceTab === 'analytics' ? (
            <HealthAnalyticsPanel repositoryId={repositoryId} summary={validSummary} />
          ) : (
            <>
              {/* B & C: Global Severity & Category Navigation */}
              <FindingsSummaryBar
                summary={validSummary}
                activeCategory={appliedParams.category ?? ''}
                onSelectCategory={handleCategoryTabSelect}
              />

              {/* D. Filters */}
              <FindingsFilterBar
                draft={draft}
                applied={appliedParams}
                validationError={validationError}
                onDraftChange={setDraft}
                onApply={handleApplyFilters}
                onReset={handleResetFilters}
                onClearSingleFilter={handleClearSingleFilter}
              />

              {/* E. Filtered Totals & Findings List */}
              {findingsQuery.isLoading ? (
                <div className="space-y-3" role="status" aria-label="Loading analysis findings">
                  <Skeleton className="h-24 w-full" />
                  <Skeleton className="h-24 w-full" />
                  <Skeleton className="h-24 w-full" />
                </div>
              ) : isFindingsTimeout ? (
                <div
                  role="alert"
                  className="rounded-xl border border-amber-500/40 bg-amber-950/25 p-4 text-xs"
                >
                  <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                    <div className="flex items-start gap-2.5">
                      <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="font-semibold text-amber-100">
                            Findings query timed out
                          </h2>
                          <Badge variant="warning">Timeout</Badge>
                        </div>
                        <p className="text-amber-200/85">
                          The backend findings request exceeded the client wait window. Retry cleanly
                          or narrow active filters.
                        </p>
                      </div>
                    </div>
                    <Button variant="secondary" size="sm" onClick={() => void findingsQuery.refetch()}>
                      Retry Findings
                    </Button>
                  </div>
                </div>
              ) : findingsError ? (
                <ErrorPanel
                  title="Could not load filtered analysis findings"
                  error={findingsError}
                  onRetry={() => void findingsQuery.refetch()}
                />
              ) : validFindings ? (
                <section aria-label="Filtered analysis findings" className="space-y-3">
                  {/* Filtered Totals vs Global Summary Strip */}
                  <div className="flex flex-col gap-2 rounded-xl border border-border-subtle bg-surface/90 px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold text-ink">
                        Matching Filtered Results: {formatNumber(validFindings.total)}
                      </span>
                      <span className="font-mono text-ink-muted">
                        (
                        {formatFindingsRange(
                          validFindings.total,
                          currentOffset,
                          validFindings.items.length,
                        )}
                        )
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5 font-mono text-[11px]">
                      <Badge
                        variant={validFindings.severity_counts.critical > 0 ? 'danger' : 'neutral'}
                      >
                        crit {validFindings.severity_counts.critical}
                      </Badge>
                      <Badge variant={validFindings.severity_counts.high > 0 ? 'danger' : 'neutral'}>
                        high {validFindings.severity_counts.high}
                      </Badge>
                      <Badge
                        variant={validFindings.severity_counts.medium > 0 ? 'warning' : 'neutral'}
                      >
                        med {validFindings.severity_counts.medium}
                      </Badge>
                      <Badge variant={validFindings.severity_counts.low > 0 ? 'cyan' : 'neutral'}>
                        low {validFindings.severity_counts.low}
                      </Badge>
                      <Badge variant="neutral">info {validFindings.severity_counts.info}</Badge>
                    </div>
                  </div>

                  {validFindings.items.length === 0 ? (
                    <Card padding="lg" className="border-dashed text-center">
                      <ShieldCheck className="mx-auto h-8 w-8 text-ink-subtle" aria-hidden="true" />
                      <h2 className="mt-3 text-sm font-semibold text-ink">
                        {hasActiveFilters
                          ? 'No findings match the active backend filters'
                          : 'Zero findings reported for this analysis run'}
                      </h2>
                      <p className="mx-auto mt-1 max-w-lg text-xs text-ink-muted">
                        {hasActiveFilters
                          ? 'Clear one or more active category, severity, scanner, file path, or rule ID filters to view remaining results.'
                          : 'Static analysis checks returned zero items under current scanner rules. Remember that zero static findings do not guarantee complete security or absence of logic vulnerabilities.'}
                      </p>
                      {hasActiveFilters ? (
                        <div className="mt-4 flex justify-center">
                          <Button variant="secondary" size="sm" onClick={handleResetFilters}>
                            Reset Filters
                          </Button>
                        </div>
                      ) : null}
                    </Card>
                  ) : (
                    <div className="space-y-2.5">
                      {validFindings.items.map((finding) => (
                        <FindingCard
                          key={`${validFindings.analysis_run_id}-${finding.id}`}
                          repositoryId={repositoryId}
                          finding={finding}
                          isStaleAnalysis={isStaleAnalysis}
                        />
                      ))}
                    </div>
                  )}

                  {/* Server-Side Pagination Controls */}
                  {totalFiltered > 0 ? (
                    <div className="flex flex-col gap-2 rounded-xl border border-border-subtle bg-surface/90 px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between">
                      <span className="font-mono text-ink-muted">
                        Page {formatNumber(currentPage)} of {formatNumber(totalPages)} ·{' '}
                        {formatFindingsRange(
                          totalFiltered,
                          currentOffset,
                          validFindings.items.length,
                        )}
                      </span>

                      <div className="flex items-center gap-2">
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={!hasPreviousPage || findingsQuery.isFetching}
                          onClick={() =>
                            setAppliedParams((prev) => ({
                              ...prev,
                              offset: Math.max(0, prev.offset - prev.limit),
                            }))
                          }
                        >
                          <span className="inline-flex items-center gap-1">
                            <ChevronLeft className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Previous</span>
                          </span>
                        </Button>

                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={!hasNextPage || findingsQuery.isFetching}
                          onClick={() =>
                            setAppliedParams((prev) => ({
                              ...prev,
                              offset: prev.offset + prev.limit,
                            }))
                          }
                        >
                          <span className="inline-flex items-center gap-1">
                            <span>Next</span>
                            <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
                          </span>
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </section>
              ) : null}
            </>
          )}

          {/* Shared Scan Coverage & Scanner Transparency (rendered once for active analysis run) */}
          <AnalysisCoverageCard
            coverage={validSummary.coverage}
            disclaimer={validSummary.disclaimer}
          />
        </>
      ) : null}
    </div>
  );
}

export function SecurityPage() {
  const { repositoryId } = useParams<{ repositoryId?: string }>();

  return (
    <AppShell section="security">
      {repositoryId ? (
        <RepositorySecurityWorkspace key={repositoryId} repositoryId={repositoryId} />
      ) : (
        <GlobalSecurityEmptyState />
      )}
    </AppShell>
  );
}
