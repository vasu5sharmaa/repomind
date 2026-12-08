import { buildExplorerTarget } from './searchUtils';
import type {
  ArchitectureGraphEdge,
  ArchitectureGraphEdgeType,
  ArchitectureGraphNode,
  ArchitectureGraphNodeType,
  ArchitectureGraphRelationshipKind,
  ArchitectureGraphView,
  RepositoryFileItem,
} from '../types/api';

export const DEFAULT_GRAPH_MAX_NODES = 120;
export const DEFAULT_GRAPH_MAX_EDGES = 350;
export const MIN_GRAPH_LIMIT = 1;
export const MAX_GRAPH_NODES = 1000;
export const MAX_GRAPH_EDGES = 3000;

export interface ArchitectureControlsDraft {
  view: ArchitectureGraphView;
  focusPath: string;
  includeExternal: boolean;
  includeCyclesOnly: boolean;
  maxNodesInput: string;
  maxEdgesInput: string;
}

export function isValidRepoRelativeFocusPath(rawPath: string): boolean {
  const trimmed = rawPath.trim();
  if (!trimmed) {
    return true;
  }
  if (trimmed.includes('..') || trimmed.includes('\\') || trimmed.startsWith('/')) {
    return false;
  }
  if (/^[A-Za-z]:/.test(trimmed)) {
    return false;
  }
  return true;
}

export function validateArchitectureControls(
  draft: ArchitectureControlsDraft,
):
  | {
      valid: true;
      params: {
        view: ArchitectureGraphView;
        focus_path: string | null;
        include_external: boolean;
        include_cycles_only: boolean;
        max_nodes: number;
        max_edges: number;
      };
    }
  | { valid: false; error: string } {
  const trimmedFocus = draft.focusPath.trim();
  if (trimmedFocus.length > 1024) {
    return { valid: false, error: 'Focus path must not exceed 1024 characters.' };
  }
  if (!isValidRepoRelativeFocusPath(trimmedFocus)) {
    return {
      valid: false,
      error: 'Focus path must be a clean repository-relative path without leading /, \\, drive prefixes, or .. segments.',
    };
  }
  if (draft.view === 'symbol' && !trimmedFocus) {
    return {
      valid: false,
      error: 'Symbol view requires selecting a repository file path before requesting the graph.',
    };
  }

  const trimmedMaxNodes = draft.maxNodesInput.trim();
  if (!/^\d+$/.test(trimmedMaxNodes)) {
    return {
      valid: false,
      error: `Node limit must be a whole number between ${MIN_GRAPH_LIMIT} and ${MAX_GRAPH_NODES}.`,
    };
  }
  const maxNodes = Number.parseInt(trimmedMaxNodes, 10);
  if (!Number.isSafeInteger(maxNodes) || maxNodes < MIN_GRAPH_LIMIT || maxNodes > MAX_GRAPH_NODES) {
    return {
      valid: false,
      error: `Node limit must be between ${MIN_GRAPH_LIMIT} and ${MAX_GRAPH_NODES}.`,
    };
  }

  const trimmedMaxEdges = draft.maxEdgesInput.trim();
  if (!/^\d+$/.test(trimmedMaxEdges)) {
    return {
      valid: false,
      error: `Edge limit must be a whole number between ${MIN_GRAPH_LIMIT} and ${MAX_GRAPH_EDGES}.`,
    };
  }
  const maxEdges = Number.parseInt(trimmedMaxEdges, 10);
  if (!Number.isSafeInteger(maxEdges) || maxEdges < MIN_GRAPH_LIMIT || maxEdges > MAX_GRAPH_EDGES) {
    return {
      valid: false,
      error: `Edge limit must be between ${MIN_GRAPH_LIMIT} and ${MAX_GRAPH_EDGES}.`,
    };
  }

  return {
    valid: true,
    params: {
      view: draft.view,
      focus_path: trimmedFocus ? trimmedFocus : null,
      include_external: draft.includeExternal,
      include_cycles_only: draft.includeCyclesOnly,
      max_nodes: maxNodes,
      max_edges: maxEdges,
    },
  };
}

/**
 * Only file and symbol nodes map to actual source files readable in Explorer.
 * Package nodes store directory names in `data.file_path`, and external_package nodes live outside the repo.
 */
export function buildGraphNodeExplorerTarget(
  repositoryId: string,
  node: ArchitectureGraphNode,
): string | null {
  if (node.type !== 'file' && node.type !== 'symbol') {
    return null;
  }
  const rawPath = node.data.file_path?.trim();
  if (!rawPath || !isValidRepoRelativeFocusPath(rawPath)) {
    return null;
  }
  if (
    typeof node.data.line_start === 'number' &&
    Number.isFinite(node.data.line_start) &&
    node.data.line_start >= 1
  ) {
    return buildExplorerTarget(repositoryId, rawPath, node.data.line_start);
  }
  const params = new URLSearchParams({ file: rawPath });
  return `/repos/${encodeURIComponent(repositoryId)}/explorer?${params.toString()}`;
}

export function filterArchitectureNodes(
  nodes: ReadonlyArray<ArchitectureGraphNode>,
  searchText: string,
): ArchitectureGraphNode[] {
  const needle = searchText.trim().toLowerCase();
  if (!needle) {
    return [...nodes];
  }
  return nodes.filter((node) => {
    const label = node.label.toLowerCase();
    const filePath = node.data.file_path?.toLowerCase() ?? '';
    const pkgName = node.data.package_name?.toLowerCase() ?? '';
    return label.includes(needle) || filePath.includes(needle) || pkgName.includes(needle);
  });
}

export function getNodeTypeDisplayLabel(nodeType: ArchitectureGraphNodeType): string {
  switch (nodeType) {
    case 'package':
      return 'Package / Directory';
    case 'file':
      return 'Source File';
    case 'symbol':
      return 'Parsed Symbol';
    case 'external_package':
      return 'External Dependency';
  }
}

export function getRelationshipDisplayLabel(
  kind: ArchitectureGraphRelationshipKind,
  edgeType: ArchitectureGraphEdgeType,
): string {
  if (kind === 'containment') {
    return edgeType === 'contains_symbol' ? 'Containment (file → symbol)' : 'Containment';
  }
  if (kind === 'aggregation') {
    return 'Aggregation (package dependency)';
  }
  if (edgeType === 'external_import') {
    return 'Dependency (external import)';
  }
  return 'Dependency (internal import)';
}

export function sortFocusFileCandidates(files: ReadonlyArray<RepositoryFileItem>): RepositoryFileItem[] {
  return [...files].sort((a, b) => {
    const aPy = a.language?.toLowerCase() === 'python' || a.path.endsWith('.py') ? 0 : 1;
    const bPy = b.language?.toLowerCase() === 'python' || b.path.endsWith('.py') ? 0 : 1;
    if (aPy !== bPy) {
      return aPy - bPy;
    }
    return a.path.localeCompare(b.path);
  });
}

export function hasEdgeEndpointFilter(
  edge: ArchitectureGraphEdge,
  visibleNodeIds: ReadonlySet<string>,
): boolean {
  return visibleNodeIds.has(edge.source) && visibleNodeIds.has(edge.target);
}
