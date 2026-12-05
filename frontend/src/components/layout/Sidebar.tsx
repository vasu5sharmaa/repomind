import { Cpu, GitBranch } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { WORKSPACE_NAV_ITEMS } from '../../lib/navigation';
import type { HealthResponse, RepositoryDetailResponse } from '../../types/api';
import { Badge } from '../ui/Badge';

export interface SidebarContentProps {
  repositoryId?: string;
  repository?: RepositoryDetailResponse;
  health?: HealthResponse;
  healthError?: boolean;
  onNavigate?: () => void;
}

export function SidebarContent({
  repositoryId,
  repository,
  health,
  healthError = false,
  onNavigate,
}: SidebarContentProps) {
  const location = useLocation();

  return (
    <div className="flex h-full flex-col bg-surface">
      <div className="flex h-16 shrink-0 items-center gap-2.5 border-b border-border-subtle px-5">
        <Link
          to="/"
          onClick={onNavigate}
          className="flex items-center gap-2.5 rounded-lg text-ink transition-opacity hover:opacity-90"
        >
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-gradient-to-br from-violet-600 to-cyan-500 text-white shadow-sm">
            <Cpu className="h-4 w-4" aria-hidden="true" />
          </span>
          <div>
            <span className="block text-sm font-semibold tracking-tight text-ink">
              RepoMind
            </span>
            <span className="block text-[11px] text-ink-subtle">
              Intelligence UI
            </span>
          </div>
        </Link>
      </div>

      <div className="border-b border-border-subtle px-4 py-3.5">
        <p className="text-[11px] font-medium uppercase tracking-wider text-ink-subtle">
          Active Repository
        </p>
        {repository ? (
          <div className="mt-1.5 min-w-0">
            <p className="truncate font-mono text-xs font-semibold text-ink">
              {repository.owner}/{repository.name}
            </p>
            <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
              <Badge variant={repository.status === 'ready' || repository.status === 'parsed' ? 'success' : 'cyan'}>
                {repository.status}
              </Badge>
              {repository.default_branch ? (
                <span className="inline-flex items-center gap-1 text-[11px] text-ink-muted">
                  <GitBranch className="h-3 w-3" aria-hidden="true" />
                  <span className="max-w-[110px] truncate">{repository.default_branch}</span>
                </span>
              ) : null}
            </div>
          </div>
        ) : repositoryId ? (
          <p className="mt-1.5 truncate font-mono text-xs text-ink-muted">
            {repositoryId}
          </p>
        ) : (
          <p className="mt-1.5 text-xs text-ink-muted">
            No repository loaded yet
          </p>
        )}
      </div>

      <nav aria-label="Workspace Navigation" className="flex-1 overflow-y-auto px-3 py-4">
        <ul className="space-y-1">
          {WORKSPACE_NAV_ITEMS.map((item) => {
            const target = item.buildPath(repositoryId);
            const isActive =
              location.pathname === target ||
              (item.id === 'overview' &&
                Boolean(repositoryId) &&
                location.pathname === `/repos/${encodeURIComponent(repositoryId ?? '')}`);
            const Icon = item.icon;

            return (
              <li key={item.id}>
                <Link
                  to={target}
                  onClick={onNavigate}
                  aria-current={isActive ? 'page' : undefined}
                  className={`group flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                    isActive
                      ? 'bg-violet-500/15 text-violet-100 ring-1 ring-violet-500/35'
                      : 'text-ink-muted hover:bg-elevated hover:text-ink'
                  }`.trim()}
                >
                  <span className="flex min-w-0 items-center gap-2.5">
                    <Icon
                      className={`h-4 w-4 shrink-0 ${
                        isActive ? 'text-violet-300' : 'text-ink-subtle group-hover:text-ink-muted'
                      }`}
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.label}</span>
                  </span>
                  {item.milestone ? (
                    <span className="shrink-0 rounded border border-border-subtle bg-canvas px-1.5 py-0.5 text-[10px] font-medium text-ink-subtle">
                      {item.milestone}
                    </span>
                  ) : null}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="border-t border-border-subtle px-4 py-3 text-xs text-ink-subtle">
        <div className="flex items-center justify-between gap-2">
          <span>Backend API</span>
          {healthError ? (
            <Badge variant="danger">Offline</Badge>
          ) : health ? (
            <Badge variant="success">v{health.version}</Badge>
          ) : (
            <Badge variant="warning">Checking</Badge>
          )}
        </div>
      </div>
    </div>
  );
}

export function Sidebar(props: SidebarContentProps) {
  return (
    <aside className="hidden w-64 shrink-0 border-r border-border-subtle md:block">
      <div className="sticky top-0 h-screen">
        <SidebarContent {...props} />
      </div>
    </aside>
  );
}
