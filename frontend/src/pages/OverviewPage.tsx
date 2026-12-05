import {
  AlertCircle,
  ExternalLink,
  FileCode2,
  Files,
  Folder,
  FolderTree,
  GitBranch,
  HardDrive,
  Server,
  ShieldOff,
} from 'lucide-react';
import { useMemo, useState } from 'react';
import { useParams } from 'react-router-dom';
import { AppShell } from '../components/layout/AppShell';
import { RepositoryUrlForm } from '../components/repository/RepositoryUrlForm';
import { Badge } from '../components/ui/Badge';
import { Card, CardHeader } from '../components/ui/Card';
import { ErrorPanel } from '../components/ui/ErrorPanel';
import { OverviewSkeleton, Skeleton } from '../components/ui/Skeleton';
import { Tabs } from '../components/ui/Tabs';
import {
  useHealthQuery,
  useRepositoryFilesQuery,
  useRepositoryQuery,
  useRepositoryStructureQuery,
} from '../hooks/useRepositoryQueries';
import {
  formatBytes,
  formatNumber,
  formatPercent,
  formatTimestamp,
} from '../lib/format';
import type { DirectoryNode, LanguageStats } from '../types/api';

type OverviewTab = 'summary' | 'files' | 'structure';

const LANGUAGE_BAR_COLORS = [
  'bg-violet-500',
  'bg-cyan-400',
  'bg-emerald-400',
  'bg-amber-400',
  'bg-rose-400',
  'bg-sky-400',
];

function isDirectoryNode(value: unknown): value is DirectoryNode {
  return (
    typeof value === 'object' &&
    value !== null &&
    'name' in value &&
    'path' in value &&
    'type' in value
  );
}

function getSafeExternalUrl(rawUrl: string): string | null {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === 'https:' && parsed.hostname.toLowerCase() === 'github.com') {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

export function OverviewPage() {
  const { repositoryId } = useParams<{ repositoryId?: string }>();
  const [activeTab, setActiveTab] = useState<OverviewTab>('summary');

  const healthQuery = useHealthQuery();
  const repositoryQuery = useRepositoryQuery(repositoryId);
  const filesQuery = useRepositoryFilesQuery(
    activeTab === 'files' ? repositoryId : undefined,
    { limit: 20, offset: 0 },
  );
  const structureQuery = useRepositoryStructureQuery(
    activeTab === 'structure' ? repositoryId : undefined,
  );

  const repository = repositoryQuery.data;

  const sortedLanguages = useMemo<Array<[string, LanguageStats]>>(() => {
    if (!repository) {
      return [];
    }
    return Object.entries(repository.languages).sort(
      (a, b) => b[1].percentage - a[1].percentage || b[1].line_count - a[1].line_count,
    );
  }, [repository]);

  const sortedExcludedReasons = useMemo<Array<[string, number]>>(() => {
    if (!repository) {
      return [];
    }
    return Object.entries(repository.excluded_reasons).sort((a, b) => b[1] - a[1]);
  }, [repository]);

  const structureRoot = useMemo<DirectoryNode | null>(() => {
    if (!structureQuery.data) {
      return null;
    }
    return isDirectoryNode(structureQuery.data.structure)
      ? structureQuery.data.structure
      : null;
  }, [structureQuery.data]);

  const safeRepoUrl = repository ? getSafeExternalUrl(repository.url) : null;

  return (
    <AppShell section="overview">
      {!repositoryId ? (
        <div className="space-y-6">
          <div className="space-y-2">
            <h1 className="text-2xl font-semibold tracking-tight text-ink sm:text-3xl">
              Repository Intelligence Workspace
            </h1>
            <p className="max-w-2xl text-sm text-ink-muted">
              Clone and inspect public GitHub repositories locally with bounded resource
              limits and real FastAPI metadata telemetry.
            </p>
          </div>

          <RepositoryUrlForm />

          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader
                title="Waiting for a repository"
                description="Overview metrics populate strictly from backend ingestion data — no placeholder numbers are shown."
              />
              <div className="mt-4 rounded-lg border border-dashed border-border-strong bg-canvas/50 p-6 text-center">
                <FolderTree
                  className="mx-auto h-8 w-8 text-ink-subtle"
                  aria-hidden="true"
                />
                <p className="mt-3 text-sm font-medium text-ink">
                  No repository is selected in this workspace
                </p>
                <p className="mx-auto mt-1 max-w-md text-xs text-ink-muted">
                  Enter any public <span className="font-mono text-ink">https://github.com/owner/repo</span>{' '}
                  URL above to view indexed files, lines of code, language share, and
                  important manifests.
                </p>
              </div>
            </Card>

            <Card>
              <CardHeader
                title="Backend Runtime"
                description="Live status from GET /api/health"
                action={<Server className="h-4 w-4 text-cyan-300" aria-hidden="true" />}
              />
              {healthQuery.isLoading ? (
                <div className="mt-4 space-y-2.5">
                  <Skeleton className="h-4 w-32" />
                  <Skeleton className="h-4 w-44" />
                  <Skeleton className="h-4 w-36" />
                </div>
              ) : healthQuery.isError ? (
                <div className="mt-4">
                  <ErrorPanel
                    title="Backend unreachable"
                    error={healthQuery.error}
                    onRetry={() => void healthQuery.refetch()}
                  />
                </div>
              ) : healthQuery.data ? (
                <dl className="mt-4 space-y-2.5 text-xs">
                  <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2">
                    <dt className="text-ink-subtle">Status</dt>
                    <dd>
                      <Badge variant="success">{healthQuery.data.status}</Badge>
                    </dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2">
                    <dt className="text-ink-subtle">Service</dt>
                    <dd className="font-mono text-ink">{healthQuery.data.service}</dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2">
                    <dt className="text-ink-subtle">Version</dt>
                    <dd className="font-mono text-ink">{healthQuery.data.version}</dd>
                  </div>
                  <div className="flex items-center justify-between gap-2 border-b border-border-subtle pb-2">
                    <dt className="text-ink-subtle">Environment</dt>
                    <dd className="font-mono text-ink">{healthQuery.data.environment}</dd>
                  </div>
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-ink-subtle">Python</dt>
                    <dd className="font-mono text-ink">{healthQuery.data.python_version}</dd>
                  </div>
                </dl>
              ) : null}
            </Card>
          </div>
        </div>
      ) : repositoryQuery.isLoading ? (
        <div className="space-y-6">
          <OverviewSkeleton />
        </div>
      ) : repositoryQuery.isError ? (
        <div className="space-y-6">
          <ErrorPanel
            title="Could not load repository metadata"
            error={repositoryQuery.error}
            onRetry={() => void repositoryQuery.refetch()}
          />
          <RepositoryUrlForm compact />
        </div>
      ) : repository ? (
        <div className="space-y-6">
          <Card>
            <div className="flex flex-col gap-4 sm:flex-row sm:items-start sm:justify-between">
              <div className="min-w-0 space-y-2">
                <div className="flex flex-wrap items-center gap-2.5">
                  <h1 className="break-words text-xl font-semibold tracking-tight text-ink sm:text-2xl">
                    {repository.owner}/{repository.name}
                  </h1>
                  <Badge
                    variant={
                      repository.status === 'ready' || repository.status === 'parsed'
                        ? 'success'
                        : repository.status === 'failed'
                          ? 'danger'
                          : 'cyan'
                    }
                  >
                    {repository.status}
                  </Badge>
                  {repository.default_branch ? (
                    <Badge variant="neutral">
                      <GitBranch className="mr-1 h-3 w-3" aria-hidden="true" />
                      {repository.default_branch}
                    </Badge>
                  ) : null}
                </div>

                {repository.description ? (
                  <p className="max-w-3xl break-words text-sm text-ink-muted">
                    {repository.description}
                  </p>
                ) : (
                  <p className="text-xs italic text-ink-subtle">
                    No repository description provided.
                  </p>
                )}

                <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-subtle">
                  <span>Created {formatTimestamp(repository.created_at)}</span>
                  <span>Updated {formatTimestamp(repository.updated_at)}</span>
                </div>
              </div>

              {safeRepoUrl ? (
                <a
                  href={safeRepoUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
                >
                  <span>View on GitHub</span>
                  <ExternalLink className="h-3.5 w-3.5 text-ink-muted" aria-hidden="true" />
                </a>
              ) : null}
            </div>

            {repository.error_message ? (
              <div
                role="alert"
                className="mt-4 flex items-start gap-2.5 rounded-lg border border-amber-500/35 bg-amber-950/25 p-3 text-xs text-amber-200"
              >
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
                <p className="break-words">{repository.error_message}</p>
              </div>
            ) : null}
          </Card>

          <section aria-label="Repository summary metrics">
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Card padding="md">
                <div className="flex items-center justify-between text-ink-subtle">
                  <span className="text-xs font-medium">Indexed Files</span>
                  <Files className="h-4 w-4 text-violet-300" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-semibold tracking-tight text-ink">
                  {formatNumber(repository.total_files)}
                </p>
                <p className="mt-1 text-xs text-ink-muted">Eligible source & text files</p>
              </Card>

              <Card padding="md">
                <div className="flex items-center justify-between text-ink-subtle">
                  <span className="text-xs font-medium">Total Lines</span>
                  <FileCode2 className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-semibold tracking-tight text-ink">
                  {formatNumber(repository.total_lines)}
                </p>
                <p className="mt-1 text-xs text-ink-muted">Scanned line count</p>
              </Card>

              <Card padding="md">
                <div className="flex items-center justify-between text-ink-subtle">
                  <span className="text-xs font-medium">Indexed Size</span>
                  <HardDrive className="h-4 w-4 text-emerald-300" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-semibold tracking-tight text-ink">
                  {formatBytes(repository.total_size_bytes)}
                </p>
                <p className="mt-1 text-xs text-ink-muted">Within 50 MB workspace cap</p>
              </Card>

              <Card padding="md">
                <div className="flex items-center justify-between text-ink-subtle">
                  <span className="text-xs font-medium">Excluded Files</span>
                  <ShieldOff className="h-4 w-4 text-amber-300" aria-hidden="true" />
                </div>
                <p className="mt-2 text-2xl font-semibold tracking-tight text-ink">
                  {formatNumber(repository.excluded_files_count)}
                </p>
                <p className="mt-1 text-xs text-ink-muted">Secrets, binaries, or oversized</p>
              </Card>
            </div>
          </section>

          <div className="space-y-4">
            <Tabs
              ariaLabel="Repository overview inspection tabs"
              activeId={activeTab}
              onChange={setActiveTab}
              items={[
                {
                  id: 'summary',
                  label: 'Summary & Languages',
                  badge: sortedLanguages.length,
                },
                {
                  id: 'files',
                  label: 'Indexed Files Preview',
                  badge: formatNumber(repository.total_files),
                },
                {
                  id: 'structure',
                  label: 'Directory Root',
                },
              ]}
            />

            {activeTab === 'summary' ? (
              <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
                <Card className="lg:col-span-2">
                  <CardHeader
                    title="Language Breakdown"
                    description="Calculated from indexed repository files."
                  />

                  {sortedLanguages.length === 0 ? (
                    <p className="mt-4 text-xs text-ink-muted">
                      No recognized programming languages were detected in the indexed files.
                    </p>
                  ) : (
                    <div className="mt-4 space-y-4">
                      <div
                        className="flex h-2.5 w-full overflow-hidden rounded-full bg-canvas"
                        aria-hidden="true"
                      >
                        {sortedLanguages.map(([language, stats], index) => {
                          const width = Math.max(0, Math.min(100, stats.percentage));
                          const barColor =
                            LANGUAGE_BAR_COLORS[index % LANGUAGE_BAR_COLORS.length];
                          return (
                            <div
                              key={language}
                              className={`${barColor} h-full`}
                              style={{ width: `${width}%` }}
                              title={`${language}: ${formatPercent(stats.percentage)}`}
                            />
                          );
                        })}
                      </div>

                      <div className="overflow-x-auto">
                        <table className="w-full text-left text-xs">
                          <thead className="border-b border-border-subtle text-ink-subtle">
                            <tr>
                              <th className="py-2 pr-3 font-medium">Language</th>
                              <th className="py-2 px-3 text-right font-medium">Files</th>
                              <th className="py-2 px-3 text-right font-medium">Lines</th>
                              <th className="py-2 px-3 text-right font-medium">Size</th>
                              <th className="py-2 pl-3 text-right font-medium">Share</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border-subtle/70">
                            {sortedLanguages.map(([language, stats], index) => {
                              const dotColor =
                                LANGUAGE_BAR_COLORS[index % LANGUAGE_BAR_COLORS.length];
                              return (
                                <tr key={language}>
                                  <td className="py-2.5 pr-3 font-medium text-ink">
                                    <span className="inline-flex items-center gap-2">
                                      <span
                                        className={`h-2 w-2 rounded-full ${dotColor}`}
                                        aria-hidden="true"
                                      />
                                      <span className="break-words">{language}</span>
                                    </span>
                                  </td>
                                  <td className="py-2.5 px-3 text-right font-mono text-ink-muted">
                                    {formatNumber(stats.file_count)}
                                  </td>
                                  <td className="py-2.5 px-3 text-right font-mono text-ink-muted">
                                    {formatNumber(stats.line_count)}
                                  </td>
                                  <td className="py-2.5 px-3 text-right font-mono text-ink-muted">
                                    {formatBytes(stats.size_bytes)}
                                  </td>
                                  <td className="py-2.5 pl-3 text-right font-mono text-ink">
                                    {formatPercent(stats.percentage)}
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </Card>

                <div className="space-y-6">
                  <Card>
                    <CardHeader
                      title="Important Files"
                      description="Entrypoints, manifests, and key configs."
                    />
                    {repository.important_files.length === 0 ? (
                      <p className="mt-4 text-xs text-ink-muted">
                        No key project manifests identified.
                      </p>
                    ) : (
                      <ul className="mt-4 space-y-1.5">
                        {repository.important_files.map((filePath) => (
                          <li
                            key={filePath}
                            className="break-all rounded-md border border-border-subtle bg-canvas/60 px-2.5 py-1.5 font-mono text-xs text-ink"
                          >
                            {filePath}
                          </li>
                        ))}
                      </ul>
                    )}
                  </Card>

                  <Card>
                    <CardHeader
                      title="Scan Exclusions"
                      description="Safety filters applied during ingestion."
                    />
                    {sortedExcludedReasons.length === 0 ? (
                      <p className="mt-4 text-xs text-ink-muted">
                        No files were excluded during ingestion.
                      </p>
                    ) : (
                      <dl className="mt-4 space-y-2 text-xs">
                        {sortedExcludedReasons.map(([reason, count]) => (
                          <div
                            key={reason}
                            className="flex items-center justify-between gap-2 rounded-md border border-border-subtle bg-canvas/50 px-2.5 py-1.5"
                          >
                            <dt className="break-words text-ink-muted">{reason}</dt>
                            <dd className="font-mono font-medium text-ink">
                              {formatNumber(count)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </Card>
                </div>
              </div>
            ) : null}

            {activeTab === 'files' ? (
              <Card>
                <CardHeader
                  title="Indexed Files Sample"
                  description="First 20 indexed files returned by GET /api/repositories/{id}/files. Full tree & code viewer arrive in M7.2."
                />
                {filesQuery.isLoading ? (
                  <div className="mt-4 space-y-2">
                    <Skeleton className="h-8 w-full" />
                    <Skeleton className="h-8 w-full" />
                    <Skeleton className="h-8 w-full" />
                  </div>
                ) : filesQuery.isError ? (
                  <div className="mt-4">
                    <ErrorPanel
                      title="Could not load repository files"
                      error={filesQuery.error}
                      onRetry={() => void filesQuery.refetch()}
                    />
                  </div>
                ) : filesQuery.data && filesQuery.data.files.length > 0 ? (
                  <div className="mt-4 overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-border-subtle text-ink-subtle">
                        <tr>
                          <th className="py-2 pr-3 font-medium">Path</th>
                          <th className="py-2 px-3 font-medium">Language</th>
                          <th className="py-2 px-3 text-right font-medium">Lines</th>
                          <th className="py-2 pl-3 text-right font-medium">Size</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border-subtle/70">
                        {filesQuery.data.files.map((file) => (
                          <tr key={file.path}>
                            <td className="break-all py-2 pr-3 font-mono text-ink">
                              {file.path}
                            </td>
                            <td className="py-2 px-3 text-ink-muted">
                              {file.language ?? '—'}
                            </td>
                            <td className="py-2 px-3 text-right font-mono text-ink-muted">
                              {formatNumber(file.line_count)}
                            </td>
                            <td className="py-2 pl-3 text-right font-mono text-ink-muted">
                              {formatBytes(file.size_bytes)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="mt-4 text-xs text-ink-muted">No indexed files found.</p>
                )}
              </Card>
            ) : null}

            {activeTab === 'structure' ? (
              <Card>
                <CardHeader
                  title="Top-Level Directory Structure"
                  description="Root entries from GET /api/repositories/{id}/structure. Full interactive explorer arrives in M7.2."
                />
                {structureQuery.isLoading ? (
                  <div className="mt-4 space-y-2">
                    <Skeleton className="h-7 w-1/2" />
                    <Skeleton className="h-7 w-2/3" />
                    <Skeleton className="h-7 w-1/3" />
                  </div>
                ) : structureQuery.isError ? (
                  <div className="mt-4">
                    <ErrorPanel
                      title="Could not load repository structure"
                      error={structureQuery.error}
                      onRetry={() => void structureQuery.refetch()}
                    />
                  </div>
                ) : structureRoot && structureRoot.children && structureRoot.children.length > 0 ? (
                  <ul className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                    {structureRoot.children.map((node) => (
                      <li
                        key={node.path || node.name}
                        className="flex items-center justify-between gap-2 rounded-lg border border-border-subtle bg-canvas/60 px-3 py-2 text-xs"
                      >
                        <span className="flex min-w-0 items-center gap-2">
                          {node.type === 'directory' ? (
                            <Folder className="h-4 w-4 shrink-0 text-violet-300" aria-hidden="true" />
                          ) : (
                            <FileCode2 className="h-4 w-4 shrink-0 text-cyan-300" aria-hidden="true" />
                          )}
                          <span className="truncate font-mono text-ink">{node.name}</span>
                        </span>
                        <Badge variant="neutral">{node.type}</Badge>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="mt-4 text-xs text-ink-muted">
                    No directory entries returned.
                  </p>
                )}
              </Card>
            ) : null}
          </div>

          <RepositoryUrlForm compact />
        </div>
      ) : null}
    </AppShell>
  );
}
