import { AlertTriangle, RefreshCw } from 'lucide-react';
import { ApiClientError } from '../../api/client';
import { Badge } from './Badge';
import { Button } from './Button';

export interface ErrorPanelProps {
  title?: string;
  error: unknown;
  onRetry?: () => void;
  className?: string;
}

export function ErrorPanel({
  title = 'Unable to load workspace data',
  error,
  onRetry,
  className = '',
}: ErrorPanelProps) {
  let detail = 'An unexpected error occurred while communicating with the backend.';
  let statusBadge: string | null = null;
  let codeBadge: string | null = null;

  if (error instanceof ApiClientError) {
    detail = error.detail;
    if (error.status > 0) {
      statusBadge = `HTTP ${error.status}`;
    }
    if (error.errorCode) {
      codeBadge = error.errorCode;
    }
  } else if (error instanceof Error && error.message) {
    detail = error.message;
  }

  return (
    <div
      role="alert"
      className={`rounded-xl border border-rose-500/35 bg-rose-950/20 p-4 text-sm ${className}`.trim()}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="flex items-start gap-3">
          <div className="mt-0.5 rounded-lg bg-rose-500/15 p-2 text-rose-300">
            <AlertTriangle className="h-4 w-4" aria-hidden="true" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-semibold text-rose-100">{title}</h3>
              {statusBadge ? <Badge variant="danger">{statusBadge}</Badge> : null}
              {codeBadge ? <Badge variant="neutral">{codeBadge}</Badge> : null}
            </div>
            <p className="mt-1 break-words text-xs leading-relaxed text-rose-200/90">
              {detail}
            </p>
          </div>
        </div>
        {onRetry ? (
          <Button
            variant="secondary"
            size="sm"
            onClick={onRetry}
            className="shrink-0"
          >
            <RefreshCw className="mr-1.5 h-3.5 w-3.5 inline" aria-hidden="true" />
            Retry
          </Button>
        ) : null}
      </div>
    </div>
  );
}
