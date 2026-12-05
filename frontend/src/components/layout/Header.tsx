import { Activity, Menu, PlusCircle } from 'lucide-react';
import { Link } from 'react-router-dom';
import type { HealthResponse } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Breadcrumbs } from './Breadcrumbs';
import type { BreadcrumbSegment } from './Breadcrumbs';

export interface HeaderProps {
  breadcrumbs: BreadcrumbSegment[];
  health?: HealthResponse;
  healthLoading?: boolean;
  healthError?: boolean;
  hasRepository?: boolean;
  onOpenMobileMenu: () => void;
}

export function Header({
  breadcrumbs,
  health,
  healthLoading = false,
  healthError = false,
  hasRepository = false,
  onOpenMobileMenu,
}: HeaderProps) {
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-3 border-b border-border-subtle bg-canvas/90 px-4 backdrop-blur-md sm:px-6">
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
          className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-border-subtle bg-surface text-ink-muted hover:text-ink md:hidden"
        >
          <Menu className="h-4 w-4" aria-hidden="true" />
        </button>
        <Breadcrumbs segments={breadcrumbs} />
      </div>

      <div className="flex shrink-0 items-center gap-2.5">
        <div className="hidden sm:flex items-center gap-1.5" title="FastAPI Backend Status">
          <Activity className="h-3.5 w-3.5 text-ink-subtle" aria-hidden="true" />
          {healthError ? (
            <Badge variant="danger">API Offline</Badge>
          ) : healthLoading && !health ? (
            <Badge variant="warning">Connecting</Badge>
          ) : health ? (
            <Badge variant="success">API {health.status}</Badge>
          ) : (
            <Badge variant="neutral">API</Badge>
          )}
        </div>

        {hasRepository ? (
          <Link
            to="/"
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
          >
            <PlusCircle className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
            <span>New Analysis</span>
          </Link>
        ) : null}
      </div>
    </header>
  );
}
