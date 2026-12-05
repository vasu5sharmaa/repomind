import {
  AlertTriangle,
  Braces,
  CheckCircle2,
  Database,
  FolderGit2,
  HelpCircle,
  Loader2,
  Play,
  RefreshCw,
  ShieldAlert,
  XCircle,
} from 'lucide-react';
import { useState } from 'react';
import { ApiClientError } from '../../api/client';
import {
  useAnalysisSummaryQuery,
  useIndexRepositoryMutation,
  useIndexStatusQuery,
  useParseRepositoryMutation,
  useParseStatusQuery,
  useRepositoryQuery,
  useRunAnalysisMutation,
} from '../../hooks/useRepositoryQueries';
import { formatBytes, formatNumber, formatTimestamp } from '../../lib/format';
import type { RepositoryDetailResponse } from '../../types/api';
import { Badge } from '../ui/Badge';
import type { BadgeVariant } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card, CardHeader } from '../ui/Card';
import { ErrorPanel } from '../ui/ErrorPanel';

type PipelineStageState =
  | 'not_started'
  | 'ready'
  | 'running'
  | 'completed'
  | 'failed'
  | 'stale'
  | 'corrupt'
  | 'unavailable'
  | 'unknown';

type ConfirmActionKind = 'parse' | 'index' | 'analysis' | null;

const STATE_BADGE_MAP: Record<
  PipelineStageState,
  { label: string; variant: BadgeVariant }
> = {
  not_started: { label: 'Not started', variant: 'neutral' },
  ready: { label: 'Ready', variant: 'violet' },
  running: { label: 'Running', variant: 'cyan' },
  completed: { label: 'Completed', variant: 'success' },
  failed: { label: 'Failed', variant: 'danger' },
  stale: { label: 'Stale', variant: 'warning' },
  corrupt: { label: 'Corrupt', variant: 'danger' },
  unavailable: { label: 'Unavailable', variant: 'warning' },
  unknown: { label: 'Unknown', variant: 'warning' },
};

function isMlUnavailableError(error: unknown): boolean {
  if (!(error instanceof ApiClientError)) {
    return false;
  }
  return (
    error.status === 503 ||
    error.errorCode === 'embedding_model_unavailable' ||
    error.errorCode === 'embedding_model_error'
  );
}

function isUnknownOutcomeError(error: unknown): boolean {
  if (!(error instanceof ApiClientError)) {
    return false;
  }
  return (
    error.isTimeout ||
    error.isNetworkError ||
    error.errorCode === 'analysis_in_progress' ||
    error.errorCode === 'indexing_in_progress'
  );
}

export interface AnalysisPipelineProps {
  repository: RepositoryDetailResponse;
}

export function AnalysisPipeline({ repository }: AnalysisPipelineProps) {
  const repositoryId = repository.id;
  const isIngestCompleted = repository.status === 'completed';

  const repositoryQuery = useRepositoryQuery(repositoryId);
  const parseStatusQuery = useParseStatusQuery(repositoryId, isIngestCompleted);
  const indexStatusQuery = useIndexStatusQuery(repositoryId, isIngestCompleted);
  const analysisSummaryQuery = useAnalysisSummaryQuery(repositoryId, isIngestCompleted);

  const parseMutation = useParseRepositoryMutation(repositoryId);
  const indexMutation = useIndexRepositoryMutation(repositoryId);
  const analysisMutation = useRunAnalysisMutation(repositoryId);

  const [confirmForce, setConfirmForce] = useState<ConfirmActionKind>(null);
  const [includeRuff, setIncludeRuff] = useState(true);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const [unknownStages, setUnknownStages] = useState<{
    parse: boolean;
    index: boolean;
    analysis: boolean;
  }>({ parse: false, index: false, analysis: false });

  const hasPython = Object.keys(repository.languages).some(
    (lang) => lang.toLowerCase() === 'python',
  );

  // Stage 1: Ingestion state
  const ingestState: PipelineStageState =
    repository.status === 'completed'
      ? 'completed'
      : repository.status === 'cloning' || repository.status === 'scanning'
        ? 'running'
        : repository.status === 'failed'
          ? 'failed'
          : 'not_started';

  // Stage 2: Python AST parsing state
  const parseData = parseStatusQuery.data;
  const isParseCompleted = isIngestCompleted && parseData?.status === 'completed';
  let parseState: PipelineStageState = 'not_started';
  if (parseMutation.isPending) {
    parseState = 'running';
  } else if (unknownStages.parse) {
    parseState = 'unknown';
  } else if (!isIngestCompleted) {
    parseState = 'not_started';
  } else if (parseStatusQuery.isError) {
    parseState = 'unavailable';
  } else if (parseData?.status === 'completed') {
    parseState = 'completed';
  } else if (parseData?.status === 'failed') {
    parseState = 'failed';
  } else if (parseData?.status === 'not_parsed') {
    parseState = 'ready';
  }

  // Stage 3: Semantic indexing (FAISS CPU)
  const indexData = indexStatusQuery.data;
  const parseSatisfiedForIndex = !hasPython || isParseCompleted;
  const mlUnavailable = isMlUnavailableError(indexMutation.error);
  let indexState: PipelineStageState = 'not_started';
  if (indexMutation.isPending || indexData?.status === 'building') {
    indexState = 'running';
  } else if (unknownStages.index) {
    indexState = 'unknown';
  } else if (mlUnavailable) {
    indexState = 'unavailable';
  } else if (!isIngestCompleted || !parseSatisfiedForIndex) {
    indexState = 'not_started';
  } else if (indexStatusQuery.isError) {
    indexState = 'unavailable';
  } else if (indexData?.status === 'corrupt') {
    indexState = 'corrupt';
  } else if (indexData?.status === 'stale' || indexData?.is_stale) {
    indexState = 'stale';
  } else if (indexData?.status === 'completed') {
    indexState = 'completed';
  } else if (indexData?.status === 'not_indexed') {
    indexState = 'ready';
  }

  // Stage 4: Static architecture, quality & security analysis (M6 - independent of FAISS)
  const summaryData = analysisSummaryQuery.data;
  const summaryError = analysisSummaryQuery.error;
  const isSummaryNotAnalyzed =
    summaryError instanceof ApiClientError &&
    summaryError.status === 409 &&
    (summaryError.errorCode === 'repository_not_analyzed' ||
      summaryError.errorCode === 'repository_not_parsed' ||
      summaryError.errorCode === 'repository_not_ready');
  const isAnalysisBusyError =
    (summaryError instanceof ApiClientError &&
      summaryError.errorCode === 'analysis_in_progress') ||
    (analysisMutation.error instanceof ApiClientError &&
      analysisMutation.error.errorCode === 'analysis_in_progress');

  let analysisState: PipelineStageState = 'not_started';
  if (analysisMutation.isPending || isAnalysisBusyError) {
    analysisState = 'running';
  } else if (unknownStages.analysis) {
    analysisState = 'unknown';
  } else if (!isIngestCompleted || !isParseCompleted) {
    analysisState = 'not_started';
  } else if (analysisSummaryQuery.isError && !isSummaryNotAnalyzed) {
    analysisState = 'unavailable';
  } else if (summaryData) {
    if (summaryData.status === 'failed') {
      analysisState = 'failed';
    } else if (summaryData.status === 'running' || summaryData.status === 'pending') {
      analysisState = 'running';
    } else if (summaryData.is_stale) {
      analysisState = 'stale';
    } else if (summaryData.status === 'completed') {
      analysisState = 'completed';
    }
  } else if (isSummaryNotAnalyzed) {
    analysisState = 'ready';
  }

  const anyStagePending =
    parseMutation.isPending || indexMutation.isPending || analysisMutation.isPending;

  const handleRefreshAll = async () => {
    setIsRefreshing(true);
    try {
      await Promise.allSettled([
        repositoryQuery.refetch(),
        parseStatusQuery.refetch(),
        indexStatusQuery.refetch(),
        analysisSummaryQuery.refetch(),
      ]);
      setUnknownStages({ parse: false, index: false, analysis: false });
    } finally {
      setIsRefreshing(false);
    }
  };

  const triggerParse = (forceReparse: boolean) => {
    if (anyStagePending) {
      return;
    }
    setConfirmForce(null);
    setUnknownStages((prev) => ({ ...prev, parse: false }));
    parseMutation.mutate(
      { force_reparse: forceReparse },
      {
        onError: (err) => {
          if (isUnknownOutcomeError(err)) {
            setUnknownStages((prev) => ({ ...prev, parse: true }));
          }
        },
      },
    );
  };

  const triggerIndex = (forceRebuild: boolean) => {
    if (anyStagePending) {
      return;
    }
    setConfirmForce(null);
    setUnknownStages((prev) => ({ ...prev, index: false }));
    indexMutation.mutate(
      { force_rebuild: forceRebuild },
      {
        onError: (err) => {
          if (isUnknownOutcomeError(err)) {
            setUnknownStages((prev) => ({ ...prev, index: true }));
          }
        },
      },
    );
  };

  const triggerAnalysis = (forceReanalyze: boolean) => {
    if (anyStagePending) {
      return;
    }
    setConfirmForce(null);
    setUnknownStages((prev) => ({ ...prev, analysis: false }));
    analysisMutation.mutate(
      { force_reanalyze: forceReanalyze, include_ruff: includeRuff },
      {
        onError: (err) => {
          if (isUnknownOutcomeError(err)) {
            setUnknownStages((prev) => ({ ...prev, analysis: true }));
          }
        },
      },
    );
  };

  const renderBadge = (state: PipelineStageState) => {
    const meta = STATE_BADGE_MAP[state];
    return (
      <Badge variant={meta.variant}>
        {state === 'running' ? (
          <Loader2 className="h-3 w-3 animate-spin" aria-hidden="true" />
        ) : state === 'completed' ? (
          <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
        ) : state === 'failed' || state === 'corrupt' ? (
          <XCircle className="h-3 w-3" aria-hidden="true" />
        ) : state === 'stale' || state === 'unavailable' ? (
          <AlertTriangle className="h-3 w-3" aria-hidden="true" />
        ) : state === 'unknown' ? (
          <HelpCircle className="h-3 w-3" aria-hidden="true" />
        ) : null}
        <span>{meta.label}</span>
      </Badge>
    );
  };

  return (
    <Card aria-label="Repository analysis pipeline">
      <CardHeader
        title="Analysis Pipeline"
        description="Trigger and inspect explicit M2–M6 pipeline stages. No expensive stages auto-run on page load."
        action={
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void handleRefreshAll()}
            isLoading={isRefreshing}
          >
            <RefreshCw className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
            Refresh status
          </Button>
        }
      />

      {confirmForce ? (
        <div
          role="dialog"
          aria-label="Confirm force operation"
          className="mt-4 rounded-xl border border-amber-500/40 bg-amber-950/25 p-4 text-xs"
        >
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <p className="font-semibold text-amber-100">
                {confirmForce === 'parse'
                  ? 'Confirm force re-parse?'
                  : confirmForce === 'index'
                    ? 'Confirm force FAISS rebuild?'
                    : 'Confirm force static re-analysis?'}
              </p>
              <p className="text-amber-200/85">
                {confirmForce === 'parse'
                  ? 'Re-parsing generates a new parse_run_id and marks any existing FAISS semantic index and static analysis runs as stale until rebuilt.'
                  : confirmForce === 'index'
                    ? 'Building a new immutable FAISS index generation supersedes the active vector generation once validated.'
                    : 'Running a fresh static analysis generation replaces the active M6 analysis run only if all verification gates succeed.'}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setConfirmForce(null)}
              >
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={() => {
                  if (confirmForce === 'parse') triggerParse(true);
                  else if (confirmForce === 'index') triggerIndex(true);
                  else triggerAnalysis(true);
                }}
              >
                Confirm &amp; Run
              </Button>
            </div>
          </div>
        </div>
      ) : null}

      <div className="mt-5 grid grid-cols-1 gap-4 lg:grid-cols-2">
        {/* Stage 1: Ingestion */}
        <section
          aria-label="Stage 1: Repository ingestion"
          className="flex flex-col justify-between rounded-xl border border-border-subtle bg-canvas/60 p-4"
        >
          <div>
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2">
                <FolderGit2 className="h-4 w-4 text-violet-300" aria-hidden="true" />
                <h3 className="text-sm font-semibold text-ink">1. Repository Ingestion</h3>
              </div>
              {renderBadge(ingestState)}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Clones public HTTPS repository with safety exclusions and records scanned files.
            </p>
            <dl className="mt-3 grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-md border border-border-subtle bg-surface/60 px-2.5 py-1.5">
                <dt className="text-ink-subtle">Scanned Files</dt>
                <dd className="font-mono font-medium text-ink">
                  {formatNumber(repository.total_files)}
                </dd>
              </div>
              <div className="rounded-md border border-border-subtle bg-surface/60 px-2.5 py-1.5">
                <dt className="text-ink-subtle">Scanned Size</dt>
                <dd className="font-mono font-medium text-ink">
                  {formatBytes(repository.total_size_bytes)}
                </dd>
              </div>
            </dl>
          </div>
          <p className="mt-3 text-[11px] text-ink-subtle">
            Updated {formatTimestamp(repository.updated_at)}
          </p>
        </section>

        {/* Stage 2: Python AST Parsing */}
        <section
          aria-label="Stage 2: Python AST parsing"
          className="flex flex-col justify-between rounded-xl border border-border-subtle bg-canvas/60 p-4"
        >
          <div>
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2">
                <Braces className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                <h3 className="text-sm font-semibold text-ink">2. Python AST Parsing</h3>
              </div>
              {renderBadge(parseState)}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Extracts symbols, imports, and circular dependency cycles without executing code.
            </p>

            {parseData && parseData.status === 'completed' ? (
              <dl className="mt-3 grid grid-cols-3 gap-2 text-xs">
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2 py-1.5">
                  <dt className="text-ink-subtle">Parsed</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(parseData.parsed_files_count)}
                  </dd>
                </div>
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2 py-1.5">
                  <dt className="text-ink-subtle">Symbols</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(parseData.total_symbols)}
                  </dd>
                </div>
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2 py-1.5">
                  <dt className="text-ink-subtle">Cycles</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(parseData.circular_cycles_count)}
                  </dd>
                </div>
              </dl>
            ) : !isIngestCompleted ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Prerequisite: Repository ingestion must complete first.
              </p>
            ) : parseState === 'unknown' ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Request outcome unknown (timed out or connection interrupted); click Refresh
                status to check server state before retrying.
              </p>
            ) : parseData?.error_message ? (
              <p className="mt-3 text-xs text-rose-300">{parseData.error_message}</p>
            ) : null}

            {parseMutation.isError ? (
              <ErrorPanel
                title="Parsing request failed"
                error={parseMutation.error}
                className="mt-3"
              />
            ) : null}
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-ink-subtle">
              {parseData?.parsed_at ? `Parsed ${formatTimestamp(parseData.parsed_at)}` : 'Read-only status'}
            </span>
            {parseState === 'completed' ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={!isIngestCompleted || anyStagePending || unknownStages.parse}
                onClick={() => setConfirmForce('parse')}
              >
                <RefreshCw className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                Force Re-parse
              </Button>
            ) : (
              <Button
                variant="primary"
                size="sm"
                isLoading={parseMutation.isPending}
                disabled={!isIngestCompleted || anyStagePending || unknownStages.parse}
                onClick={() => triggerParse(false)}
              >
                <Play className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                Run Parsing
              </Button>
            )}
          </div>
        </section>

        {/* Stage 3: Semantic Indexing */}
        <section
          aria-label="Stage 3: Semantic indexing"
          className="flex flex-col justify-between rounded-xl border border-border-subtle bg-canvas/60 p-4"
        >
          <div>
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2">
                <Database className="h-4 w-4 text-emerald-300" aria-hidden="true" />
                <h3 className="text-sm font-semibold text-ink">3. Semantic Indexing (FAISS)</h3>
              </div>
              {renderBadge(indexState)}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Chunks code and generates CPU vectors (all-MiniLM-L6-v2). Optional for static analysis.
            </p>

            {indexData && indexData.active_generation_id ? (
              <dl className="mt-3 grid grid-cols-2 gap-2 text-xs">
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2.5 py-1.5">
                  <dt className="text-ink-subtle">Chunks</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(indexData.chunk_count)}
                  </dd>
                </div>
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2.5 py-1.5">
                  <dt className="text-ink-subtle">Vectors</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(indexData.vector_count)}
                  </dd>
                </div>
              </dl>
            ) : null}

            {!isIngestCompleted ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Prerequisite: Repository ingestion must complete first.
              </p>
            ) : hasPython && !isParseCompleted ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Prerequisite: Python repositories require completed AST parsing before indexing.
              </p>
            ) : indexState === 'unknown' ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Indexing request outcome is unknown (timeout or connection error). Click Refresh
                status to check if indexing is building.
              </p>
            ) : indexState === 'stale' ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Active FAISS index is stale because repository files or parse generation changed.
              </p>
            ) : indexState === 'corrupt' ? (
              <p className="mt-3 text-xs text-rose-300">
                Active FAISS artifacts failed integrity checksum verification. Rebuild required.
              </p>
            ) : !mlUnavailable && indexData?.status === 'not_indexed' ? (
              <p className="mt-3 text-[11px] text-ink-subtle">
                ML runtime capability is unknown until triggered (full CPU ML support runs in WSL2{' '}
                <span className="font-mono">repomind-phase0</span>; native ML extensions may be
                unavailable on Windows).
              </p>
            ) : null}

            {indexMutation.isError ? (
              <div className="mt-3 space-y-2">
                <ErrorPanel
                  title={
                    mlUnavailable
                      ? 'Local CPU ML runtime unavailable on active backend'
                      : 'Indexing failed'
                  }
                  error={indexMutation.error}
                />
                {mlUnavailable ? (
                  <p className="text-[11px] text-ink-muted">
                    Start the RepoMind backend inside WSL2 (
                    <span className="font-mono">/home/uservasu/.venvs/repomind-phase0</span>) for
                    FAISS and sentence-transformer support. Source browsing, parsing, and static
                    analysis remain available on Windows.
                  </p>
                ) : null}
              </div>
            ) : null}
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-ink-subtle">
              {indexData?.indexed_at ? `Indexed ${formatTimestamp(indexData.indexed_at)}` : 'Not indexed'}
            </span>
            {indexState === 'completed' ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={
                  !isIngestCompleted ||
                  !parseSatisfiedForIndex ||
                  anyStagePending ||
                  unknownStages.index
                }
                onClick={() => setConfirmForce('index')}
              >
                <RefreshCw className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                Force Rebuild
              </Button>
            ) : (
              <Button
                variant={indexState === 'stale' || indexState === 'corrupt' ? 'primary' : 'secondary'}
                size="sm"
                isLoading={indexMutation.isPending || indexData?.status === 'building'}
                disabled={
                  !isIngestCompleted ||
                  !parseSatisfiedForIndex ||
                  anyStagePending ||
                  indexData?.status === 'building' ||
                  unknownStages.index
                }
                onClick={() => triggerIndex(indexState === 'stale' || indexState === 'corrupt')}
              >
                <Play className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                {indexState === 'stale' || indexState === 'corrupt' ? 'Rebuild Index' : 'Build Index'}
              </Button>
            )}
          </div>
        </section>

        {/* Stage 4: Static Architecture, Quality & Security Analysis */}
        <section
          aria-label="Stage 4: Static architecture, quality and security analysis"
          className="flex flex-col justify-between rounded-xl border border-border-subtle bg-canvas/60 p-4"
        >
          <div>
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-amber-300" aria-hidden="true" />
                <h3 className="text-sm font-semibold text-ink">
                  4. Static Quality &amp; Security
                </h3>
              </div>
              {renderBadge(analysisState)}
            </div>
            <p className="mt-2 text-xs text-ink-muted">
              Runs architecture metrics, AST checks, and isolated Ruff heuristics. Independent of FAISS indexing.
            </p>

            {summaryData ? (
              <dl className="mt-3 grid grid-cols-3 gap-2 text-xs">
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2 py-1.5">
                  <dt className="text-ink-subtle">Health</dt>
                  <dd className="font-mono font-medium text-ink">
                    {summaryData.scores.health_score !== null
                      ? summaryData.scores.health_score.toFixed(1)
                      : 'N/A'}
                  </dd>
                </div>
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2 py-1.5">
                  <dt className="text-ink-subtle">Findings</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(summaryData.category_counts.total)}
                  </dd>
                </div>
                <div className="rounded-md border border-border-subtle bg-surface/60 px-2 py-1.5">
                  <dt className="text-ink-subtle">Security</dt>
                  <dd className="font-mono font-medium text-ink">
                    {formatNumber(summaryData.category_counts.security)}
                  </dd>
                </div>
              </dl>
            ) : !isIngestCompleted || !isParseCompleted ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Prerequisite: Requires completed Python AST parsing (does not depend on FAISS).
              </p>
            ) : analysisState === 'unknown' ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Static analysis request timed out or status is unknown; click Refresh status before retrying.
              </p>
            ) : analysisState === 'stale' ? (
              <p className="mt-3 text-xs text-amber-200/90">
                Active static analysis is stale relative to repository files or parse generation.
              </p>
            ) : null}

            {analysisMutation.isError ? (
              <ErrorPanel
                title="Static analysis failed"
                error={analysisMutation.error}
                className="mt-3"
              />
            ) : null}

            {analysisSummaryQuery.isError && !isSummaryNotAnalyzed && !isAnalysisBusyError ? (
              <ErrorPanel
                title="Could not check analysis status"
                error={analysisSummaryQuery.error}
                className="mt-3"
              />
            ) : null}
          </div>

          <div className="mt-4 space-y-2.5">
            <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-ink-muted">
              <input
                type="checkbox"
                checked={includeRuff}
                onChange={(event) => setIncludeRuff(event.target.checked)}
                disabled={anyStagePending || !isParseCompleted}
                className="h-3.5 w-3.5 rounded border-border-strong bg-canvas text-violet-500"
              />
              <span>Include isolated Ruff checks (E, F, B, S)</span>
            </label>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-[11px] text-ink-subtle">
                {summaryData?.analyzed_at
                  ? `Analyzed ${formatTimestamp(summaryData.analyzed_at)}`
                  : 'Not analyzed'}
              </span>

              {analysisState === 'completed' ? (
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!isParseCompleted || anyStagePending || unknownStages.analysis}
                  onClick={() => setConfirmForce('analysis')}
                >
                  <RefreshCw className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                  Force Re-analyze
                </Button>
              ) : (
                <Button
                  variant="primary"
                  size="sm"
                  isLoading={analysisMutation.isPending || analysisState === 'running'}
                  disabled={
                    !isIngestCompleted ||
                    !isParseCompleted ||
                    anyStagePending ||
                    analysisState === 'running' ||
                    unknownStages.analysis
                  }
                  onClick={() => triggerAnalysis(analysisState === 'stale')}
                >
                  <Play className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                  {analysisState === 'stale' ? 'Re-run Analysis' : 'Run Static Analysis'}
                </Button>
              )}
            </div>
          </div>
        </section>
      </div>
    </Card>
  );
}
