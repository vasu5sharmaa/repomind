import { ArrowLeft, Clock } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import { AppShell } from '../components/layout/AppShell';
import { Badge } from '../components/ui/Badge';
import { Card } from '../components/ui/Card';
import { getNavItemById } from '../lib/navigation';
import type { WorkspaceSectionId } from '../lib/navigation';

export interface PlaceholderFeaturePageProps {
  section: Exclude<WorkspaceSectionId, 'overview'>;
}

export function PlaceholderFeaturePage({ section }: PlaceholderFeaturePageProps) {
  const { repositoryId } = useParams<{ repositoryId?: string }>();
  const navItem = getNavItemById(section);
  const Icon = navItem.icon;

  const overviewPath = repositoryId
    ? `/repos/${encodeURIComponent(repositoryId)}`
    : '/';

  return (
    <AppShell section={section}>
      <Card padding="lg" className="mx-auto max-w-2xl">
        <div className="flex flex-col items-start gap-4">
          <div className="flex items-center gap-3">
            <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-violet-500/35 bg-violet-500/15 text-violet-300">
              <Icon className="h-5 w-5" aria-hidden="true" />
            </span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-xl font-semibold tracking-tight text-ink">
                  {navItem.label}
                </h1>
                <Badge variant="violet">
                  <Clock className="mr-1 h-3 w-3" aria-hidden="true" />
                  Coming in {navItem.milestone}
                </Badge>
              </div>
              <p className="mt-1 text-sm text-ink-muted">{navItem.description}</p>
            </div>
          </div>

          <div className="w-full rounded-lg border border-border-subtle bg-canvas/60 p-4 text-xs leading-relaxed text-ink-muted">
            {repositoryId ? (
              <p>
                Repository <span className="font-mono text-ink">{repositoryId}</span> is
                active in this workspace. Interactive {navItem.label.toLowerCase()} views are
                scheduled for milestone <span className="font-semibold text-ink">{navItem.milestone}</span>{' '}
                so no synthetic metrics, code excerpts, graphs, or AI answers are displayed
                here yet.
              </p>
            ) : (
              <p>
                Interactive {navItem.label.toLowerCase()} views are scheduled for milestone{' '}
                <span className="font-semibold text-ink">{navItem.milestone}</span>. Return to
                Overview to ingest or inspect a repository first.
              </p>
            )}
          </div>

          <Link
            to={overviewPath}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3.5 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
            <span>Back to Overview</span>
          </Link>
        </div>
      </Card>
    </AppShell>
  );
}
