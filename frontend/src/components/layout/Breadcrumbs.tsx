import { ChevronRight } from 'lucide-react';
import { Fragment } from 'react';
import { Link } from 'react-router-dom';

export interface BreadcrumbSegment {
  label: string;
  to?: string;
}

export interface BreadcrumbsProps {
  segments: BreadcrumbSegment[];
}

export function Breadcrumbs({ segments }: BreadcrumbsProps) {
  const collapseRootOnMobile = segments.length > 1;

  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex flex-nowrap items-center gap-1 overflow-hidden text-xs text-ink-muted sm:gap-1.5">
        {segments.map((segment, index) => {
          const isLast = index === segments.length - 1;
          const isHiddenRootOnMobile = collapseRootOnMobile && index === 0;

          return (
            <Fragment key={`${segment.label}-${index}`}>
              {index > 0 ? (
                <li
                  aria-hidden="true"
                  className={`shrink-0 text-ink-subtle ${
                    collapseRootOnMobile && index === 1 ? 'hidden sm:block' : ''
                  }`.trim()}
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </li>
              ) : null}
              <li
                className={`min-w-0 max-w-[135px] sm:max-w-[220px] md:max-w-[280px] ${
                  isHiddenRootOnMobile ? 'hidden sm:block' : ''
                }`.trim()}
              >
                {segment.to && !isLast ? (
                  <Link
                    to={segment.to}
                    title={segment.label}
                    className="block truncate rounded px-1 py-0.5 transition-colors hover:text-ink"
                  >
                    {segment.label}
                  </Link>
                ) : (
                  <span
                    title={segment.label}
                    className={`block truncate px-1 py-0.5 ${
                      isLast ? 'font-medium text-ink' : ''
                    }`.trim()}
                    aria-current={isLast ? 'page' : undefined}
                  >
                    {segment.label}
                  </span>
                )}
              </li>
            </Fragment>
          );
        })}
      </ol>
    </nav>
  );
}
