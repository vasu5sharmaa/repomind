import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  Database,
  Loader2,
  RefreshCw,
  XCircle,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import { formatNumber, formatTimestamp } from '../../lib/format';
import type { IndexStatusResponse, RepositoryDetailResponse } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Skeleton } from '../ui/Skeleton';

export interface SearchReadinessBannerProps {
  repository: RepositoryDetailResponse;
  indexStatus?: IndexStatusResponse;
  isLoading: boolean;
  isFetching: boolean;
  error?: unknown;
  onRefresh: () => void;
}

export function SearchReadinessBanner({
  repository,
  indexStatus,
  isLoading,
  isFetching,
  error,
  onRefresh,
}: SearchReadinessBannerProps) {
  const overviewPath = `/repos/${encodeURIComponent(repository.id)}`;

  if (repository.status !== 'completed') {
    return (
      <Card padding="sm" aria-label="Semantic index readiness">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
            <div className="text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-ink">Repository ingestion incomplete</span>
                <Badge variant="warning">{repository.status}</Badge>
              </div>
              <p className="mt-1 text-ink-muted">
                Semantic search requires completed repository ingestion, AST parsing (for Python),
                and FAISS indexing on Overview.
              </p>
            </div>
          </div>
          <Link
            to={overviewPath}
            className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
          >
            <span>Open Overview Pipeline</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </Card>
    );
  }

  if (isLoading) {
    return (
      <Card padding="sm" aria-label="Checking semantic index readiness">
        <div className="flex items-center gap-3" role="status" aria-label="Checking index status">
          <Skeleton className="h-5 w-32" />
          <Skeleton className="h-4 w-64" />
        </div>
      </Card>
    );
  }

  if (error) {
    return (
      <ErrorPanel
        title="Unable to verify semantic index status"
        error={error}
        onRetry={onRefresh}
      />
    );
  }

  if (!indexStatus) {
    return null;
  }

  const effectiveStatus = indexStatus.status;

  if (effectiveStatus === 'completed' && !indexStatus.is_stale) {
    return (
      <Card padding="sm" aria-label="Semantic index readiness">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Badge variant="success">
              <CheckCircle2 className="h-3 w-3" aria-hidden="true" />
              <span>Index Ready</span>
            </Badge>
            <span className="font-mono text-ink-muted">{indexStatus.embedding_model}</span>
            <span aria-hidden="true" className="text-ink-subtle">
              ·
            </span>
            <span className="font-mono text-ink">
              {formatNumber(indexStatus.vector_count)} vectors
            </span>
            <span aria-hidden="true" className="text-ink-subtle">
              ·
            </span>
            <span className="font-mono text-ink-muted">
              {formatNumber(indexStatus.chunk_count)} chunks
            </span>
            {indexStatus.active_generation_id ? (
              <>
                <span aria-hidden="true" className="text-ink-subtle">
                  ·
                </span>
                <span className="font-mono text-ink-subtle" title={indexStatus.active_generation_id}>
                  gen {indexStatus.active_generation_id.slice(0, 8)}
                </span>
              </>
            ) : null}
            {indexStatus.indexed_at ? (
              <>
                <span aria-hidden="true" className="text-ink-subtle">
                  ·
                </span>
                <span className="text-ink-subtle">
                  Indexed {formatTimestamp(indexStatus.indexed_at)}
                </span>
              </>
            ) : null}
          </div>
          <Button
            variant="ghost"
            size="sm"
            onClick={onRefresh}
            isLoading={isFetching}
            className="self-start sm:self-auto"
          >
            <RefreshCw className="mr-1 inline h-3.5 w-3.5" aria-hidden="true" />
            Refresh status
          </Button>
        </div>
      </Card>
    );
  }

  if (effectiveStatus === 'building') {
    return (
      <div
        role="status"
        aria-label="Semantic index building"
        className="rounded-xl border border-cyan-500/35 bg-cyan-950/20 p-4 text-xs"
      >
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-cyan-300" aria-hidden="true" />
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-cyan-100">
                  FAISS semantic index is currently building
                </span>
                <Badge variant="cyan">Building</Badge>
              </div>
              <p className="text-cyan-200/85">
                Semantic search will unlock automatically once the active vector generation completes
                verification. Status refreshes automatically every few seconds while building.
              </p>
            </div>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={onRefresh}
            isLoading={isFetching}
            className="shrink-0"
          >
            <RefreshCw className="mr-1 inline h-3.5 w-3.5" aria-hidden="true" />
            Refresh status
          </Button>
        </div>
      </div>
    );
  }

  if (effectiveStatus === 'corrupt') {
    return (
      <div
        role="alert"
        aria-label="Semantic index corrupt"
        className="rounded-xl border border-rose-500/35 bg-rose-950/20 p-4 text-xs"
      >
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" aria-hidden="true" />
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-rose-100">
                  FAISS index integrity verification failed
                </span>
                <Badge variant="danger">Corrupt</Badge>
              </div>
              <p className="text-rose-200/90">
                The persisted vector artifacts failed checksum or count verification. Rebuild the
                FAISS index explicitly from the Overview Analysis Pipeline (in WSL2{' '}
                <span className="font-mono">repomind-phase0</span> when running on Windows hosts).
              </p>
            </div>
          </div>
          <Link
            to={overviewPath}
            className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-rose-400/40 bg-rose-950/40 px-3 text-xs font-medium text-rose-100 transition-colors hover:bg-rose-900/50"
          >
            <span>Rebuild in Overview</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>
    );
  }

  if (effectiveStatus === 'stale' || indexStatus.is_stale) {
    return (
      <div
        role="status"
        aria-label="Semantic index stale"
        className="rounded-xl border border-amber-500/35 bg-amber-950/20 p-4 text-xs"
      >
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold text-amber-100">
                  Semantic index is stale and requires rebuilding
                </span>
                <Badge variant="warning">Stale</Badge>
              </div>
              <p className="text-amber-200/85">
                Scanned files or the Python AST parse generation changed after the last FAISS build.
                Rebuild the vector index from Overview before querying so citations stay accurate.
              </p>
            </div>
          </div>
          <Link
            to={overviewPath}
            className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-amber-400/40 bg-amber-950/40 px-3 text-xs font-medium text-amber-100 transition-colors hover:bg-amber-900/50"
          >
            <span>Reindex in Overview</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>
    );
  }

  // Default: not_indexed
  return (
    <Card padding="sm" aria-label="Semantic index not built">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-start gap-2.5 text-xs">
          <Database className="mt-0.5 h-4 w-4 shrink-0 text-violet-300" aria-hidden="true" />
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-semibold text-ink">
                Repository has not been semantically indexed yet
              </span>
              <Badge variant="neutral">Not indexed</Badge>
            </div>
            <p className="text-ink-muted">
              Complete Python AST parsing (if applicable) and trigger Stage 3 Semantic Indexing on
              Overview before searching. Full CPU FAISS + <span className="font-mono">all-MiniLM-L6-v2</span>{' '}
              execution runs in WSL2 (<span className="font-mono">repomind-phase0</span>).
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button variant="ghost" size="sm" onClick={onRefresh} isLoading={isFetching}>
            <RefreshCw className="mr-1 inline h-3.5 w-3.5" aria-hidden="true" />
            Refresh
          </Button>
          <Link
            to={overviewPath}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-violet-500/50 bg-violet-600 px-3 text-xs font-medium text-white transition-colors hover:bg-violet-500"
          >
            <span>Open Pipeline</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>
    </Card>
  );
}
