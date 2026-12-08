import {
  AlertTriangle,
  ArrowLeft,
  ArrowUpRight,
  Clock,
  Info,
  RefreshCw,
  Search,
  Sparkles,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ApiClientError } from '../api/client';
import { AppShell } from '../components/layout/AppShell';
import { SearchForm } from '../components/search/SearchForm';
import type { SearchDraftState } from '../lib/searchUtils';
import { SearchReadinessBanner } from '../components/search/SearchReadinessBanner';
import { SearchResultCard } from '../components/search/SearchResultCard';
import { Badge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ErrorPanel } from '../components/ui/ErrorPanel';
import { Skeleton } from '../components/ui/Skeleton';
import {
  useIndexStatusQuery,
  useRepositoryQuery,
  useSemanticSearchMutation,
} from '../hooks/useRepositoryQueries';
import type { NormalizedSemanticSearchParams } from '../hooks/useRepositoryQueries';
import { formatNumber } from '../lib/format';
import type { SemanticSearchResponse } from '../types/api';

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

function hasDraftDiverged(
  draft: SearchDraftState,
  submitted: NormalizedSemanticSearchParams | null,
): boolean {
  if (!submitted) {
    return false;
  }
  const draftTopK = Number.parseInt(draft.topKInput.trim(), 10);
  return (
    draft.query.trim() !== submitted.query ||
    (draft.filePathPrefix.trim() || null) !== submitted.file_path_prefix ||
    (draft.language.trim() || null) !== submitted.language ||
    (draft.symbolType.trim() || null) !== submitted.symbol_type ||
    draftTopK !== submitted.top_k
  );
}

function GlobalSearchEmptyState() {
  const navigate = useNavigate();
  const [repoIdInput, setRepoIdInput] = useState('');

  const handleOpenRepo = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = repoIdInput.trim();
    if (!trimmed) {
      return;
    }
    navigate(`/repos/${encodeURIComponent(trimmed)}/search`);
  };

  return (
    <Card padding="lg" className="mx-auto max-w-2xl">
      <div className="flex flex-col items-start gap-4">
        <div className="flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-cyan-500/35 bg-cyan-500/15 text-cyan-300">
            <Search className="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-ink">
              Semantic Code Search
            </h1>
            <p className="mt-1 text-sm text-ink-muted">
              Select or ingest a repository first to search code chunks semantically with exact
              file and line citations.
            </p>
          </div>
        </div>

        <div className="w-full space-y-2 rounded-lg border border-border-subtle bg-canvas/60 p-4 text-xs leading-relaxed text-ink-muted">
          <p className="font-semibold text-ink">How semantic search prepares a repository:</p>
          <ol className="list-inside list-decimal space-y-1">
            <li>Ingest a public GitHub repository on Overview.</li>
            <li>Run Stage 2 Python AST parsing for symbol-aware chunks (when applicable).</li>
            <li>
              Build the Stage 3 FAISS CPU index (<span className="font-mono">all-MiniLM-L6-v2</span>{' '}
              in WSL2 <span className="font-mono">repomind-phase0</span>).
            </li>
          </ol>
        </div>

        <form onSubmit={handleOpenRepo} className="flex w-full flex-col gap-2 sm:flex-row">
          <input
            type="text"
            value={repoIdInput}
            onChange={(event) => setRepoIdInput(event.target.value)}
            placeholder="Or enter an indexed repository UUID..."
            aria-label="Repository ID"
            className="h-9 min-w-0 flex-1 rounded-lg border border-border-strong bg-canvas px-3 font-mono text-xs text-ink placeholder:text-ink-subtle"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={!repoIdInput.trim()}>
            Open Search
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

interface RepositorySearchWorkspaceProps {
  repositoryId: string;
}

function RepositorySearchWorkspace({ repositoryId }: RepositorySearchWorkspaceProps) {
  const repositoryQuery = useRepositoryQuery(repositoryId);
  const repository = repositoryQuery.data;
  const isIngestCompleted = repository?.status === 'completed';

  const indexStatusQuery = useIndexStatusQuery(repositoryId, Boolean(isIngestCompleted));
  const searchMutation = useSemanticSearchMutation(repositoryId);

  const [draft, setDraft] = useState<SearchDraftState>({
    query: '',
    topKInput: '10',
    filePathPrefix: '',
    language: '',
    symbolType: '',
  });
  const [lastSubmitted, setLastSubmitted] = useState<NormalizedSemanticSearchParams | null>(null);
  const [lastResult, setLastResult] = useState<SemanticSearchResponse | null>(null);

  const activeRepoRef = useRef(repositoryId);
  const searchEpochRef = useRef(0);

  useEffect(() => {
    activeRepoRef.current = repositoryId;
  }, [repositoryId]);

  const availableLanguages = useMemo(() => {
    if (!repository) {
      return [];
    }
    return Object.keys(repository.languages).sort((a, b) => a.localeCompare(b));
  }, [repository]);

  const indexStatus = indexStatusQuery.data;
  const activeGenerationId = indexStatus?.active_generation_id ?? null;
  const isSearchReady =
    Boolean(isIngestCompleted) &&
    indexStatus?.status === 'completed' &&
    !indexStatus.is_stale;

  const executeSearch = (params: NormalizedSemanticSearchParams) => {
    if (!isSearchReady || searchMutation.isPending) {
      return;
    }
    const submissionRepoId = repositoryId;
    const submissionEpoch = searchEpochRef.current + 1;
    searchEpochRef.current = submissionEpoch;
    const expectedGenId = activeGenerationId;

    setLastSubmitted(params);
    searchMutation.mutate(params, {
      onSuccess: (data) => {
        if (
          activeRepoRef.current !== submissionRepoId ||
          searchEpochRef.current !== submissionEpoch ||
          data.repository_id !== submissionRepoId
        ) {
          return;
        }
        if (expectedGenId && data.generation_id !== expectedGenId) {
          void indexStatusQuery.refetch();
        }
        setLastResult(data);
      },
      onError: (err) => {
        if (
          activeRepoRef.current !== submissionRepoId ||
          searchEpochRef.current !== submissionEpoch
        ) {
          return;
        }
        if (err instanceof ApiClientError && err.status === 409) {
          void indexStatusQuery.refetch();
        }
      },
    });
  };

  if (repositoryQuery.isLoading) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading repository search workspace">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-36 w-full" />
      </div>
    );
  }

  if (repositoryQuery.isError || !repository) {
    return (
      <div className="space-y-4">
        <ErrorPanel
          title="Could not load repository for search"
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

  const searchError = searchMutation.isError ? searchMutation.error : null;
  const isTimeoutError = searchError instanceof ApiClientError && searchError.isTimeout;
  const mlUnavailable = isMlUnavailableError(searchError);

  const generationMismatch = Boolean(
    isSearchReady &&
      lastResult &&
      lastResult.repository_id === repositoryId &&
      activeGenerationId &&
      lastResult.generation_id !== activeGenerationId,
  );

  const validSubmittedResult =
    isSearchReady &&
    !generationMismatch &&
    !searchError &&
    !searchMutation.isPending &&
    lastResult &&
    lastResult.repository_id === repositoryId &&
    (!activeGenerationId || lastResult.generation_id === activeGenerationId) &&
    lastSubmitted &&
    lastResult.query === lastSubmitted.query
      ? lastResult
      : null;

  const draftModified = hasDraftDiverged(draft, lastSubmitted);

  return (
    <div className="min-w-0 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold tracking-tight text-ink sm:text-xl">
            Semantic Code Search
          </h1>
          <p className="text-xs text-ink-muted">
            Query indexed code symbols and source windows with FAISS similarity ranking and exact
            citations.
          </p>
        </div>

        <Link
          to={`/repos/${encodeURIComponent(repositoryId)}`}
          className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Overview Pipeline</span>
        </Link>
      </div>

      <SearchReadinessBanner
        repository={repository}
        indexStatus={indexStatus}
        isLoading={indexStatusQuery.isLoading}
        isFetching={indexStatusQuery.isFetching}
        error={indexStatusQuery.error}
        onRefresh={() => void indexStatusQuery.refetch()}
      />

      <SearchForm
        draft={draft}
        onDraftChange={setDraft}
        availableLanguages={availableLanguages}
        searchEnabled={isSearchReady}
        isSubmitting={searchMutation.isPending}
        onSubmit={executeSearch}
      />

      {searchMutation.isPending ? (
        <div className="space-y-3" role="status" aria-label="Searching code semantics">
          <div className="flex items-center gap-2 text-xs text-cyan-200">
            <Sparkles className="h-4 w-4 animate-pulse" aria-hidden="true" />
            <span>Searching vector index for &ldquo;{lastSubmitted?.query}&rdquo;...</span>
          </div>
          <Skeleton className="h-40 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : searchError ? (
        isTimeoutError ? (
          <div
            role="alert"
            className="rounded-xl border border-amber-500/40 bg-amber-950/25 p-4 text-xs"
          >
            <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
              <div className="flex items-start gap-2.5">
                <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="font-semibold text-amber-100">
                      Search request timed out — completion unknown
                    </h2>
                    <Badge variant="warning">Timeout</Badge>
                  </div>
                  <p className="text-amber-200/85">
                    The client stopped waiting after the request timeout. Server completion is
                    unknown because the backend may still finish vector retrieval. Check index
                    readiness or retry when ready.
                  </p>
                </div>
              </div>
              {lastSubmitted && isSearchReady ? (
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() => executeSearch(lastSubmitted)}
                  className="shrink-0"
                >
                  <RefreshCw className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                  Retry Search
                </Button>
              ) : null}
            </div>
          </div>
        ) : mlUnavailable ? (
          <div className="space-y-2">
            <ErrorPanel
              title="Local CPU ML runtime unavailable on active backend"
              error={searchError}
              onRetry={lastSubmitted && isSearchReady ? () => executeSearch(lastSubmitted) : undefined}
            />
            <p className="rounded-lg border border-border-subtle bg-surface/80 px-3 py-2 text-xs text-ink-muted">
              Windows native ML libraries may be unavailable due to Smart App Control. Run the
              RepoMind backend inside WSL2 (<span className="font-mono">repomind-phase0</span>) with
              its separate Linux data directory to run live query embeddings and FAISS search.
            </p>
          </div>
        ) : searchError instanceof ApiClientError && searchError.status === 409 ? (
          <div className="space-y-2">
            <ErrorPanel
              title="Semantic search blocked by index state"
              error={searchError}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Link
                to={`/repos/${encodeURIComponent(repositoryId)}`}
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
              >
                <span>Open Overview Pipeline</span>
                <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
              </Link>
            </div>
          </div>
        ) : (
          <ErrorPanel
            title={
              searchError instanceof ApiClientError && searchError.status === 422
                ? 'Search validation failed'
                : 'Semantic search failed'
            }
            error={searchError}
            onRetry={
              searchError instanceof ApiClientError && searchError.status === 422
                ? undefined
                : lastSubmitted && isSearchReady
                  ? () => executeSearch(lastSubmitted)
                  : undefined
            }
          />
        )
      ) : generationMismatch && lastResult ? (
        <div
          role="status"
          aria-label="Search index generation changed"
          className="rounded-xl border border-amber-500/40 bg-amber-950/25 p-4 text-xs"
        >
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <p className="font-semibold text-amber-100">
                Active FAISS index generation changed — previous search results hidden
              </p>
              <p className="text-amber-200/85">
                Prior results came from generation{' '}
                <span className="font-mono">{lastResult.generation_id.slice(0, 8)}</span>, whereas
                the active index is now{' '}
                <span className="font-mono">{activeGenerationId?.slice(0, 8)}</span>. Submit again
                to search the rebuilt index.
              </p>
            </div>
            {lastSubmitted ? (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => executeSearch(lastSubmitted)}
                className="shrink-0"
              >
                <RefreshCw className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
                Search Updated Index
              </Button>
            ) : null}
          </div>
        </div>
      ) : validSubmittedResult ? (
        <div className="space-y-3">
          <div className="flex flex-col gap-2 rounded-xl border border-border-subtle bg-surface/80 px-4 py-3 text-xs sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-ink">
                Showing {formatNumber(validSubmittedResult.total_results)}{' '}
                {validSubmittedResult.total_results === 1 ? 'result' : 'results'}
              </span>
              <span className="text-ink-muted">for submitted query</span>
              <span className="max-w-full break-all rounded border border-border-strong bg-canvas px-2 py-0.5 font-mono text-cyan-200">
                {validSubmittedResult.query}
              </span>
              <span className="font-mono text-ink-subtle">
                top_k={validSubmittedResult.top_k}
              </span>
              {lastSubmitted?.language ? (
                <Badge variant="neutral">lang={lastSubmitted.language}</Badge>
              ) : null}
              {lastSubmitted?.symbol_type ? (
                <Badge variant="neutral">symbol={lastSubmitted.symbol_type}</Badge>
              ) : null}
              {lastSubmitted?.file_path_prefix ? (
                <Badge variant="neutral">prefix={lastSubmitted.file_path_prefix}</Badge>
              ) : null}
            </div>

            {draftModified ? (
              <span className="inline-flex items-center gap-1.5 text-[11px] text-amber-200">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                <span>Draft modified — submit to search updated inputs</span>
              </span>
            ) : null}
          </div>

          {validSubmittedResult.results.length === 0 ? (
            <Card padding="lg" className="text-center">
              <p className="text-sm font-medium text-ink">
                No matching code chunks found for &ldquo;{validSubmittedResult.query}&rdquo;
              </p>
              <p className="mt-1 text-xs text-ink-muted">
                Try broadening your natural-language description, increasing{' '}
                <span className="font-mono">top_k</span>, or clearing metadata filters.
              </p>
            </Card>
          ) : (
            <div className="space-y-3" aria-label="Semantic search results">
              {validSubmittedResult.results.map((item, idx) => (
                <SearchResultCard
                  key={`${validSubmittedResult.generation_id}-${item.vector_id}-${item.file_path}-${item.start_line}`}
                  repositoryId={repositoryId}
                  item={item}
                  rank={idx + 1}
                />
              ))}
            </div>
          )}
        </div>
      ) : isSearchReady ? (
        <Card padding="md" className="border-dashed">
          <div className="flex items-start gap-2.5 text-xs text-ink-muted">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
            <p>
              Enter a natural-language question or identifier concept above and press{' '}
              <span className="font-semibold text-ink">Search Code</span> (or{' '}
              <span className="font-mono">Enter</span>) to run semantic search. Queries never run
              automatically on page load.
            </p>
          </div>
        </Card>
      ) : null}
    </div>
  );
}

export function SearchPage() {
  const { repositoryId } = useParams<{ repositoryId?: string }>();

  return (
    <AppShell section="search">
      {repositoryId ? (
        <RepositorySearchWorkspace key={repositoryId} repositoryId={repositoryId} />
      ) : (
        <GlobalSearchEmptyState />
      )}
    </AppShell>
  );
}
