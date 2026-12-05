import { ArrowUpRight, Braces, Info, Package } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ApiClientError } from '../../api/client';
import type {
  RepositoryImportsResponse,
  RepositorySymbolsResponse,
} from '../../types/api';
import { Badge } from '../ui/Badge';
import { Card } from '../ui/Card';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Skeleton } from '../ui/Skeleton';
import { Tabs } from '../ui/Tabs';

type InspectorTab = 'symbols' | 'imports';

export interface SymbolAndImportPanelProps {
  repositoryId?: string;
  filePath: string | null;
  fileLanguage: string | null;
  symbols?: RepositorySymbolsResponse;
  imports?: RepositoryImportsResponse;
  symbolsLoading?: boolean;
  importsLoading?: boolean;
  symbolsError?: unknown;
  importsError?: unknown;
  onRetrySymbols?: () => void;
  onRetryImports?: () => void;
  onSelectLine: (lineNumber: number) => void;
}

function isUnparsedError(error: unknown): boolean {
  return (
    error instanceof ApiClientError &&
    error.status === 409 &&
    (error.errorCode === 'repository_not_parsed' || error.errorCode === 'repository_not_ready')
  );
}

function isAstSupportedLanguage(language: string | null, filePath: string | null): boolean {
  if ((language ?? '').toLowerCase() === 'python') {
    return true;
  }
  const lowerPath = (filePath ?? '').toLowerCase();
  return lowerPath.endsWith('.py') || lowerPath.endsWith('.pyw') || lowerPath.endsWith('.pyi');
}

function UnparsedNotice({ repositoryId }: { repositoryId?: string }) {
  return (
    <div className="rounded-lg border border-amber-500/30 bg-amber-950/20 p-3 text-xs text-amber-100">
      <div className="flex items-start gap-2">
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
        <div className="space-y-1.5">
          <p className="font-medium">Repository code parsing has not run yet</p>
          <p className="text-amber-200/80">
            AST symbol and import extraction (M3) is not populated for this repository yet.
            Reading source code does not trigger parsing automatically.
          </p>
          {repositoryId ? (
            <Link
              to={`/repos/${encodeURIComponent(repositoryId)}`}
              className="inline-flex items-center gap-1 font-medium text-cyan-300 hover:underline"
            >
              <span>Run AST Parsing from Overview</span>
              <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
            </Link>
          ) : null}
        </div>
      </div>
    </div>
  );
}

export function SymbolAndImportPanel({
  repositoryId,
  filePath,
  fileLanguage,
  symbols,
  imports,
  symbolsLoading = false,
  importsLoading = false,
  symbolsError,
  importsError,
  onRetrySymbols,
  onRetryImports,
  onSelectLine,
}: SymbolAndImportPanelProps) {
  const [activeTab, setActiveTab] = useState<InspectorTab>('symbols');

  const symbolList = symbols?.symbols ?? [];
  const importList = imports?.imports ?? [];
  const astSupported = isAstSupportedLanguage(fileLanguage, filePath);

  return (
    <Card padding="none" className="flex flex-col overflow-hidden">
      <div className="flex items-center justify-between gap-2 border-b border-border-subtle px-3 py-2.5">
        <Tabs
          ariaLabel="Code structure inspector"
          activeId={activeTab}
          onChange={setActiveTab}
          items={[
            {
              id: 'symbols',
              label: 'Symbols',
              badge: symbols && !symbolsError ? symbolList.length : undefined,
              icon: <Braces className="h-3.5 w-3.5" aria-hidden="true" />,
            },
            {
              id: 'imports',
              label: 'Imports',
              badge: imports && !importsError ? importList.length : undefined,
              icon: <Package className="h-3.5 w-3.5" aria-hidden="true" />,
            },
          ]}
        />
      </div>

      <div className="max-h-[60vh] overflow-y-auto p-3">
        {!filePath ? (
          <p className="text-xs text-ink-muted">
            Select a file to inspect extracted symbols and import dependencies.
          </p>
        ) : activeTab === 'symbols' ? (
          symbolsLoading ? (
            <div className="space-y-2" role="status" aria-label="Loading file symbols">
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-5/6" />
            </div>
          ) : isUnparsedError(symbolsError) ? (
            <UnparsedNotice repositoryId={repositoryId} />
          ) : symbolsError ? (
            <ErrorPanel
              title="Unable to load symbols"
              error={symbolsError}
              onRetry={onRetrySymbols}
            />
          ) : symbolList.length === 0 ? (
            <p className="text-xs text-ink-muted">
              {astSupported
                ? 'No symbols extracted for this Python file (it may contain zero definitions or a per-file syntax error).'
                : `AST symbol extraction currently supports Python files; no symbols are extracted for ${fileLanguage ?? 'this file type'}.`}
            </p>
          ) : (
            <ul className="space-y-1.5" aria-label="Extracted file symbols">
              {symbolList.map((symbol, index) => (
                <li key={`${symbol.qualified_name}-${symbol.start_line}-${index}`}>
                  <button
                    type="button"
                    onClick={() => onSelectLine(symbol.start_line)}
                    className="group flex w-full items-start justify-between gap-2 rounded-lg border border-border-subtle bg-canvas/60 px-2.5 py-2 text-left text-xs transition-colors hover:border-violet-500/40 hover:bg-elevated"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Badge variant={symbol.kind === 'class' ? 'violet' : 'cyan'}>
                          {symbol.kind}
                        </Badge>
                        <span className="break-all font-mono font-medium text-ink">
                          {symbol.qualified_name}
                        </span>
                      </div>
                    </div>
                    <span className="inline-flex shrink-0 items-center gap-0.5 font-mono text-[11px] text-ink-subtle group-hover:text-cyan-300">
                      L{symbol.start_line}
                      {symbol.end_line > symbol.start_line ? `–${symbol.end_line}` : ''}
                      <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )
        ) : importsLoading ? (
          <div className="space-y-2" role="status" aria-label="Loading file imports">
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </div>
        ) : isUnparsedError(importsError) ? (
          <UnparsedNotice repositoryId={repositoryId} />
        ) : importsError ? (
          <ErrorPanel
            title="Unable to load imports"
            error={importsError}
            onRetry={onRetryImports}
          />
        ) : importList.length === 0 ? (
          <p className="text-xs text-ink-muted">
            {astSupported
              ? 'No import statements extracted for this Python file.'
              : `AST import extraction currently supports Python files; no imports are extracted for ${fileLanguage ?? 'this file type'}.`}
          </p>
        ) : (
          <ul className="space-y-1.5" aria-label="Extracted file imports">
            {importList.map((imp, index) => (
              <li key={`${imp.target_module}-${imp.line_number}-${index}`}>
                <button
                  type="button"
                  onClick={() => onSelectLine(imp.line_number)}
                  className="group flex w-full items-start justify-between gap-2 rounded-lg border border-border-subtle bg-canvas/60 px-2.5 py-2 text-left text-xs transition-colors hover:border-violet-500/40 hover:bg-elevated"
                >
                  <div className="min-w-0 space-y-1">
                    <p className="break-all font-mono font-medium text-ink">
                      {imp.target_module}
                    </p>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <Badge
                        variant={
                          imp.category === 'internal'
                            ? 'cyan'
                            : imp.category === 'unresolved'
                              ? 'warning'
                              : 'neutral'
                        }
                      >
                        {imp.category}
                      </Badge>
                      <Badge
                        variant={
                          imp.resolution_status === 'resolved' ? 'success' : 'warning'
                        }
                      >
                        {imp.resolution_status}
                      </Badge>
                    </div>
                  </div>
                  <span className="inline-flex shrink-0 items-center gap-0.5 font-mono text-[11px] text-ink-subtle group-hover:text-cyan-300">
                    L{imp.line_number}
                    <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Card>
  );
}
