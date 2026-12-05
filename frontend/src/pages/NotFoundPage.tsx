import { ArrowLeft, Compass } from 'lucide-react';
import { Link } from 'react-router-dom';
import { AppShell } from '../components/layout/AppShell';
import { Badge } from '../components/ui/Badge';
import { Card } from '../components/ui/Card';

export function NotFoundPage() {
  return (
    <AppShell section="overview">
      <Card padding="lg" className="mx-auto max-w-xl">
        <div className="flex flex-col items-start gap-4">
          <div className="flex items-center gap-3">
            <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-rose-500/35 bg-rose-500/15 text-rose-300">
              <Compass className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <div className="flex items-center gap-2">
                <h1 className="text-xl font-semibold tracking-tight text-ink">
                  Page not found
                </h1>
                <Badge variant="danger">404</Badge>
              </div>
              <p className="mt-1 text-sm text-ink-muted">
                The requested RepoMind route does not exist.
              </p>
            </div>
          </div>

          <Link
            to="/"
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-violet-500/60 bg-violet-600 px-3.5 text-xs font-medium text-white transition-colors hover:bg-violet-500"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Return to Workspace Overview</span>
          </Link>
        </div>
      </Card>
    </AppShell>
  );
}
