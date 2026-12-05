import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useParams } from 'react-router-dom';
import { useHealthQuery, useRepositoryQuery } from '../../hooks/useRepositoryQueries';
import { getNavItemById } from '../../lib/navigation';
import type { WorkspaceSectionId } from '../../lib/navigation';
import type { BreadcrumbSegment } from './Breadcrumbs';
import { Header } from './Header';
import { MobileNav } from './MobileNav';
import { Sidebar } from './Sidebar';

export interface AppShellProps {
  section: WorkspaceSectionId;
  children: ReactNode;
}

export function AppShell({ section, children }: AppShellProps) {
  const { repositoryId } = useParams<{ repositoryId?: string }>();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const healthQuery = useHealthQuery();
  const repositoryQuery = useRepositoryQuery(repositoryId);

  const breadcrumbs = useMemo<BreadcrumbSegment[]>(() => {
    const navItem = getNavItemById(section);
    const segments: BreadcrumbSegment[] = [
      { label: 'RepoMind', to: '/' },
    ];

    if (repositoryId) {
      const repoLabel = repositoryQuery.data
        ? `${repositoryQuery.data.owner}/${repositoryQuery.data.name}`
        : repositoryId;
      segments.push({
        label: repoLabel,
        to: `/repos/${encodeURIComponent(repositoryId)}`,
      });
    }

    if (section !== 'overview' || !repositoryId) {
      segments.push({ label: navItem.label });
    }

    return segments;
  }, [repositoryId, repositoryQuery.data, section]);

  return (
    <div className="flex min-h-screen bg-canvas text-ink">
      <Sidebar
        repositoryId={repositoryId}
        repository={repositoryQuery.data}
        health={healthQuery.data}
        healthError={healthQuery.isError}
      />
      <MobileNav
        isOpen={mobileMenuOpen}
        onClose={() => setMobileMenuOpen(false)}
        repositoryId={repositoryId}
        repository={repositoryQuery.data}
        health={healthQuery.data}
        healthError={healthQuery.isError}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <Header
          breadcrumbs={breadcrumbs}
          health={healthQuery.data}
          healthLoading={healthQuery.isLoading}
          healthError={healthQuery.isError}
          hasRepository={Boolean(repositoryId)}
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
        />
        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 lg:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}
