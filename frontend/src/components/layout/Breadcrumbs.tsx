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
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex flex-wrap items-center gap-1.5 text-xs text-ink-muted">
        {segments.map((segment, index) => {
          const isLast = index === segments.length - 1;
          return (
            <Fragment key={`${segment.label}-${index}`}>
              {index > 0 ? (
                <li aria-hidden="true" className="text-ink-subtle">
                  <ChevronRight className="h-3.5 w-3.5" />
                </li>
              ) : null}
              <li className="min-w-0 max-w-[200px] sm:max-w-[280px]">
                {segment.to && !isLast ? (
                  <Link
                    to={segment.to}
                    className="block truncate rounded px-1 py-0.5 transition-colors hover:text-ink"
                  >
                    {segment.label}
                  </Link>
                ) : (
                  <span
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
