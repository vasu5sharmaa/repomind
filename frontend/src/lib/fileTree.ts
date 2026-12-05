import type { DirectoryNode, RepositoryFileItem } from '../types/api';

export interface ExplorerTreeNode {
  name: string;
  path: string;
  type: 'directory' | 'file';
  language: string | null;
  sizeBytes: number;
  lineCount: number;
  isImportant: boolean;
  children: ExplorerTreeNode[];
}

export interface FlattenedTreeItem {
  node: ExplorerTreeNode;
  depth: number;
  hasChildren: boolean;
  isExpanded: boolean;
}

export interface FilteredTreeResult {
  nodes: ExplorerTreeNode[];
  autoExpandedPaths: Set<string>;
  matchCount: number;
}

function isDirectoryNodeLike(value: unknown): value is DirectoryNode {
  return (
    typeof value === 'object' &&
    value !== null &&
    'name' in value &&
    'path' in value &&
    'type' in value
  );
}

function sortTreeNodes(nodes: ExplorerTreeNode[]): ExplorerTreeNode[] {
  return nodes
    .map((node) =>
      node.type === 'directory'
        ? { ...node, children: sortTreeNodes(node.children) }
        : node,
    )
    .sort((a, b) => {
      if (a.type !== b.type) {
        return a.type === 'directory' ? -1 : 1;
      }
      return a.name.localeCompare(b.name);
    });
}

function buildTreeFromFlatFiles(files: RepositoryFileItem[]): ExplorerTreeNode[] {
  interface MutableDir {
    name: string;
    path: string;
    dirs: Map<string, MutableDir>;
    files: ExplorerTreeNode[];
  }

  const rootDir: MutableDir = { name: '', path: '', dirs: new Map(), files: [] };

  for (const file of files) {
    const parts = file.path.split('/').filter(Boolean);
    if (parts.length === 0) {
      continue;
    }
    let cursor = rootDir;
    for (let i = 0; i < parts.length - 1; i += 1) {
      const part = parts[i];
      const nextPath = cursor.path ? `${cursor.path}/${part}` : part;
      let nextDir = cursor.dirs.get(part);
      if (!nextDir) {
        nextDir = { name: part, path: nextPath, dirs: new Map(), files: [] };
        cursor.dirs.set(part, nextDir);
      }
      cursor = nextDir;
    }
    cursor.files.push({
      name: parts[parts.length - 1],
      path: file.path,
      type: 'file',
      language: file.language,
      sizeBytes: file.size_bytes,
      lineCount: file.line_count,
      isImportant: file.is_important,
      children: [],
    });
  }

  function finalize(dir: MutableDir): ExplorerTreeNode[] {
    const dirNodes: ExplorerTreeNode[] = Array.from(dir.dirs.values()).map((sub) => ({
      name: sub.name,
      path: sub.path,
      type: 'directory',
      language: null,
      sizeBytes: 0,
      lineCount: 0,
      isImportant: false,
      children: finalize(sub),
    }));
    return sortTreeNodes([...dirNodes, ...dir.files]);
  }

  return finalize(rootDir);
}

export function buildExplorerTree(
  structure: DirectoryNode | Record<string, unknown> | undefined,
  files: RepositoryFileItem[],
): ExplorerTreeNode[] {
  const filesByPath = new Map<string, RepositoryFileItem>();
  for (const item of files) {
    filesByPath.set(item.path, item);
  }

  if (
    !isDirectoryNodeLike(structure) ||
    !Array.isArray(structure.children) ||
    structure.children.length === 0
  ) {
    return buildTreeFromFlatFiles(files);
  }

  const seenNodePaths = new Set<string>();
  const includedFilePaths = new Set<string>();

  function convertNodes(rawNodes: DirectoryNode[]): ExplorerTreeNode[] {
    const converted: ExplorerTreeNode[] = [];

    for (const raw of rawNodes) {
      if (!isDirectoryNodeLike(raw) || typeof raw.path !== 'string' || !raw.path) {
        continue;
      }
      if (seenNodePaths.has(raw.path)) {
        continue;
      }
      seenNodePaths.add(raw.path);

      if (raw.type === 'directory') {
        const rawChildren = Array.isArray(raw.children) ? raw.children : [];
        const children = convertNodes(rawChildren);
        if (children.length === 0) {
          continue;
        }
        converted.push({
          name: raw.name || raw.path.split('/').pop() || raw.path,
          path: raw.path,
          type: 'directory',
          language: null,
          sizeBytes: 0,
          lineCount: 0,
          isImportant: false,
          children,
        });
      } else if (raw.type === 'file') {
        // Strictly allow files verified in scanned RepositoryFile metadata when available
        const scanned = filesByPath.get(raw.path);
        if (filesByPath.size > 0 && !scanned) {
          continue;
        }
        includedFilePaths.add(raw.path);
        converted.push({
          name: scanned?.name ?? raw.name,
          path: raw.path,
          type: 'file',
          language: scanned?.language ?? raw.language ?? null,
          sizeBytes: scanned?.size_bytes ?? raw.size_bytes ?? 0,
          lineCount: scanned?.line_count ?? raw.line_count ?? 0,
          isImportant: scanned?.is_important ?? Boolean(raw.is_important),
          children: [],
        });
      }
    }

    return converted;
  }

  const structuredTree = convertNodes(structure.children);

  // If pagination added extra scanned files missing from structure, fall back cleanly to flat tree builder
  if (filesByPath.size > includedFilePaths.size) {
    return buildTreeFromFlatFiles(files);
  }

  return sortTreeNodes(structuredTree);
}

export function filterExplorerTree(
  nodes: ExplorerTreeNode[],
  searchQuery: string,
  languageFilter: string,
): FilteredTreeResult {
  const normalizedQuery = searchQuery.trim().toLowerCase();
  const normalizedLang = languageFilter.trim().toLowerCase();
  const hasFilters = Boolean(normalizedQuery || normalizedLang);

  if (!hasFilters) {
    return {
      nodes,
      autoExpandedPaths: new Set<string>(),
      matchCount: countTreeFiles(nodes),
    };
  }

  const autoExpandedPaths = new Set<string>();
  let matchCount = 0;

  function visit(nodeList: ExplorerTreeNode[]): ExplorerTreeNode[] {
    const kept: ExplorerTreeNode[] = [];

    for (const node of nodeList) {
      if (node.type === 'file') {
        const matchesQuery =
          !normalizedQuery ||
          node.name.toLowerCase().includes(normalizedQuery) ||
          node.path.toLowerCase().includes(normalizedQuery);
        const matchesLanguage =
          !normalizedLang ||
          (node.language ?? '').toLowerCase() === normalizedLang;

        if (matchesQuery && matchesLanguage) {
          matchCount += 1;
          kept.push(node);
        }
      } else {
        const filteredChildren = visit(node.children);
        if (filteredChildren.length > 0) {
          autoExpandedPaths.add(node.path);
          kept.push({ ...node, children: filteredChildren });
        }
      }
    }

    return kept;
  }

  return {
    nodes: visit(nodes),
    autoExpandedPaths,
    matchCount,
  };
}

export function countTreeFiles(nodes: ExplorerTreeNode[]): number {
  let count = 0;
  for (const node of nodes) {
    if (node.type === 'file') {
      count += 1;
    } else {
      count += countTreeFiles(node.children);
    }
  }
  return count;
}

export function getAncestorDirectoryPaths(filePath: string): string[] {
  const parts = filePath.split('/').filter(Boolean);
  const ancestors: string[] = [];
  let current = '';
  for (let index = 0; index < parts.length - 1; index += 1) {
    current = current ? `${current}/${parts[index]}` : parts[index];
    ancestors.push(current);
  }
  return ancestors;
}

export function flattenVisibleTree(
  nodes: ExplorerTreeNode[],
  expandedPaths: Set<string>,
  depth = 0,
): FlattenedTreeItem[] {
  const flat: FlattenedTreeItem[] = [];

  for (const node of nodes) {
    const hasChildren = node.type === 'directory' && node.children.length > 0;
    const isExpanded = node.type === 'directory' && expandedPaths.has(node.path);
    flat.push({
      node,
      depth,
      hasChildren,
      isExpanded,
    });
    if (isExpanded && hasChildren) {
      flat.push(...flattenVisibleTree(node.children, expandedPaths, depth + 1));
    }
  }

  return flat;
}
