import {
  FolderTree,
  LayoutDashboard,
  MessageSquareCode,
  Network,
  Search,
  ShieldAlert,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';

export type WorkspaceSectionId =
  | 'overview'
  | 'explorer'
  | 'search'
  | 'qa'
  | 'architecture'
  | 'security';

export interface WorkspaceNavItem {
  id: WorkspaceSectionId;
  label: string;
  description: string;
  icon: LucideIcon;
  milestone?: 'M7.2' | 'M7.3' | 'M7.4';
  buildPath: (repositoryId?: string) => string;
}

export const WORKSPACE_NAV_ITEMS: ReadonlyArray<WorkspaceNavItem> = [
  {
    id: 'overview',
    label: 'Overview',
    description: 'Repository metadata, language breakdown, and ingestion summary',
    icon: LayoutDashboard,
    buildPath: (repositoryId) =>
      repositoryId ? `/repos/${encodeURIComponent(repositoryId)}` : '/',
  },
  {
    id: 'explorer',
    label: 'Explorer',
    description: 'Interactive directory tree, file filter, and syntax-highlighted viewer',
    icon: FolderTree,
    milestone: 'M7.2',
    buildPath: (repositoryId) =>
      repositoryId
        ? `/repos/${encodeURIComponent(repositoryId)}/explorer`
        : '/explorer',
  },
  {
    id: 'search',
    label: 'Search',
    description: 'Semantic code search backed by FAISS and symbol metadata',
    icon: Search,
    milestone: 'M7.2',
    buildPath: (repositoryId) =>
      repositoryId
        ? `/repos/${encodeURIComponent(repositoryId)}/search`
        : '/search',
  },
  {
    id: 'qa',
    label: 'AI Assistant',
    description: 'Grounded repository Q&A with exact file and line citations',
    icon: MessageSquareCode,
    milestone: 'M7.3',
    buildPath: (repositoryId) =>
      repositoryId ? `/repos/${encodeURIComponent(repositoryId)}/qa` : '/qa',
  },
  {
    id: 'architecture',
    label: 'Architecture',
    description: 'Interactive dependency graph, hubs, cycles, and architectural layers',
    icon: Network,
    milestone: 'M7.4',
    buildPath: (repositoryId) =>
      repositoryId
        ? `/repos/${encodeURIComponent(repositoryId)}/architecture`
        : '/architecture',
  },
  {
    id: 'security',
    label: 'Security',
    description: 'Static quality & security findings, health score, and triage',
    icon: ShieldAlert,
    milestone: 'M7.4',
    buildPath: (repositoryId) =>
      repositoryId
        ? `/repos/${encodeURIComponent(repositoryId)}/security`
        : '/security',
  },
];

export function getNavItemById(id: WorkspaceSectionId): WorkspaceNavItem {
  const found = WORKSPACE_NAV_ITEMS.find((item) => item.id === id);
  return found ?? WORKSPACE_NAV_ITEMS[0];
}
