import {
  AlertTriangle,
  ArrowLeft,
  ArrowUpRight,
  Clock,
  Info,
  Network,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import { useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ApiClientError } from '../api/client';
import { ArchitectureCanvas } from '../components/architecture/ArchitectureCanvas';
import { ArchitectureDetailsPanel } from '../components/architecture/ArchitectureDetailsPanel';
import { AppShell } from '../components/layout/AppShell';
import { Badge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ErrorPanel } from '../components/ui/ErrorPanel';
import { Skeleton } from '../components/ui/Skeleton';
import {
  normalizeArchitectureGraphParams,
  useAllRepositoryFilesQuery,
  useArchitectureGraphQuery,
  useParseStatusQuery,
  useRepositoryQuery,
} from '../hooks/useRepositoryQueries';
import type { NormalizedArchitectureGraphParams } from '../hooks/useRepositoryQueries';
import {
  DEFAULT_GRAPH_MAX_EDGES,
  DEFAULT_GRAPH_MAX_NODES,
  MAX_GRAPH_EDGES,
  MAX_GRAPH_NODES,
  MIN_GRAPH_LIMIT,
  sortFocusFileCandidates,
  validateArchitectureControls,
} from '../lib/architectureUtils';
import type { ArchitectureControlsDraft } from '../lib/architectureUtils';
import { formatNumber } from '../lib/format';
import type { ArchitectureGraphEdge, ArchitectureGraphNode, ArchitectureGraphView } from '../types/api';

const INITIAL_PARAMS: NormalizedArchitectureGraphParams = normalizeArchitectureGraphParams({
  view: 'file',
  focus_path: null,
  include_external: false,
  include_cycles_only: false,
  max_nodes: DEFAULT_GRAPH_MAX_NODES,
  max_edges: DEFAULT_GRAPH_MAX_EDGES,
});

function GlobalArchitectureEmptyState() {
  const navigate = useNavigate();
  const [repoIdInput, setRepoIdInput] = useState('');

  const handleOpenRepo = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = repoIdInput.trim();
    if (!trimmed) {
      return;
    }
    navigate(`/repos/${encodeURIComponent(trimmed)}/architecture`);
  };

  return (
    <Card padding="lg" className="mx-auto max-w-2xl">
      <div className="flex flex-col items-start gap-4">
        <div className="flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-violet-500/35 bg-violet-500/15 text-violet-300">
            <Network className="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-ink">
              Architecture &amp; Dependency Graph
            </h1>
            <p className="mt-1 text-sm text-ink-muted">
              Select or ingest a parsed repository to inspect file, package, and symbol dependency
              graphs produced from AST imports and SCC cycle analysis.
            </p>
          </div>
        </div>

        <div className="w-full space-y-2 rounded-lg border border-border-subtle bg-canvas/60 p-4 text-xs leading-relaxed text-ink-muted">
          <p className="font-semibold text-ink">How architecture graphs work:</p>
          <ol className="list-inside list-decimal space-y-1">
            <li>Ingest a public GitHub repository on Overview.</li>
            <li>Run Stage 2 Python AST parsing cleanly on Windows or WSL2 (no ML libraries required).</li>
            <li>Open the interactive graph to explore internal imports, package layers, and cycles.</li>
          </ol>
        </div>

        <form onSubmit={handleOpenRepo} className="flex w-full flex-col gap-2 sm:flex-row">
          <input
            type="text"
            value={repoIdInput}
            onChange={(event) => setRepoIdInput(event.target.value)}
            placeholder="Or enter a parsed repository UUID..."
            aria-label="Repository ID"
            className="h-9 min-w-0 flex-1 rounded-lg border border-border-strong bg-canvas px-3 font-mono text-xs text-ink placeholder:text-ink-subtle"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={!repoIdInput.trim()}>
            Open Architecture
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

interface RepositoryArchitectureWorkspaceProps {
  repositoryId: string;
}

function RepositoryArchitectureWorkspace({
  repositoryId,
}: RepositoryArchitectureWorkspaceProps) {
  const detailsSectionRef = useRef<HTMLDivElement | null>(null);

  const repositoryQuery = useRepositoryQuery(repositoryId);
  const repository = repositoryQuery.data;
  const isIngestCompleted = repository?.status === 'completed';

  const parseStatusQuery = useParseStatusQuery(repositoryId, Boolean(isIngestCompleted));
  const parseStatus = parseStatusQuery.data;
  const isParseCompleted = Boolean(isIngestCompleted && parseStatus?.status === 'completed');

  const filesQuery = useAllRepositoryFilesQuery(isParseCompleted ? repositoryId : undefined);
  const focusFileOptions = useMemo(
    () => sortFocusFileCandidates(filesQuery.data?.files ?? []),
    [filesQuery.data?.files],
  );

  const [draft, setDraft] = useState<ArchitectureControlsDraft>({
    view: 'file',
    focusPath: '',
    includeExternal: false,
    includeCyclesOnly: false,
    maxNodesInput: String(DEFAULT_GRAPH_MAX_NODES),
    maxEdgesInput: String(DEFAULT_GRAPH_MAX_EDGES),
  });
  const [appliedParams, setAppliedParams] = useState<NormalizedArchitectureGraphParams>(INITIAL_PARAMS);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [selectedEdgeId, setSelectedEdgeId] = useState<string | null>(null);
  const [resetTrigger, setResetTrigger] = useState(0);

  const missingSymbolFocus = draft.view === 'symbol' && !draft.focusPath.trim();
  const canQueryGraph = Boolean(
    isParseCompleted &&
      !validationError &&
      !(appliedParams.view === 'symbol' && !appliedParams.focus_path),
  );

  const graphQuery = useArchitectureGraphQuery(repositoryId, appliedParams, canQueryGraph);
  const rawGraph = graphQuery.data;

  // Reject stale responses belonging to a different repository, parse run, view, or focus path
  const graph =
    rawGraph &&
    rawGraph.repository_id === repositoryId &&
    (!parseStatus?.parse_run_id || rawGraph.parse_run_id === parseStatus.parse_run_id) &&
    rawGraph.view === appliedParams.view &&
    (rawGraph.focus_path ?? null) === (appliedParams.focus_path ?? null)
      ? rawGraph
      : undefined;

  const nodeMap = useMemo(() => {
    const map = new Map<string, ArchitectureGraphNode>();
    for (const node of graph?.nodes ?? []) {
      map.set(node.id, node);
    }
    return map;
  }, [graph?.nodes]);

  const edgeMap = useMemo(() => {
    const map = new Map<string, ArchitectureGraphEdge>();
    for (const edge of graph?.edges ?? []) {
      map.set(edge.id, edge);
    }
    return map;
  }, [graph?.edges]);

  const selectedNode = selectedNodeId ? (nodeMap.get(selectedNodeId) ?? null) : null;
  const selectedEdge = selectedEdgeId ? (edgeMap.get(selectedEdgeId) ?? null) : null;

  const applyDraftControls = (nextDraft: ArchitectureControlsDraft) => {
    setDraft(nextDraft);
    const checked = validateArchitectureControls(nextDraft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }
    setValidationError(null);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setAppliedParams(checked.params);
  };

  const handleViewChange = (nextView: ArchitectureGraphView) => {
    const nextDraft: ArchitectureControlsDraft = { ...draft, view: nextView };
    setDraft(nextDraft);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);

    if (nextView === 'symbol' && !nextDraft.focusPath.trim()) {
      setValidationError(null);
      return;
    }

    const checked = validateArchitectureControls(nextDraft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }
    setValidationError(null);
    setAppliedParams(checked.params);
  };

  const handleFocusPathChange = (nextFocusPath: string) => {
    const nextDraft: ArchitectureControlsDraft = { ...draft, focusPath: nextFocusPath };
    setDraft(nextDraft);
    const checked = validateArchitectureControls(nextDraft);
    if (!checked.valid) {
      if (nextDraft.view === 'symbol' && !nextFocusPath.trim()) {
        setValidationError(null);
      } else {
        setValidationError(checked.error);
      }
      return;
    }
    setValidationError(null);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setAppliedParams(checked.params);
  };

  const handleLimitsSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    applyDraftControls(draft);
  };

  const handleResetFilters = () => {
    const resetDraft: ArchitectureControlsDraft = {
      view: 'file',
      focusPath: '',
      includeExternal: false,
      includeCyclesOnly: false,
      maxNodesInput: String(DEFAULT_GRAPH_MAX_NODES),
      maxEdgesInput: String(DEFAULT_GRAPH_MAX_EDGES),
    };
    setDraft(resetDraft);
    setValidationError(null);
    setSelectedNodeId(null);
    setSelectedEdgeId(null);
    setAppliedParams(INITIAL_PARAMS);
    setResetTrigger((prev) => prev + 1);
  };

  const handleInspectSymbolGraph = (filePath: string) => {
    const nextDraft: ArchitectureControlsDraft = {
      ...draft,
      view: 'symbol',
      focusPath: filePath,
    };
    applyDraftControls(nextDraft);
    setResetTrigger((prev) => prev + 1);
  };

  if (repositoryQuery.isLoading) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading architecture workspace">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-[420px] w-full" />
      </div>
    );
  }

  if (repositoryQuery.isError || !repository) {
    return (
      <div className="space-y-4">
        <ErrorPanel
          title="Could not load repository for architecture graph"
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

  const graphError = graphQuery.isError ? graphQuery.error : null;
  const isTimeoutError = graphError instanceof ApiClientError && graphError.isTimeout;

  return (
    <div className="min-w-0 space-y-4">
      {/* Page Header */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-ink sm:text-xl">
              Architecture &amp; Dependency Graph
            </h1>
            {graph ? (
              <Badge variant="cyan">{graph.view} view</Badge>
            ) : null}
            {graph?.analysis_run_id ? (
              <Badge variant="violet" title={`M6 Analysis Run ${graph.analysis_run_id}`}>
                M6 overlay active
              </Badge>
            ) : null}
          </div>
          <p className="mt-0.5 text-xs text-ink-muted">
            Bounded static dependency &amp; containment graph for{' '}
            <span className="font-mono text-ink">
              {repository.owner}/{repository.name}
            </span>{' '}
            generated from persisted AST parse data (runs cleanly on Windows and WSL2).
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
          {selectedNode || selectedEdge ? (
            <Button
              variant="secondary"
              size="sm"
              className="xl:hidden"
              onClick={() => detailsSectionRef.current?.scrollIntoView?.({ behavior: 'smooth' })}
            >
              Jump to Inspector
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
                Complete repository ingestion and Stage 2 AST parsing on Overview before viewing
                the architecture dependency graph.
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
                  AST parsing required before architecture visualization
                </p>
                <Badge variant={parseStatus?.status === 'failed' ? 'danger' : 'warning'}>
                  {parseStatus?.status ?? 'not_parsed'}
                </Badge>
              </div>
              <p className="text-amber-200/85">
                {parseStatus?.error_message
                  ? parseStatus.error_message
                  : 'Run Stage 2 Python AST parsing on Overview first. Architecture graphs do not require FAISS, MiniLM, Ollama, or M6 static findings.'}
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
      ) : (
        <>
          {/* Graph Projection Controls */}
          <Card padding="md" className="space-y-3">
            <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
              {/* View Mode Selector */}
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-medium text-ink-muted">Graph View:</span>
                <div
                  role="group"
                  aria-label="Graph projection view"
                  className="inline-flex rounded-lg border border-border-strong bg-canvas p-0.5"
                >
                  {(['file', 'package', 'symbol'] as const).map((viewOption) => {
                    const active = draft.view === viewOption;
                    return (
                      <button
                        key={viewOption}
                        type="button"
                        aria-pressed={active}
                        onClick={() => handleViewChange(viewOption)}
                        className={`rounded-md px-3 py-1 text-xs font-medium capitalize transition-colors ${
                          active
                            ? 'bg-violet-600 text-white'
                            : 'text-ink-muted hover:text-ink'
                        }`}
                      >
                        {viewOption}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Filter Toggles & Actions */}
              <div className="flex flex-wrap items-center gap-3">
                <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-ink">
                  <input
                    type="checkbox"
                    checked={draft.includeExternal}
                    disabled={draft.view === 'symbol'}
                    onChange={(event) =>
                      applyDraftControls({
                        ...draft,
                        includeExternal: event.target.checked,
                      })
                    }
                    className="h-3.5 w-3.5 rounded border-border-strong bg-canvas text-violet-500"
                  />
                  <span className={draft.view === 'symbol' ? 'text-ink-subtle' : ''}>
                    Include External Packages
                  </span>
                </label>

                <label className="inline-flex cursor-pointer items-center gap-1.5 text-xs text-ink">
                  <input
                    type="checkbox"
                    checked={draft.includeCyclesOnly}
                    onChange={(event) =>
                      applyDraftControls({
                        ...draft,
                        includeCyclesOnly: event.target.checked,
                      })
                    }
                    className="h-3.5 w-3.5 rounded border-border-strong bg-canvas text-rose-500"
                  />
                  <span>Cycles Only</span>
                </label>

                <Button
                  variant="secondary"
                  size="sm"
                  isLoading={graphQuery.isFetching}
                  disabled={!canQueryGraph}
                  onClick={() => void graphQuery.refetch()}
                >
                  <span className="inline-flex items-center gap-1.5">
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Refresh</span>
                  </span>
                </Button>

                <Button variant="ghost" size="sm" onClick={handleResetFilters}>
                  <span className="inline-flex items-center gap-1.5">
                    <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Reset View</span>
                  </span>
                </Button>
              </div>
            </div>

            {/* Focus Path + Bounded Subgraph Limits */}
            <form
              onSubmit={handleLimitsSubmit}
              className="grid grid-cols-1 gap-2.5 border-t border-border-subtle pt-3 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_120px_120px_auto]"
            >
              <div className="min-w-0">
                <label
                  htmlFor="arch-focus-path"
                  className="mb-1 block text-[11px] font-medium text-ink-muted"
                >
                  {draft.view === 'symbol'
                    ? 'Focus File Path (Required for Symbol View)'
                    : 'Focus File or Directory Prefix (Optional)'}
                </label>
                {focusFileOptions.length > 0 ? (
                  <select
                    id="arch-focus-path"
                    value={draft.focusPath}
                    onChange={(event) => handleFocusPathChange(event.target.value)}
                    className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink"
                  >
                    <option value="">
                      {draft.view === 'symbol'
                        ? '-- Select a repository file path --'
                        : 'All repository modules'}
                    </option>
                    {focusFileOptions.map((item) => (
                      <option key={item.path} value={item.path}>
                        {item.path}
                        {item.language ? ` (${item.language})` : ''}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    id="arch-focus-path"
                    type="text"
                    value={draft.focusPath}
                    onChange={(event) => handleFocusPathChange(event.target.value)}
                    placeholder={
                      draft.view === 'symbol'
                        ? 'e.g. src/app.py'
                        : 'Optional repo-relative path...'
                    }
                    className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink placeholder:text-ink-subtle"
                  />
                )}
              </div>

              <div>
                <label
                  htmlFor="arch-max-nodes"
                  className="mb-1 block text-[11px] font-medium text-ink-muted"
                >
                  Max Nodes ({MIN_GRAPH_LIMIT}–{MAX_GRAPH_NODES})
                </label>
                <input
                  id="arch-max-nodes"
                  type="text"
                  inputMode="numeric"
                  value={draft.maxNodesInput}
                  onChange={(event) =>
                    setDraft((prev) => ({ ...prev, maxNodesInput: event.target.value }))
                  }
                  className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink"
                />
              </div>

              <div>
                <label
                  htmlFor="arch-max-edges"
                  className="mb-1 block text-[11px] font-medium text-ink-muted"
                >
                  Max Edges ({MIN_GRAPH_LIMIT}–{MAX_GRAPH_EDGES})
                </label>
                <input
                  id="arch-max-edges"
                  type="text"
                  inputMode="numeric"
                  value={draft.maxEdgesInput}
                  onChange={(event) =>
                    setDraft((prev) => ({ ...prev, maxEdgesInput: event.target.value }))
                  }
                  className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink"
                />
              </div>

              <div className="flex items-end">
                <Button type="submit" variant="secondary" size="sm" className="w-full sm:w-auto">
                  Apply Limits
                </Button>
              </div>
            </form>

            {validationError ? (
              <p role="alert" className="text-xs text-rose-300">
                {validationError}
              </p>
            ) : null}
          </Card>

          {/* Mandatory Symbol Focus Guidance */}
          {missingSymbolFocus ? (
            <Card padding="md" className="border-cyan-500/35 bg-cyan-950/15">
              <div className="flex items-start gap-2.5 text-xs">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
                <div className="space-y-1">
                  <p className="font-semibold text-cyan-100">
                    Select a focus file path to build the symbol graph
                  </p>
                  <p className="text-cyan-200/80">
                    Symbol view projects parsed symbols and containment relationships for one
                    selected repository file. Choose a file in{' '}
                    <span className="font-semibold text-ink">Focus File Path</span> above or switch
                    back to File / Package view.
                  </p>
                </div>
              </div>
            </Card>
          ) : graphQuery.isLoading ? (
            <div className="space-y-3" role="status" aria-label="Loading architecture graph">
              <Skeleton className="h-12 w-full" />
              <Skeleton className="h-[460px] w-full" />
            </div>
          ) : graphError ? (
            isTimeoutError ? (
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
                          Architecture graph request timed out
                        </h2>
                        <Badge variant="warning">Timeout</Badge>
                      </div>
                      <p className="text-amber-200/85">
                        The backend graph query exceeded the client wait window. Lower{' '}
                        <span className="font-mono">Max Nodes</span> /{' '}
                        <span className="font-mono">Max Edges</span> or retry cleanly.
                      </p>
                    </div>
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void graphQuery.refetch()}
                  >
                    Retry Graph
                  </Button>
                </div>
              </div>
            ) : (
              <div className="space-y-2">
                <ErrorPanel
                  title={
                    graphError instanceof ApiClientError && graphError.status === 409
                      ? 'Architecture graph blocked by repository parse state'
                      : 'Could not load architecture graph'
                  }
                  error={graphError}
                  onRetry={() => void graphQuery.refetch()}
                />
                <Link
                  to={`/repos/${encodeURIComponent(repositoryId)}`}
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
                >
                  <span>Open Overview Pipeline</span>
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
            )
          ) : graph ? (
            <>
              {/* Bounded / Truncation Banners */}
              {graph.truncated || graph.cycles_truncated ? (
                <div
                  role="status"
                  className="space-y-1.5 rounded-xl border border-amber-500/40 bg-amber-950/20 px-4 py-3 text-xs text-amber-100"
                >
                  {graph.truncated ? (
                    <div className="flex items-start gap-2">
                      <AlertTriangle
                        className="mt-0.5 h-4 w-4 shrink-0 text-amber-300"
                        aria-hidden="true"
                      />
                      <div>
                        <span className="font-semibold">Bounded subgraph returned:</span>{' '}
                        Showing {formatNumber(graph.metrics.returned_node_count)} of{' '}
                        {formatNumber(graph.metrics.full_node_count)} nodes and{' '}
                        {formatNumber(graph.metrics.returned_edge_count)} of{' '}
                        {formatNumber(graph.metrics.full_edge_count)} edges.{' '}
                        {graph.truncation_reason ?? ''}
                      </div>
                    </div>
                  ) : null}
                  {graph.cycles_truncated ? (
                    <p className="text-amber-200/90">
                      Circular dependency cycles exceeded the bounded display cap; only the first{' '}
                      {graph.cycles.length} cycle paths are shown.
                    </p>
                  ) : null}
                </div>
              ) : null}

              {/* Empty Valid Graph vs Interactive Canvas + Inspector */}
              {graph.nodes.length === 0 ? (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
                  <Card padding="lg" className="border-dashed text-center">
                    <Network
                      className="mx-auto h-9 w-9 text-ink-subtle"
                      aria-hidden="true"
                    />
                    <h2 className="mt-3 text-sm font-semibold text-ink">
                      {appliedParams.include_cycles_only
                        ? 'No circular dependencies in this view'
                        : 'No graph nodes match these filters'}
                    </h2>
                    <p className="mx-auto mt-1 max-w-md text-xs text-ink-muted">
                      {appliedParams.include_cycles_only
                        ? 'Parsed repository edges contain zero circular dependency cycles under the current filters.'
                        : 'Clear the Cycles Only toggle or focus path filter to inspect available modules.'}
                    </p>
                    <div className="mt-4 flex justify-center gap-2">
                      <Button variant="secondary" size="sm" onClick={handleResetFilters}>
                        Reset Filters
                      </Button>
                    </div>
                  </Card>

                  <div ref={detailsSectionRef}>
                    <ArchitectureDetailsPanel
                      repositoryId={repositoryId}
                      graph={graph}
                      selectedNode={null}
                      selectedEdge={null}
                      nodeMap={nodeMap}
                      onSelectNode={setSelectedNodeId}
                      onSelectEdge={setSelectedEdgeId}
                      onInspectSymbolGraph={handleInspectSymbolGraph}
                      onClearSelection={() => {
                        setSelectedNodeId(null);
                        setSelectedEdgeId(null);
                      }}
                    />
                  </div>
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1fr)_360px]">
                  <div className="min-w-0">
                    <ArchitectureCanvas
                      graph={graph}
                      selectedNodeId={selectedNodeId}
                      selectedEdgeId={selectedEdgeId}
                      onSelectNode={setSelectedNodeId}
                      onSelectEdge={setSelectedEdgeId}
                      resetTrigger={resetTrigger}
                    />
                  </div>

                  <div ref={detailsSectionRef} className="min-w-0">
                    <ArchitectureDetailsPanel
                      repositoryId={repositoryId}
                      graph={graph}
                      selectedNode={selectedNode}
                      selectedEdge={selectedEdge}
                      nodeMap={nodeMap}
                      onSelectNode={(id) => {
                        setSelectedEdgeId(null);
                        setSelectedNodeId(id);
                      }}
                      onSelectEdge={(id) => {
                        setSelectedNodeId(null);
                        setSelectedEdgeId(id);
                      }}
                      onInspectSymbolGraph={handleInspectSymbolGraph}
                      onClearSelection={() => {
                        setSelectedNodeId(null);
                        setSelectedEdgeId(null);
                      }}
                    />
                  </div>
                </div>
              )}
            </>
          ) : null}
        </>
      )}
    </div>
  );
}

export function ArchitecturePage() {
  const { repositoryId } = useParams<{ repositoryId?: string }>();

  return (
    <AppShell section="architecture">
      {repositoryId ? (
        <RepositoryArchitectureWorkspace key={repositoryId} repositoryId={repositoryId} />
      ) : (
        <GlobalArchitectureEmptyState />
      )}
    </AppShell>
  );
}
