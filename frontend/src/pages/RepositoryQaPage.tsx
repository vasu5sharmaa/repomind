import {
  AlertTriangle,
  ArrowLeft,
  ArrowUpRight,
  Clock,
  History,
  Info,
  Loader2,
  MessageSquareCode,
  Plus,
  RefreshCw,
  X,
} from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ApiClientError } from '../api/client';
import { AppShell } from '../components/layout/AppShell';
import { QaComposer } from '../components/qa/QaComposer';
import { QaMessageBubble } from '../components/qa/QaMessageBubble';
import { QaSessionHistoryPanel } from '../components/qa/QaSessionHistoryPanel';
import { SearchReadinessBanner } from '../components/search/SearchReadinessBanner';
import { Badge } from '../components/ui/Badge';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { ErrorPanel } from '../components/ui/ErrorPanel';
import { Skeleton } from '../components/ui/Skeleton';
import {
  QA_MESSAGES_PAGE_SIZE,
  useFetchQaSessionPage,
  useIndexStatusQuery,
  useQaSessionsInfiniteQuery,
  useReconcileQaSession,
  useRepositoryQaMutation,
  useRepositoryQuery,
} from '../hooks/useRepositoryQueries';
import { mapSessionMessagesToTimeline, mergeTimelineMessages } from '../lib/qaUtils';
import type { QaDraftState, QaTimelineMessage } from '../lib/qaUtils';
import type { AskQuestionRequest, QaSessionSummaryItem } from '../types/api';

interface ConversationAmbiguityAlert {
  kind: 'timeout' | 'cancelled' | 'conflict';
  sessionId: string | null;
  error: ApiClientError;
}

function isMlUnavailableError(error: unknown): boolean {
  if (!(error instanceof ApiClientError)) {
    return false;
  }
  return (
    error.status === 503 &&
    (error.errorCode === 'embedding_model_unavailable' ||
      error.errorCode === 'embedding_model_error')
  );
}

function GlobalQaEmptyState() {
  const navigate = useNavigate();
  const [repoIdInput, setRepoIdInput] = useState('');

  const handleOpenRepo = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = repoIdInput.trim();
    if (!trimmed) {
      return;
    }
    navigate(`/repos/${encodeURIComponent(trimmed)}/qa`);
  };

  return (
    <Card padding="lg" className="mx-auto max-w-2xl">
      <div className="flex flex-col items-start gap-4">
        <div className="flex items-center gap-3">
          <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-violet-500/35 bg-violet-500/15 text-violet-300">
            <MessageSquareCode className="h-5 w-5" aria-hidden="true" />
          </span>
          <div>
            <h1 className="text-xl font-semibold tracking-tight text-ink">
              Repository AI Assistant
            </h1>
            <p className="mt-1 text-sm text-ink-muted">
              Select or ingest an indexed repository to ask natural-language codebase questions
              with verified file and line citations and persistent session history.
            </p>
          </div>
        </div>

        <div className="w-full space-y-2 rounded-lg border border-border-subtle bg-canvas/60 p-4 text-xs leading-relaxed text-ink-muted">
          <p className="font-semibold text-ink">Grounded hybrid QA pipeline (M5):</p>
          <ol className="list-inside list-decimal space-y-1">
            <li>Ingest a public GitHub repository on Overview and run AST parsing.</li>
            <li>
              Build the Stage 3 FAISS index (<span className="font-mono">all-MiniLM-L6-v2</span>{' '}
              in WSL2 <span className="font-mono">repomind-phase0</span>).
            </li>
            <li>
              Ask multi-turn questions and restore prior sessions using optional local Ollama or
              deterministic extractive fallback.
            </li>
          </ol>
        </div>

        <form onSubmit={handleOpenRepo} className="flex w-full flex-col gap-2 sm:flex-row">
          <input
            type="text"
            value={repoIdInput}
            onChange={(event) => setRepoIdInput(event.target.value)}
            placeholder="Or enter an indexed repository UUID..."
            aria-label="Repository ID"
            className="h-9 min-w-0 flex-1 rounded-lg border border-border-strong bg-canvas px-3 font-mono text-xs text-ink placeholder:text-ink-subtle"
          />
          <Button type="submit" variant="secondary" size="sm" disabled={!repoIdInput.trim()}>
            Open AI Assistant
          </Button>
        </form>

        <Link
          to="/"
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-violet-500/50 bg-violet-600 px-3.5 text-xs font-medium text-white transition-colors hover:bg-violet-500"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Go to Repository Overview</span>
        </Link>
      </div>
    </Card>
  );
}

interface RepositoryQaWorkspaceProps {
  repositoryId: string;
}

function RepositoryQaWorkspace({ repositoryId }: RepositoryQaWorkspaceProps) {
  const [searchParams, setSearchParams] = useSearchParams();
  const urlSessionId = searchParams.get('session')?.trim() || null;

  const repositoryQuery = useRepositoryQuery(repositoryId);
  const repository = repositoryQuery.data;
  const isIngestCompleted = repository?.status === 'completed';

  const indexStatusQuery = useIndexStatusQuery(repositoryId, Boolean(isIngestCompleted));
  const sessionsQuery = useQaSessionsInfiniteQuery(repositoryId, Boolean(repository));
  const qaMutation = useRepositoryQaMutation(repositoryId);
  const fetchSessionPage = useFetchQaSessionPage(repositoryId);
  const reconcileSession = useReconcileQaSession(repositoryId);

  const [activeSessionId, setActiveSessionId] = useState<string | null>(urlSessionId);
  const [turns, setTurns] = useState<QaTimelineMessage[]>([]);
  const [totalSessionMessages, setTotalSessionMessages] = useState<number>(0);
  const [isLoadingSession, setIsLoadingSession] = useState(false);
  const [isLoadingMoreMessages, setIsLoadingMoreMessages] = useState(false);
  const [sessionRestoreError, setSessionRestoreError] = useState<unknown>(null);
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [ambiguityAlert, setAmbiguityAlert] = useState<ConversationAmbiguityAlert | null>(null);
  const [isReconciling, setIsReconciling] = useState(false);
  const [reconcileError, setReconcileError] = useState<unknown>(null);
  const [mobileHistoryOpen, setMobileHistoryOpen] = useState(false);

  const [draft, setDraft] = useState<QaDraftState>({
    question: '',
    useLlm: true,
    topKInput: '6',
    filePathPrefix: '',
    language: '',
    symbolType: '',
  });

  // Strict repo/epoch/concurrency/session guards against late arrivals across switches or New Chat
  const activeRepoRef = useRef(repositoryId);
  const activeSessionRef = useRef<string | null>(urlSessionId);
  const conversationEpochRef = useRef(0);
  const inFlightRef = useRef(false);
  const timelineEndRef = useRef<HTMLDivElement | null>(null);
  const restoredInitialUrlRef = useRef<string | null>(null);
  const pendingUrlSyncRef = useRef<string | null | undefined>(undefined);

  useEffect(() => {
    activeRepoRef.current = repositoryId;
  }, [repositoryId]);

  useEffect(() => {
    if (!mobileHistoryOpen) {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setMobileHistoryOpen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [mobileHistoryOpen]);

  useEffect(() => {
    if (turns.length > 0 && !isLoadingMoreMessages) {
      timelineEndRef.current?.scrollIntoView?.({ block: 'end' });
    }
  }, [turns.length, pendingQuestion, isLoadingMoreMessages]);

  const loadPersistedSession = useCallback(
    async (
      targetSessionId: string,
      options: { updateUrl?: boolean } = {},
    ) => {
      qaMutation.abortActiveRequest();
      qaMutation.reset();
      conversationEpochRef.current += 1;
      inFlightRef.current = false;

      const epochAtStart = conversationEpochRef.current;
      const repoAtStart = repositoryId;

      activeSessionRef.current = targetSessionId;
      restoredInitialUrlRef.current = targetSessionId;
      setActiveSessionId(targetSessionId);
      setTurns([]);
      setTotalSessionMessages(0);
      setPendingQuestion(null);
      setAmbiguityAlert(null);
      setReconcileError(null);
      setSessionRestoreError(null);
      setIsLoadingSession(true);
      setMobileHistoryOpen(false);

      if (options.updateUrl) {
        if (searchParams.get('session') !== targetSessionId) {
          pendingUrlSyncRef.current = targetSessionId;
          const nextParams = new URLSearchParams(searchParams);
          nextParams.set('session', targetSessionId);
          setSearchParams(nextParams);
        } else {
          pendingUrlSyncRef.current = undefined;
        }
      }

      try {
        const detail = await fetchSessionPage(targetSessionId, {
          limit: QA_MESSAGES_PAGE_SIZE,
          offset: 0,
        });
        if (
          activeRepoRef.current !== repoAtStart ||
          conversationEpochRef.current !== epochAtStart ||
          detail.repository_id !== repoAtStart ||
          detail.session_id !== targetSessionId
        ) {
          return;
        }
        setTotalSessionMessages(detail.total_messages);
        setTurns(mapSessionMessagesToTimeline(detail.session_id, detail.messages));
      } catch (err) {
        if (
          activeRepoRef.current === repoAtStart &&
          conversationEpochRef.current === epochAtStart
        ) {
          setSessionRestoreError(err);
        }
      } finally {
        if (
          activeRepoRef.current === repoAtStart &&
          conversationEpochRef.current === epochAtStart
        ) {
          setIsLoadingSession(false);
        }
      }
    },
    [fetchSessionPage, qaMutation, repositoryId, searchParams, setSearchParams],
  );

  // Restore persisted session from ?session=... deep link or browser navigation cleanly
  useEffect(() => {
    if (!repository) {
      return;
    }
    if (pendingUrlSyncRef.current !== undefined) {
      if ((urlSessionId ?? null) === pendingUrlSyncRef.current) {
        pendingUrlSyncRef.current = undefined;
      } else {
        return;
      }
    }
    if (!urlSessionId) {
      restoredInitialUrlRef.current = null;
      return;
    }
    if (
      restoredInitialUrlRef.current !== urlSessionId &&
      (activeSessionRef.current !== urlSessionId || turns.length === 0)
    ) {
      restoredInitialUrlRef.current = urlSessionId;
      void loadPersistedSession(urlSessionId, { updateUrl: false });
    }
  }, [loadPersistedSession, repository, turns.length, urlSessionId]);

  const handleLoadMoreMessages = async () => {
    if (!activeSessionId || isLoadingMoreMessages || isLoadingSession) {
      return;
    }
    const epochAtClick = conversationEpochRef.current;
    const repoAtClick = repositoryId;
    const targetSessionId = activeSessionId;
    const nextOffset = turns.length;

    setIsLoadingMoreMessages(true);
    setSessionRestoreError(null);

    try {
      const detail = await fetchSessionPage(targetSessionId, {
        limit: QA_MESSAGES_PAGE_SIZE,
        offset: nextOffset,
      });
      if (
        activeRepoRef.current !== repoAtClick ||
        conversationEpochRef.current !== epochAtClick ||
        detail.repository_id !== repoAtClick ||
        detail.session_id !== targetSessionId
      ) {
        return;
      }
      setTotalSessionMessages(detail.total_messages);
      const mapped = mapSessionMessagesToTimeline(detail.session_id, detail.messages);
      setTurns((prev) => mergeTimelineMessages(prev, mapped));
    } catch (err) {
      if (
        activeRepoRef.current === repoAtClick &&
        conversationEpochRef.current === epochAtClick
      ) {
        setSessionRestoreError(err);
      }
    } finally {
      if (
        activeRepoRef.current === repoAtClick &&
        conversationEpochRef.current === epochAtClick
      ) {
        setIsLoadingMoreMessages(false);
      }
    }
  };

  const sessionList = useMemo(() => {
    const seen = new Set<string>();
    const items: QaSessionSummaryItem[] = [];
    for (const page of sessionsQuery.data?.pages ?? []) {
      for (const session of page.sessions) {
        if (session.repository_id === repositoryId && !seen.has(session.session_id)) {
          seen.add(session.session_id);
          items.push(session);
        }
      }
    }
    return items;
  }, [repositoryId, sessionsQuery.data]);

  const totalSessions = sessionsQuery.data?.pages[0]?.total ?? sessionList.length;

  const availableLanguages = useMemo(() => {
    if (!repository) {
      return [];
    }
    return Object.keys(repository.languages).sort((a, b) => a.localeCompare(b));
  }, [repository]);

  const indexStatus = indexStatusQuery.data;
  const isQaReady =
    Boolean(isIngestCompleted) &&
    indexStatus?.status === 'completed' &&
    !indexStatus.is_stale;

  const isBusy = qaMutation.isPending || isReconciling || isLoadingSession;

  const handleNewChat = () => {
    qaMutation.abortActiveRequest();
    qaMutation.reset();
    conversationEpochRef.current += 1;
    inFlightRef.current = false;
    activeSessionRef.current = null;
    restoredInitialUrlRef.current = null;
    setActiveSessionId(null);
    setTurns([]);
    setTotalSessionMessages(0);
    setPendingQuestion(null);
    setAmbiguityAlert(null);
    setReconcileError(null);
    setSessionRestoreError(null);
    setMobileHistoryOpen(false);

    if (searchParams.has('session')) {
      pendingUrlSyncRef.current = null;
      const nextParams = new URLSearchParams(searchParams);
      nextParams.delete('session');
      setSearchParams(nextParams);
    }
  };

  const handleReconcile = async (targetSessionId: string) => {
    if (isReconciling) {
      return;
    }
    const epochAtClick = conversationEpochRef.current;
    const repoAtClick = repositoryId;
    setIsReconciling(true);
    setReconcileError(null);

    try {
      const detail = await reconcileSession(targetSessionId);
      if (
        activeRepoRef.current !== repoAtClick ||
        conversationEpochRef.current !== epochAtClick ||
        detail.repository_id !== repoAtClick ||
        detail.session_id !== targetSessionId
      ) {
        return;
      }
      activeSessionRef.current = detail.session_id;
      setActiveSessionId(detail.session_id);
      setTotalSessionMessages(detail.total_messages);
      const mapped = mapSessionMessagesToTimeline(detail.session_id, detail.messages);
      setTurns((prev) => mergeTimelineMessages(prev, mapped));
      setAmbiguityAlert(null);
      qaMutation.reset();
      void sessionsQuery.refetch();
    } catch (err) {
      if (
        activeRepoRef.current === repoAtClick &&
        conversationEpochRef.current === epochAtClick
      ) {
        setReconcileError(err);
      }
    } finally {
      if (
        activeRepoRef.current === repoAtClick &&
        conversationEpochRef.current === epochAtClick
      ) {
        setIsReconciling(false);
      }
    }
  };

  const handleSubmitQuestion = (request: AskQuestionRequest) => {
    if (!isQaReady || isBusy || inFlightRef.current) {
      return;
    }

    const submissionRepoId = repositoryId;
    const submissionEpoch = conversationEpochRef.current;
    const expectedSessionId = activeSessionId;

    inFlightRef.current = true;
    setAmbiguityAlert(null);
    setReconcileError(null);
    setSessionRestoreError(null);
    setPendingQuestion(request.question);

    const payload: AskQuestionRequest = {
      ...request,
      ...(expectedSessionId ? { session_id: expectedSessionId } : {}),
    };

    qaMutation.mutate(payload, {
      onSuccess: (response) => {
        if (
          activeRepoRef.current !== submissionRepoId ||
          conversationEpochRef.current !== submissionEpoch ||
          response.repository_id !== submissionRepoId ||
          (expectedSessionId && response.session_id !== expectedSessionId)
        ) {
          return;
        }

        inFlightRef.current = false;
        setPendingQuestion(null);
        activeSessionRef.current = response.session_id;
        restoredInitialUrlRef.current = response.session_id;
        setActiveSessionId(response.session_id);
        setDraft((prev) => ({ ...prev, question: '' }));

        if (searchParams.get('session') !== response.session_id) {
          pendingUrlSyncRef.current = response.session_id;
          const nextParams = new URLSearchParams(searchParams);
          nextParams.set('session', response.session_id);
          setSearchParams(nextParams, { replace: true });
        }

        const userTurnIndex = Math.max(0, response.turn_index - 1);
        const userMessage: QaTimelineMessage = {
          id: `${response.session_id}-turn-${userTurnIndex}`,
          role: 'user',
          turnIndex: userTurnIndex,
          content: response.question,
          answerMode: null,
          usedLlm: false,
          modelName: null,
          fallbackReason: null,
          insufficientEvidence: false,
          maxRelevanceScore: null,
          generationId: null,
          citations: [],
          createdAt: response.created_at,
        };
        const assistantMessage: QaTimelineMessage = {
          id: `${response.session_id}-turn-${response.turn_index}`,
          role: 'assistant',
          turnIndex: response.turn_index,
          content: response.answer,
          answerMode: response.answer_mode,
          usedLlm: response.used_llm,
          modelName: response.model_name,
          fallbackReason: response.fallback_reason,
          insufficientEvidence: response.insufficient_evidence,
          maxRelevanceScore: response.max_relevance_score,
          generationId: response.generation_id,
          citations: response.citations,
          createdAt: response.created_at,
        };

        setTotalSessionMessages((prev) => Math.max(prev + 2, response.turn_index + 1));
        setTurns((prev) => mergeTimelineMessages(prev, [userMessage, assistantMessage]));
      },
      onError: (err) => {
        if (
          activeRepoRef.current !== submissionRepoId ||
          conversationEpochRef.current !== submissionEpoch
        ) {
          return;
        }

        inFlightRef.current = false;
        setPendingQuestion(null);

        if (err instanceof ApiClientError && err.status === 409) {
          void indexStatusQuery.refetch();
        }

        if (
          err instanceof ApiClientError &&
          (err.isTimeout ||
            err.errorCode === 'request_aborted' ||
            err.errorCode === 'qa_session_conflict')
        ) {
          const kind =
            err.errorCode === 'qa_session_conflict'
              ? 'conflict'
              : err.isTimeout
                ? 'timeout'
                : 'cancelled';
          setAmbiguityAlert({
            kind,
            sessionId: expectedSessionId,
            error: err,
          });
          // Refresh persisted history in case server completed the turn before or after client disconnect
          void sessionsQuery.refetch();
        }
      },
    });
  };

  if (repositoryQuery.isLoading) {
    return (
      <div className="space-y-4" role="status" aria-label="Loading repository AI assistant">
        <Skeleton className="h-14 w-full" />
        <Skeleton className="h-56 w-full" />
      </div>
    );
  }

  if (repositoryQuery.isError || !repository) {
    return (
      <div className="space-y-4">
        <ErrorPanel
          title="Could not load repository for AI Assistant"
          error={repositoryQuery.error}
          onRetry={() => void repositoryQuery.refetch()}
        />
        <Link
          to="/"
          className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-border-strong bg-elevated px-3.5 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          <span>Return to Overview</span>
        </Link>
      </div>
    );
  }

  const qaError = qaMutation.isError ? qaMutation.error : null;
  const mlUnavailable = isMlUnavailableError(qaError);
  const canStartNewChat = Boolean(
    activeSessionId ||
      turns.length > 0 ||
      pendingQuestion ||
      ambiguityAlert ||
      qaError ||
      sessionRestoreError,
  );
  const remainingMessages = Math.max(0, totalSessionMessages - turns.length);

  return (
    <div className="min-w-0 space-y-4">
      {/* Header */}
      <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-ink sm:text-xl">
              Repository AI Assistant
            </h1>
            {activeSessionId ? (
              <Badge variant="violet" title={`Session ID: ${activeSessionId}`}>
                <span className="font-mono">session {activeSessionId.slice(0, 8)}</span>
              </Badge>
            ) : (
              <Badge variant="neutral">New conversation</Badge>
            )}
          </div>
          <p className="mt-0.5 text-xs text-ink-muted">
            Multi-turn grounded Q&amp;A for{' '}
            <span className="font-mono text-ink">
              {repository.owner}/{repository.name}
            </span>{' '}
            with FAISS retrieval, optional local Ollama synthesis, and extractive fallback.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setMobileHistoryOpen(true)}
            className="lg:hidden"
          >
            <span className="inline-flex items-center gap-1.5">
              <History className="h-3.5 w-3.5" aria-hidden="true" />
              <span>History ({formatHistoryCount(totalSessions)})</span>
            </span>
          </Button>

          <Button
            variant="secondary"
            size="sm"
            disabled={!canStartNewChat}
            onClick={handleNewChat}
          >
            <span className="inline-flex items-center gap-1.5">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />
              <span>New Chat</span>
            </span>
          </Button>

          <Link
            to={`/repos/${encodeURIComponent(repositoryId)}/search`}
            className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
          >
            <span>Semantic Search</span>
            <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
          </Link>
        </div>
      </div>

      {/* Mobile Conversation History Drawer */}
      {mobileHistoryOpen ? (
        <div
          className="fixed inset-0 z-50 flex lg:hidden"
          role="dialog"
          aria-modal="true"
          aria-label="Conversation history drawer"
        >
          <div
            className="fixed inset-0 bg-black/70 backdrop-blur-sm"
            onClick={() => setMobileHistoryOpen(false)}
            aria-hidden="true"
          />
          <div className="relative z-10 flex h-full w-80 max-w-[90vw] flex-col border-r border-border-strong bg-canvas p-3 shadow-2xl">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-xs font-semibold text-ink">Conversation History</span>
              <button
                type="button"
                onClick={() => setMobileHistoryOpen(false)}
                aria-label="Close conversation history drawer"
                className="rounded-lg p-1 text-ink-muted hover:bg-elevated hover:text-ink"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <QaSessionHistoryPanel
              sessions={sessionList}
              totalSessions={totalSessions}
              activeSessionId={activeSessionId}
              isLoading={sessionsQuery.isLoading}
              isFetching={sessionsQuery.isFetching}
              isFetchingNextPage={sessionsQuery.isFetchingNextPage}
              hasNextPage={Boolean(sessionsQuery.hasNextPage)}
              error={sessionsQuery.error}
              onRefresh={() => void sessionsQuery.refetch()}
              onLoadMore={() => void sessionsQuery.fetchNextPage()}
              onSelectSession={(sid) => void loadPersistedSession(sid, { updateUrl: true })}
              onNewChat={handleNewChat}
              className="min-h-0 flex-1"
            />
          </div>
        </div>
      ) : null}

      <div className="flex flex-col gap-4 lg:flex-row lg:items-start">
        {/* Desktop Persistent History Sidebar */}
        <aside className="hidden w-72 shrink-0 lg:block xl:w-80">
          <div className="h-[72vh] max-h-[72vh]">
            <QaSessionHistoryPanel
              sessions={sessionList}
              totalSessions={totalSessions}
              activeSessionId={activeSessionId}
              isLoading={sessionsQuery.isLoading}
              isFetching={sessionsQuery.isFetching}
              isFetchingNextPage={sessionsQuery.isFetchingNextPage}
              hasNextPage={Boolean(sessionsQuery.hasNextPage)}
              error={sessionsQuery.error}
              onRefresh={() => void sessionsQuery.refetch()}
              onLoadMore={() => void sessionsQuery.fetchNextPage()}
              onSelectSession={(sid) => void loadPersistedSession(sid, { updateUrl: true })}
              onNewChat={handleNewChat}
            />
          </div>
        </aside>

        {/* Main Conversation Workspace */}
        <div className="min-w-0 flex-1 space-y-4">
          <SearchReadinessBanner
            repository={repository}
            indexStatus={indexStatus}
            isLoading={indexStatusQuery.isLoading}
            isFetching={indexStatusQuery.isFetching}
            error={indexStatusQuery.error}
            onRefresh={() => void indexStatusQuery.refetch()}
          />

          {sessionRestoreError ? (
            <div className="space-y-2">
              <ErrorPanel
                title="Could not load persisted conversation"
                error={sessionRestoreError}
                onRetry={
                  activeSessionId
                    ? () => void loadPersistedSession(activeSessionId, { updateUrl: false })
                    : undefined
                }
              />
              <Button variant="secondary" size="sm" onClick={handleNewChat}>
                Start New Chat
              </Button>
            </div>
          ) : null}

          <Card padding="none" className="overflow-hidden">
            <div
              aria-label="Conversation timeline"
              className="max-h-[52vh] min-h-[260px] space-y-4 overflow-y-auto p-4"
            >
              {isLoadingSession ? (
                <div className="space-y-3" role="status" aria-label="Restoring conversation messages">
                  <Skeleton className="h-16 w-3/4 self-end" />
                  <Skeleton className="h-28 w-full" />
                  <Skeleton className="h-16 w-2/3" />
                </div>
              ) : turns.length === 0 && !pendingQuestion ? (
                <div className="flex min-h-[200px] flex-col items-center justify-center text-center">
                  <MessageSquareCode className="h-9 w-9 text-ink-subtle" aria-hidden="true" />
                  <h2 className="mt-3 text-sm font-semibold text-ink">
                    {isQaReady
                      ? 'Ask a question or select a saved conversation'
                      : 'Complete FAISS indexing before asking new questions'}
                  </h2>
                  <p className="mt-1 max-w-lg text-xs text-ink-muted">
                    {isQaReady
                      ? 'First-turn questions create a repository-scoped session automatically. Select any saved session from Recent Conversations to restore and continue it.'
                      : 'Use the Overview Analysis Pipeline to ingest, parse, and index this repository first. Existing saved sessions remain readable in Recent Conversations.'}
                  </p>
                </div>
              ) : (
                <>
                  {turns.map((msg) => (
                    <QaMessageBubble
                      key={msg.id}
                      repositoryId={repositoryId}
                      message={msg}
                      activeGenerationId={indexStatus?.active_generation_id}
                    />
                  ))}

                  {remainingMessages > 0 ? (
                    <div className="flex justify-center pt-1">
                      <Button
                        variant="secondary"
                        size="sm"
                        isLoading={isLoadingMoreMessages}
                        onClick={() => void handleLoadMoreMessages()}
                      >
                        Load More Messages ({remainingMessages} remaining)
                      </Button>
                    </div>
                  ) : null}
                </>
              )}

              {pendingQuestion ? (
                <div className="space-y-3">
                  <div className="flex justify-end">
                    <div className="max-w-full rounded-xl border border-violet-500/35 bg-violet-950/25 px-4 py-3 text-sm text-ink sm:max-w-[85%]">
                      <p className="whitespace-pre-wrap break-words">{pendingQuestion}</p>
                    </div>
                  </div>
                  <div
                    role="status"
                    aria-label="Generating repository answer"
                    className="flex items-start gap-2.5 rounded-xl border border-cyan-500/30 bg-cyan-950/15 p-4 text-xs text-cyan-100"
                  >
                    <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-cyan-300" aria-hidden="true" />
                    <div className="space-y-1">
                      <p className="font-semibold">
                        Retrieving code evidence &amp; waiting for backend response...
                      </p>
                      <p className="text-cyan-200/80">
                        Requests complete atomically (non-streaming). Local Ollama synthesis may take
                        up to ~30 seconds or fall back cleanly to extractive evidence.
                      </p>
                    </div>
                  </div>
                </div>
              ) : null}

              <div ref={timelineEndRef} />
            </div>
          </Card>

          {ambiguityAlert ? (
            <div
              role="alert"
              aria-label="Conversation outcome uncertain"
              className="rounded-xl border border-amber-500/40 bg-amber-950/25 p-4 text-xs"
            >
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div className="flex items-start gap-2.5">
                  {ambiguityAlert.kind === 'timeout' ? (
                    <Clock className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
                  ) : (
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
                  )}
                  <div className="space-y-1.5">
                    <p className="font-semibold text-amber-100">
                      {ambiguityAlert.kind === 'conflict'
                        ? 'Concurrent session update conflict (HTTP 409)'
                        : ambiguityAlert.kind === 'timeout'
                          ? 'Request timed out — server execution outcome is unknown'
                          : 'Request was cancelled locally — server may still have persisted the turn'}
                    </p>
                    <p className="text-amber-200/85">
                      {ambiguityAlert.sessionId
                        ? `The backend may still have processed and persisted the turn for session ${ambiguityAlert.sessionId.slice(0, 8)}. Reconcile the persisted session before retrying to avoid duplicate turns.`
                        : 'This turn timed out or was cancelled before a session ID returned. Conversation history has been refreshed in case a new session persisted; an unchanged history list does not prove server execution has stopped.'}
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
                  {ambiguityAlert.sessionId ? (
                    <Button
                      variant="primary"
                      size="sm"
                      isLoading={isReconciling}
                      onClick={() =>
                        ambiguityAlert.sessionId && void handleReconcile(ambiguityAlert.sessionId)
                      }
                    >
                      <span className="inline-flex items-center gap-1.5">
                        <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                        <span>Reconcile Session</span>
                      </span>
                    </Button>
                  ) : (
                    <>
                      <Button
                        variant="secondary"
                        size="sm"
                        isLoading={sessionsQuery.isFetching}
                        onClick={() => void sessionsQuery.refetch()}
                      >
                        <span className="inline-flex items-center gap-1.5">
                          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                          <span>Refresh History</span>
                        </span>
                      </Button>
                      <Button variant="ghost" size="sm" onClick={handleNewChat}>
                        Start Fresh Chat
                      </Button>
                    </>
                  )}
                </div>
              </div>

              {reconcileError ? (
                <ErrorPanel
                  title="Could not reconcile persisted session history"
                  error={reconcileError}
                  className="mt-3"
                />
              ) : null}
            </div>
          ) : qaError ? (
            mlUnavailable ? (
              <div className="space-y-2">
                <ErrorPanel
                  title="Local CPU ML runtime unavailable on active backend"
                  error={qaError}
                />
                <p className="rounded-lg border border-border-subtle bg-surface/80 px-3 py-2 text-xs text-ink-muted">
                  Windows Smart App Control may block native ML libraries required to embed
                  questions against FAISS. Run the backend inside WSL2 (
                  <span className="font-mono">repomind-phase0</span>) with its separate Linux data
                  directory.
                </p>
              </div>
            ) : qaError.status === 409 ? (
              <div className="space-y-2">
                <ErrorPanel
                  title="QA blocked by repository or index state"
                  error={qaError}
                />
                <Link
                  to={`/repos/${encodeURIComponent(repositoryId)}`}
                  className="inline-flex h-8 items-center gap-1 rounded-lg border border-border-strong bg-elevated px-3 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
                >
                  <span>Open Overview Pipeline</span>
                  <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </div>
            ) : (
              <ErrorPanel
                title={
                  qaError.status === 422
                    ? 'Question validation failed'
                    : 'Repository QA request failed'
                }
                error={qaError}
              />
            )
          ) : null}

          <QaComposer
            draft={draft}
            onDraftChange={setDraft}
            availableLanguages={availableLanguages}
            qaEnabled={isQaReady}
            isSubmitting={isBusy}
            hasExistingSession={Boolean(activeSessionId || turns.length > 0)}
            onSubmit={handleSubmitQuestion}
          />

          <p className="flex items-center gap-1.5 text-[11px] text-ink-subtle">
            <Info className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
            <span>
              Conversations persist in the backend repository database rather than browser
              localStorage or sessionStorage.
            </span>
          </p>
        </div>
      </div>
    </div>
  );
}

function formatHistoryCount(total: number): string {
  return Number.isFinite(total) ? String(total) : '0';
}

export function RepositoryQaPage() {
  const { repositoryId } = useParams<{ repositoryId?: string }>();

  return (
    <AppShell section="qa">
      {repositoryId ? (
        <RepositoryQaWorkspace key={repositoryId} repositoryId={repositoryId} />
      ) : (
        <GlobalQaEmptyState />
      )}
    </AppShell>
  );
}
