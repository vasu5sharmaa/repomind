import {
  ChevronDown,
  ChevronRight,
  FileCode2,
  FileJson,
  FileText,
  Folder,
  FolderOpen,
  Search,
  Star,
  X,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import {
  filterExplorerTree,
  flattenVisibleTree,
  getAncestorDirectoryPaths,
} from '../../lib/fileTree';
import type { ExplorerTreeNode, FlattenedTreeItem } from '../../lib/fileTree';
import { formatNumber } from '../../lib/format';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Skeleton } from '../ui/Skeleton';

const MAX_RENDERED_TREE_ROWS = 350;

export interface FileTreeProps {
  nodes: ExplorerTreeNode[];
  totalFiles: number;
  selectedPath: string | null;
  onSelectFile: (filePath: string) => void;
  availableLanguages: string[];
  isLoading?: boolean;
  error?: unknown;
  onRetry?: () => void;
  className?: string;
}

function getFileIcon(language: string | null) {
  const lower = (language ?? '').toLowerCase();
  if (lower === 'json' || lower === 'toml' || lower === 'yaml') {
    return FileJson;
  }
  if (lower === 'markdown' || lower === 'text') {
    return FileText;
  }
  return FileCode2;
}

export function FileTree({
  nodes,
  totalFiles,
  selectedPath,
  onSelectFile,
  availableLanguages,
  isLoading = false,
  error,
  onRetry,
  className = '',
}: FileTreeProps) {
  const [searchQuery, setSearchQuery] = useState('');
  const [languageFilter, setLanguageFilter] = useState('');
  const [manualExpanded, setManualExpanded] = useState<Set<string>>(() => {
    const initial = new Set<string>();
    for (const node of nodes) {
      if (node.type === 'directory') {
        initial.add(node.path);
      }
    }
    return initial;
  });
  const [renderLimit, setRenderLimit] = useState(MAX_RENDERED_TREE_ROWS);
  const [focusedPath, setFocusedPath] = useState<string | null>(selectedPath);
  const rowRefs = useRef<Map<string, HTMLButtonElement>>(new Map());

  const hasFilters = Boolean(searchQuery.trim() || languageFilter.trim());

  const filtered = useMemo(
    () => filterExplorerTree(nodes, searchQuery, languageFilter),
    [nodes, searchQuery, languageFilter],
  );

  // Auto-expand top-level directories when tree first arrives
  useEffect(() => {
    if (nodes.length === 0) {
      return;
    }
    setManualExpanded((prev) => {
      if (prev.size > 0) {
        return prev;
      }
      const next = new Set<string>();
      for (const node of nodes) {
        if (node.type === 'directory') {
          next.add(node.path);
        }
      }
      return next;
    });
  }, [nodes]);

  // Expand ancestors of deep-linked or selected file automatically
  useEffect(() => {
    if (!selectedPath) {
      return;
    }
    const ancestors = getAncestorDirectoryPaths(selectedPath);
    if (ancestors.length === 0) {
      return;
    }
    setManualExpanded((prev) => {
      let changed = false;
      const next = new Set(prev);
      for (const dirPath of ancestors) {
        if (!next.has(dirPath)) {
          next.add(dirPath);
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [selectedPath]);

  const effectiveExpanded = useMemo(() => {
    if (hasFilters) {
      return filtered.autoExpandedPaths;
    }
    return manualExpanded;
  }, [hasFilters, filtered.autoExpandedPaths, manualExpanded]);

  const allVisibleRows = useMemo(
    () => flattenVisibleTree(filtered.nodes, effectiveExpanded),
    [filtered.nodes, effectiveExpanded],
  );

  const visibleRows = useMemo(() => {
    if (allVisibleRows.length <= renderLimit) {
      return allVisibleRows;
    }
    return allVisibleRows.slice(0, renderLimit);
  }, [allVisibleRows, renderLimit]);

  const toggleDirectory = (dirPath: string) => {
    setManualExpanded((prev) => {
      const next = new Set(prev);
      if (next.has(dirPath)) {
        next.delete(dirPath);
      } else {
        next.add(dirPath);
      }
      return next;
    });
  };

  const handleClearFilters = () => {
    setSearchQuery('');
    setLanguageFilter('');
    setRenderLimit(MAX_RENDERED_TREE_ROWS);
  };

  const focusRowByIndex = (index: number) => {
    const targetItem = visibleRows[index];
    if (!targetItem) {
      return;
    }
    setFocusedPath(targetItem.node.path);
    rowRefs.current.get(targetItem.node.path)?.focus();
  };

  const handleRowKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    item: FlattenedTreeItem,
    index: number,
  ) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (index + 1 < visibleRows.length) {
        focusRowByIndex(index + 1);
      }
      return;
    }

    if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (index - 1 >= 0) {
        focusRowByIndex(index - 1);
      }
      return;
    }

    if (event.key === 'ArrowRight') {
      event.preventDefault();
      if (item.node.type === 'directory') {
        if (!item.isExpanded) {
          toggleDirectory(item.node.path);
        } else if (index + 1 < visibleRows.length && visibleRows[index + 1].depth > item.depth) {
          focusRowByIndex(index + 1);
        }
      }
      return;
    }

    if (event.key === 'ArrowLeft') {
      event.preventDefault();
      if (item.node.type === 'directory' && item.isExpanded && !hasFilters) {
        toggleDirectory(item.node.path);
      } else {
        const parentPath = item.node.path.includes('/')
          ? item.node.path.slice(0, item.node.path.lastIndexOf('/'))
          : null;
        if (parentPath) {
          const parentIndex = visibleRows.findIndex((r) => r.node.path === parentPath);
          if (parentIndex >= 0) {
            focusRowByIndex(parentIndex);
          }
        }
      }
      return;
    }

    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      if (item.node.type === 'directory') {
        if (!hasFilters) {
          toggleDirectory(item.node.path);
        }
      } else {
        onSelectFile(item.node.path);
      }
    }
  };

  return (
    <div
      className={`flex h-full flex-col rounded-xl border border-border-subtle bg-surface/90 ${className}`.trim()}
    >
      <div className="space-y-2.5 border-b border-border-subtle p-3">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
            Repository Files
          </h2>
          <Badge variant="neutral">{formatNumber(totalFiles)}</Badge>
        </div>

        <div className="relative">
          <Search
            className="pointer-events-none absolute left-2.5 top-2.5 h-3.5 w-3.5 text-ink-subtle"
            aria-hidden="true"
          />
          <input
            type="search"
            value={searchQuery}
            onChange={(event) => {
              setSearchQuery(event.target.value);
              setRenderLimit(MAX_RENDERED_TREE_ROWS);
            }}
            placeholder="Filter files by name or path..."
            aria-label="Filter repository files"
            className="h-8 w-full rounded-lg border border-border-strong bg-canvas pl-8 pr-3 text-xs text-ink placeholder:text-ink-subtle focus-visible:outline-cyan-400"
          />
        </div>

        <div className="flex items-center gap-2">
          <select
            value={languageFilter}
            onChange={(event) => {
              setLanguageFilter(event.target.value);
              setRenderLimit(MAX_RENDERED_TREE_ROWS);
            }}
            aria-label="Filter by language"
            className="h-8 min-w-0 flex-1 rounded-lg border border-border-strong bg-canvas px-2.5 text-xs text-ink"
          >
            <option value="">All languages</option>
            {availableLanguages.map((lang) => (
              <option key={lang} value={lang}>
                {lang}
              </option>
            ))}
          </select>

          {hasFilters ? (
            <Button
              variant="ghost"
              size="sm"
              onClick={handleClearFilters}
              aria-label="Clear file filters"
              className="shrink-0 px-2"
            >
              <X className="mr-1 inline h-3 w-3" aria-hidden="true" />
              Clear
            </Button>
          ) : null}
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-2">
        {isLoading ? (
          <div className="space-y-2 p-2" role="status" aria-label="Loading file tree">
            <Skeleton className="h-6 w-full" />
            <Skeleton className="h-6 w-5/6" />
            <Skeleton className="h-6 w-4/5" />
            <Skeleton className="h-6 w-full" />
          </div>
        ) : error ? (
          <div className="p-1">
            <ErrorPanel
              title="Failed to load file tree"
              error={error}
              onRetry={onRetry}
            />
          </div>
        ) : visibleRows.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border-subtle bg-canvas/50 p-4 text-center text-xs text-ink-muted">
            {hasFilters ? (
              <div className="space-y-2">
                <p>No scanned files match the current filter.</p>
                <Button variant="secondary" size="sm" onClick={handleClearFilters}>
                  Reset filters
                </Button>
              </div>
            ) : (
              <p>No scanned files are available in this repository.</p>
            )}
          </div>
        ) : (
          <div role="tree" aria-label="Repository directory tree" className="space-y-0.5">
            {visibleRows.map((item, index) => {
              const isDir = item.node.type === 'directory';
              const isSelected = !isDir && item.node.path === selectedPath;
              const FileIcon = getFileIcon(item.node.language);
              const tabIndex =
                focusedPath === item.node.path ||
                (!focusedPath && (selectedPath ? isSelected : index === 0))
                  ? 0
                  : -1;

              return (
                <button
                  key={item.node.path}
                  ref={(el) => {
                    if (el) {
                      rowRefs.current.set(item.node.path, el);
                    } else {
                      rowRefs.current.delete(item.node.path);
                    }
                  }}
                  type="button"
                  role="treeitem"
                  aria-expanded={isDir ? item.isExpanded : undefined}
                  aria-selected={isSelected}
                  tabIndex={tabIndex}
                  onKeyDown={(event) => handleRowKeyDown(event, item, index)}
                  onClick={() => {
                    setFocusedPath(item.node.path);
                    if (isDir) {
                      if (!hasFilters) {
                        toggleDirectory(item.node.path);
                      }
                    } else {
                      onSelectFile(item.node.path);
                    }
                  }}
                  style={{ paddingLeft: `${item.depth * 14 + 8}px` }}
                  className={`flex w-full items-center gap-1.5 rounded-md py-1.5 pr-2 text-left text-xs transition-colors ${
                    isSelected
                      ? 'bg-violet-500/20 text-violet-100 ring-1 ring-violet-500/40'
                      : 'text-ink-muted hover:bg-elevated hover:text-ink'
                  }`.trim()}
                >
                  {isDir ? (
                    <>
                      {item.isExpanded ? (
                        <ChevronDown
                          className="h-3.5 w-3.5 shrink-0 text-ink-subtle"
                          aria-hidden="true"
                        />
                      ) : (
                        <ChevronRight
                          className="h-3.5 w-3.5 shrink-0 text-ink-subtle"
                          aria-hidden="true"
                        />
                      )}
                      {item.isExpanded ? (
                        <FolderOpen
                          className="h-3.5 w-3.5 shrink-0 text-violet-300"
                          aria-hidden="true"
                        />
                      ) : (
                        <Folder
                          className="h-3.5 w-3.5 shrink-0 text-violet-300"
                          aria-hidden="true"
                        />
                      )}
                    </>
                  ) : (
                    <>
                      <span className="w-3.5 shrink-0" aria-hidden="true" />
                      <FileIcon
                        className={`h-3.5 w-3.5 shrink-0 ${
                          isSelected ? 'text-cyan-300' : 'text-cyan-400/80'
                        }`}
                        aria-hidden="true"
                      />
                    </>
                  )}

                  <span className="min-w-0 flex-1 truncate font-mono">
                    {item.node.name}
                  </span>

                  {!isDir && item.node.isImportant ? (
                    <span title="Important file" className="shrink-0">
                      <Star
                        className="h-3 w-3 text-amber-300"
                        aria-hidden="true"
                      />
                    </span>
                  ) : null}
                </button>
              );
            })}

            {allVisibleRows.length > visibleRows.length ? (
              <div className="pt-2">
                <Button
                  variant="secondary"
                  size="sm"
                  onClick={() =>
                    setRenderLimit((prev) => prev + MAX_RENDERED_TREE_ROWS)
                  }
                  className="w-full"
                >
                  Show more entries ({allVisibleRows.length - visibleRows.length} remaining)
                </Button>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </div>
  );
}
