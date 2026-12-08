import { History, MessageSquare, Plus, RefreshCw } from 'lucide-react';
import { formatNumber, formatTimestamp } from '../../lib/format';
import type { QaSessionSummaryItem } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { ErrorPanel } from '../ui/ErrorPanel';
import { Skeleton } from '../ui/Skeleton';

export interface QaSessionHistoryPanelProps {
  sessions: ReadonlyArray<QaSessionSummaryItem>;
  totalSessions: number;
  activeSessionId: string | null;
  isLoading: boolean;
  isFetching: boolean;
  isFetchingNextPage: boolean;
  hasNextPage: boolean;
  error?: unknown;
  onRefresh: () => void;
  onLoadMore: () => void;
  onSelectSession: (sessionId: string) => void;
  onNewChat: () => void;
  className?: string;
}

export function QaSessionHistoryPanel({
  sessions,
  totalSessions,
  activeSessionId,
  isLoading,
  isFetching,
  isFetchingNextPage,
  hasNextPage,
  error,
  onRefresh,
  onLoadMore,
  onSelectSession,
  onNewChat,
  className = '',
}: QaSessionHistoryPanelProps) {
  return (
    <div
      className={`flex h-full flex-col rounded-xl border border-border-subtle bg-surface/90 ${className}`.trim()}
    >
      <div className="space-y-2.5 border-b border-border-subtle p-3">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <History className="h-3.5 w-3.5 text-violet-300" aria-hidden="true" />
            <h2 className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              Recent Conversations
            </h2>
          </div>
          <Badge variant="neutral">{formatNumber(totalSessions)}</Badge>
        </div>

        <div className="flex items-center gap-1.5">
          <Button
            variant="secondary"
            size="sm"
            onClick={onNewChat}
            className="flex-1"
          >
            <span className="inline-flex items-center gap-1.5">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>New Chat</span>
            </span>
          </Button>
          <Button
            variant="ghost"
            size="sm"
            onClick={onRefresh}
            isLoading={isFetching && !isFetchingNextPage}
            aria-label="Refresh conversation history"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
          </Button>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-2">
        {isLoading ? (
          <div className="space-y-2 p-1" role="status" aria-label="Loading conversation history">
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-full" />
            <Skeleton className="h-14 w-5/6" />
          </div>
        ) : error ? (
          <div className="p-1">
            <ErrorPanel
              title="Could not load conversations"
              error={error}
              onRetry={onRefresh}
            />
          </div>
        ) : sessions.length === 0 ? (
          <div className="rounded-lg border border-dashed border-border-subtle bg-canvas/50 p-4 text-center text-xs text-ink-muted">
            <MessageSquare className="mx-auto h-5 w-5 text-ink-subtle" aria-hidden="true" />
            <p className="mt-2 font-medium text-ink">No saved conversations yet</p>
            <p className="mt-1 text-[11px] text-ink-subtle">
              Ask a question to start a repository-scoped session.
            </p>
          </div>
        ) : (
          <ul aria-label="Saved conversation sessions" className="space-y-1.5">
            {sessions.map((session) => {
              const isSelected = session.session_id === activeSessionId;
              const titleText = session.title?.trim() || 'Untitled conversation';
              return (
                <li key={session.session_id}>
                  <button
                    type="button"
                    aria-current={isSelected ? 'true' : undefined}
                    onClick={() => onSelectSession(session.session_id)}
                    className={`w-full rounded-lg border px-2.5 py-2 text-left transition-colors ${
                      isSelected
                        ? 'border-violet-500/45 bg-violet-500/15 text-violet-100'
                        : 'border-border-subtle bg-canvas/55 text-ink-muted hover:border-border-strong hover:bg-elevated hover:text-ink'
                    }`}
                  >
                    <p className="line-clamp-2 break-words text-xs font-medium text-ink">
                      {titleText}
                    </p>
                    <div className="mt-1.5 flex items-center justify-between gap-2 text-[11px] text-ink-subtle">
                      <span className="truncate">{formatTimestamp(session.updated_at)}</span>
                      <span className="shrink-0 font-mono">
                        {formatNumber(session.message_count)} msgs
                      </span>
                    </div>
                  </button>
                </li>
              );
            })}

            {hasNextPage ? (
              <li className="pt-1.5">
                <Button
                  variant="secondary"
                  size="sm"
                  isLoading={isFetchingNextPage}
                  onClick={onLoadMore}
                  className="w-full"
                >
                  Load More Conversations ({Math.max(0, totalSessions - sessions.length)} remaining)
                </Button>
              </li>
            ) : null}
          </ul>
        )}
      </div>
    </div>
  );
}
