import { ArrowLeft, FolderTree, X } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { FileTree } from '../components/explorer/FileTree';
import { SourceCodeViewer } from '../components/explorer/SourceCodeViewer';
import { SymbolAndImportPanel } from '../components/explorer/SymbolAndImportPanel';
import { AppShell } from '../components/layout/AppShell';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ErrorPanel } from '../components/ui/ErrorPanel';
import {
  useAllRepositoryFilesQuery,
  useRepositoryFileContentQuery,
  useRepositoryFileImportsQuery,
  useRepositoryFileSymbolsQuery,
  useRepositoryQuery,
  useRepositoryStructureQuery,
} from '../hooks/useRepositoryQueries';
import { buildExplorerTree } from '../lib/fileTree';

function parsePositiveLineParam(raw: string | null): number | null {
  if (!raw) {
    return null;
  }
  if (!/^\d+$/.test(raw.trim())) {
    return null;
  }
  const parsed = Number.parseInt(raw.trim(), 10);
  return Number.isSafeInteger(parsed) && parsed >= 1 ? parsed : null;
}

export function ExplorerPage() {
  const { repositoryId } = useParams<{ repositoryId?: string }>();
  const [searchParams, setSearchParams] = useSearchParams();
  const [mobileFilesOpen, setMobileFilesOpen] = useState(false);

  const selectedPath = searchParams.get('file')?.trim() || null;
  const selectedLine = parsePositiveLineParam(searchParams.get('line'));

  const repositoryQuery = useRepositoryQuery(repositoryId);
  const structureQuery = useRepositoryStructureQuery(repositoryId);
  const allFilesQuery = useAllRepositoryFilesQuery(repositoryId);

  const contentQuery = useRepositoryFileContentQuery(repositoryId, selectedPath);
  const symbolsQuery = useRepositoryFileSymbolsQuery(repositoryId, selectedPath);
  const importsQuery = useRepositoryFileImportsQuery(repositoryId, selectedPath);

  useEffect(() => {
    if (!mobileFilesOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobileFilesOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [mobileFilesOpen]);

  const scannedFiles = useMemo(
    () => allFilesQuery.data?.files ?? [],
    [allFilesQuery.data],
  );

  const treeNodes = useMemo(
    () => buildExplorerTree(structureQuery.data?.structure, scannedFiles),
    [structureQuery.data?.structure, scannedFiles],
  );

  const availableLanguages = useMemo(() => {
    const langs = new Set<string>();
    for (const file of scannedFiles) {
      if (file.language) {
        langs.add(file.language);
      }
    }
    return Array.from(langs).sort((a, b) => a.localeCompare(b));
  }, [scannedFiles]);

  const selectedFileMetadata = useMemo(() => {
    if (!selectedPath) {
      return null;
    }
    return scannedFiles.find((item) => item.path === selectedPath) ?? null;
  }, [scannedFiles, selectedPath]);

  const resolvedLanguage =
    contentQuery.data?.language ?? selectedFileMetadata?.language ?? null;

  const handleSelectFile = (nextPath: string) => {
    const nextParams = new URLSearchParams(searchParams);
    nextParams.set('file', nextPath);
    nextParams.delete('line');
    setSearchParams(nextParams);
    setMobileFilesOpen(false);
  };

  const handleSelectLine = (lineNumber: number) => {
    if (!selectedPath || !Number.isSafeInteger(lineNumber) || lineNumber < 1) {
      return;
    }
    const nextParams = new URLSearchParams(searchParams);
    nextParams.set('file', selectedPath);
    nextParams.set('line', String(lineNumber));
    setSearchParams(nextParams);
  };

  if (!repositoryId) {
    return (
      <AppShell section="explorer">
        <Card padding="lg" className="mx-auto max-w-2xl">
          <div className="flex flex-col items-start gap-4">
            <div className="flex items-center gap-3">
              <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-violet-500/35 bg-violet-500/15 text-violet-300">
                <FolderTree className="h-5 w-5" aria-hidden="true" />
              </span>
              <div>
                <h1 className="text-xl font-semibold tracking-tight text-ink">
                  Repository Explorer
                </h1>
                <p className="mt-1 text-sm text-ink-muted">
                  Select or analyze a repository first to browse files and source code.
                </p>
              </div>
            </div>

            <Link
              to="/"
              className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3.5 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
            >
              <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Return to Overview</span>
            </Link>
          </div>
        </Card>
      </AppShell>
    );
  }

  const totalFiles =
    allFilesQuery.data?.total ?? repositoryQuery.data?.total_files ?? scannedFiles.length;
  const treeLoading = allFilesQuery.isLoading && structureQuery.isLoading;
  const treeError = allFilesQuery.error ?? structureQuery.error;

  const retryTree = () => {
    void allFilesQuery.refetch();
    void structureQuery.refetch();
  };

  return (
    <AppShell section="explorer">
      {repositoryQuery.isError ? (
        <ErrorPanel
          title="Could not load repository"
          error={repositoryQuery.error}
          onRetry={() => void repositoryQuery.refetch()}
        />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-ink sm:text-xl">
                Code Explorer
              </h1>
              <p className="text-xs text-ink-muted">
                Browse scanned repository files, read verified UTF-8 source, and jump via AST symbols.
              </p>
            </div>

            <Button
              variant="secondary"
              size="sm"
              onClick={() => setMobileFilesOpen(true)}
              className="lg:hidden"
            >
              <FolderTree className="mr-1.5 inline h-3.5 w-3.5" aria-hidden="true" />
              Browse Files
            </Button>
          </div>

          {mobileFilesOpen ? (
            <div
              className="fixed inset-0 z-50 flex lg:hidden"
              role="dialog"
              aria-modal="true"
              aria-label="Repository file tree drawer"
            >
              <div
                className="fixed inset-0 bg-black/70 backdrop-blur-sm"
                onClick={() => setMobileFilesOpen(false)}
                aria-hidden="true"
              />
              <div className="relative z-10 flex h-full w-80 max-w-[90vw] flex-col border-r border-border-strong bg-canvas p-3 shadow-2xl">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-semibold text-ink">Browse Files</span>
                  <button
                    type="button"
                    onClick={() => setMobileFilesOpen(false)}
                    aria-label="Close file tree drawer"
                    className="rounded-lg p-1 text-ink-muted hover:bg-elevated hover:text-ink"
                  >
                    <X className="h-4 w-4" aria-hidden="true" />
                  </button>
                </div>
                <FileTree
                  nodes={treeNodes}
                  totalFiles={totalFiles}
                  selectedPath={selectedPath}
                  onSelectFile={handleSelectFile}
                  availableLanguages={availableLanguages}
                  isLoading={treeLoading}
                  error={treeError}
                  onRetry={retryTree}
                  className="min-h-0 flex-1"
                />
              </div>
            </div>
          ) : null}

          <div className="flex flex-col gap-4 lg:flex-row lg:items-start">
            <aside className="hidden w-72 shrink-0 lg:block xl:w-80">
              <div className="max-h-[75vh] h-[75vh]">
                <FileTree
                  nodes={treeNodes}
                  totalFiles={totalFiles}
                  selectedPath={selectedPath}
                  onSelectFile={handleSelectFile}
                  availableLanguages={availableLanguages}
                  isLoading={treeLoading}
                  error={treeError}
                  onRetry={retryTree}
                />
              </div>
            </aside>

            <div className="min-w-0 flex-1 space-y-4">
              <div className="flex flex-col gap-4 xl:flex-row xl:items-start">
                <div className="min-w-0 flex-1">
                  <SourceCodeViewer
                    filePath={selectedPath}
                    contentResponse={contentQuery.data}
                    isLoading={contentQuery.isLoading}
                    error={contentQuery.error}
                    onRetry={() => void contentQuery.refetch()}
                    highlightedLine={selectedLine}
                    onSelectLine={handleSelectLine}
                    onOpenMobileFiles={() => setMobileFilesOpen(true)}
                  />
                </div>

                <div className="w-full shrink-0 xl:w-80">
                  <SymbolAndImportPanel
                    repositoryId={repositoryId}
                    filePath={selectedPath}
                    fileLanguage={resolvedLanguage}
                    symbols={symbolsQuery.data}
                    imports={importsQuery.data}
                    symbolsLoading={symbolsQuery.isLoading}
                    importsLoading={importsQuery.isLoading}
                    symbolsError={symbolsQuery.error}
                    importsError={importsQuery.error}
                    onRetrySymbols={() => void symbolsQuery.refetch()}
                    onRetryImports={() => void importsQuery.refetch()}
                    onSelectLine={handleSelectLine}
                  />
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </AppShell>
  );
}
