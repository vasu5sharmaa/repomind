import { Loader2 } from 'lucide-react';
import { useLocation } from 'react-router-dom';
import { Skeleton } from '../ui/Skeleton';

function getRouteSectionTitle(pathname: string): string {
  if (pathname.endsWith('/architecture') || pathname === '/architecture') {
    return 'Architecture Graph';
  }
  if (pathname.endsWith('/security') || pathname === '/security') {
    return 'Security & Health';
  }
  if (pathname.endsWith('/explorer') || pathname === '/explorer') {
    return 'Source Explorer';
  }
  if (pathname.endsWith('/search') || pathname === '/search') {
    return 'Semantic Code Search';
  }
  if (pathname.endsWith('/qa') || pathname === '/qa') {
    return 'Repository AI Assistant';
  }
  return 'Workspace View';
}

/**
 * Shared accessible fallback displayed while a lazy-loaded route chunk resolves.
 * Avoids reading or flashing unrelated repository state across transitions.
 */
export function RouteLoadingFallback() {
  const location = useLocation();
  const sectionTitle = getRouteSectionTitle(location.pathname);

  return (
    <div
      className="flex min-h-screen bg-canvas text-ink"
      role="status"
      aria-live="polite"
      aria-busy="true"
      aria-label={`Loading ${sectionTitle}`}
    >
      <aside
        aria-hidden="true"
        className="hidden w-64 shrink-0 border-r border-border-subtle bg-surface md:flex md:flex-col"
      >
        <div className="flex h-16 items-center gap-2.5 border-b border-border-subtle px-5">
          <Skeleton className="h-8 w-8 rounded-lg" />
          <div className="space-y-1.5">
            <Skeleton className="h-3.5 w-20" />
            <Skeleton className="h-2.5 w-24" />
          </div>
        </div>
        <div className="border-b border-border-subtle px-4 py-4">
          <Skeleton className="h-2.5 w-24" />
          <Skeleton className="mt-2 h-3.5 w-36" />
        </div>
        <div className="space-y-2 px-3 py-4">
          {Array.from({ length: 6 }).map((_, index) => (
            <Skeleton key={index} className="h-9 w-full rounded-lg" />
          ))}
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-16 items-center justify-between gap-3 border-b border-border-subtle bg-canvas/90 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-2.5">
            <Skeleton className="h-9 w-9 rounded-lg md:hidden" />
            <span className="truncate text-sm font-medium text-ink-muted">
              Loading {sectionTitle}…
            </span>
          </div>
          <Loader2
            className="h-4 w-4 shrink-0 animate-spin motion-reduce:animate-none text-cyan-300"
            aria-hidden="true"
          />
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 space-y-6 px-4 py-6 sm:px-6 lg:px-8">
          <div className="rounded-xl border border-border-subtle bg-surface/90 p-5 sm:p-6">
            <div className="flex items-center gap-3">
              <Loader2
                className="h-5 w-5 shrink-0 animate-spin motion-reduce:animate-none text-violet-300"
                aria-hidden="true"
              />
              <div className="min-w-0 flex-1">
                <p className="text-sm font-semibold text-ink">
                  Loading {sectionTitle}
                </p>
                <p className="mt-0.5 text-xs text-ink-muted">
                  Preparing route module and workspace interface…
                </p>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {Array.from({ length: 3 }).map((_, index) => (
              <div
                key={index}
                className="rounded-xl border border-border-subtle bg-surface/90 p-5"
              >
                <Skeleton className="h-3 w-24" />
                <Skeleton className="mt-3 h-7 w-28" />
                <Skeleton className="mt-2 h-3 w-40" />
              </div>
            ))}
          </div>

          <div className="rounded-xl border border-border-subtle bg-surface/90 p-5">
            <Skeleton className="h-4 w-44" />
            <div className="mt-4 space-y-3">
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-10 w-full" />
              <Skeleton className="h-24 w-full" />
            </div>
          </div>
        </main>
      </div>
    </div>
  );
}
