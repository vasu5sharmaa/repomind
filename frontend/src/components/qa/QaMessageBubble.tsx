import { AlertTriangle, Bot, Check, Copy, Cpu, FileSearch, User } from 'lucide-react';
import { useMemo, useState } from 'react';
import { formatTimestamp } from '../../lib/format';
import { formatFallbackReasonLabel, parseSafeAnswerSegments } from '../../lib/qaUtils';
import type { QaTimelineMessage } from '../../lib/qaUtils';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { QaCitationCard } from './QaCitationCard';

export interface QaMessageBubbleProps {
  repositoryId: string;
  message: QaTimelineMessage;
  activeGenerationId?: string | null;
}

export function QaMessageBubble({
  repositoryId,
  message,
  activeGenerationId,
}: QaMessageBubbleProps) {
  const [copiedAnswer, setCopiedAnswer] = useState(false);
  const [focusedCitationId, setFocusedCitationId] = useState<string | null>(null);

  const safeSegments = useMemo(
    () =>
      message.role === 'assistant'
        ? parseSafeAnswerSegments(message.content, message.citations)
        : [],
    [message.role, message.content, message.citations],
  );

  if (message.role === 'user') {
    return (
      <article aria-label="User question" className="flex justify-end">
        <div className="max-w-full rounded-xl border border-violet-500/35 bg-violet-950/25 px-4 py-3 text-sm text-ink sm:max-w-[85%]">
          <div className="mb-1 flex items-center justify-end gap-2 text-[11px] text-violet-200/80">
            <span>You</span>
            <User className="h-3.5 w-3.5" aria-hidden="true" />
          </div>
          <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">
            {message.content}
          </p>
        </div>
      </article>
    );
  }

  const handleCopyAnswer = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopiedAnswer(true);
      window.setTimeout(() => setCopiedAnswer(false), 2000);
    } catch {
      setCopiedAnswer(false);
    }
  };

  const isOldGeneration = Boolean(
    activeGenerationId &&
      message.generationId &&
      activeGenerationId !== message.generationId,
  );

  return (
    <article
      aria-label="Assistant answer"
      className="rounded-xl border border-border-subtle bg-surface/90 p-4 text-sm"
    >
      <div className="flex flex-col gap-2 border-b border-border-subtle pb-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="inline-flex items-center gap-1.5 font-semibold text-ink">
            <Bot className="h-4 w-4 text-cyan-300" aria-hidden="true" />
            <span>RepoMind Assistant</span>
          </span>

          {message.answerMode === 'ollama' ? (
            <Badge variant="success">
              <Cpu className="h-3 w-3" aria-hidden="true" />
              <span>Local AI{message.modelName ? ` · ${message.modelName}` : ''}</span>
            </Badge>
          ) : message.answerMode === 'insufficient_evidence' || message.insufficientEvidence ? (
            <Badge variant="warning">
              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              <span>Insufficient Evidence</span>
            </Badge>
          ) : (
            <Badge variant="cyan">
              <FileSearch className="h-3 w-3" aria-hidden="true" />
              <span>Extractive Evidence</span>
            </Badge>
          )}

          {message.fallbackReason ? (
            <Badge variant="neutral" title={message.fallbackReason}>
              {formatFallbackReasonLabel(message.fallbackReason)}
            </Badge>
          ) : null}

          {message.generationId ? (
            <span
              className="font-mono text-[11px] text-ink-subtle"
              title={`Index generation ${message.generationId}`}
            >
              gen {message.generationId.slice(0, 8)}
            </span>
          ) : null}

          {message.reconciled ? <Badge variant="neutral">Reconciled</Badge> : null}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          <span className="text-[11px] text-ink-subtle">
            {formatTimestamp(message.createdAt)}
          </span>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => void handleCopyAnswer()}
            aria-label="Copy answer"
          >
            {copiedAnswer ? (
              <span className="inline-flex items-center gap-1.5">
                <Check className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                <span>Copied</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5">
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy answer</span>
              </span>
            )}
          </Button>
        </div>
      </div>

      {isOldGeneration ? (
        <p className="mt-3 rounded-lg border border-amber-500/35 bg-amber-950/20 px-3 py-1.5 text-[11px] text-amber-200">
          Answered against earlier index generation{' '}
          <span className="font-mono">{message.generationId?.slice(0, 8)}</span>. RepoMind does
          not store historical file snapshots, so Open in Explorer opens the current scanned source,
          which may differ from the cited snippet.
        </p>
      ) : null}

      {message.answerMode === 'insufficient_evidence' || message.insufficientEvidence ? (
        <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-950/15 px-3 py-2 text-xs text-amber-100">
          Retrieved repository evidence did not meet the relevance threshold to support an answer
          without guessing.
        </div>
      ) : null}

      <div className="mt-3 whitespace-pre-wrap break-words text-sm leading-relaxed text-ink">
        {safeSegments.map((seg, idx) => {
          if (seg.kind === 'code') {
            return (
              <code
                key={idx}
                className="rounded border border-border-subtle bg-canvas px-1.5 py-0.5 font-mono text-xs text-cyan-200"
              >
                {seg.text}
              </code>
            );
          }
          if (seg.kind === 'citation') {
            return (
              <button
                key={idx}
                type="button"
                onClick={() => setFocusedCitationId(seg.evidenceId)}
                className="mx-0.5 inline-flex items-center rounded border border-cyan-500/40 bg-cyan-500/15 px-1.5 py-0 font-mono text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
              >
                {seg.rawText}
              </button>
            );
          }
          return <span key={idx}>{seg.text}</span>;
        })}
      </div>

      {message.citations.length > 0 ? (
        <div className="mt-4 space-y-2 border-t border-border-subtle pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
              Verified Evidence Citations ({message.citations.length})
            </h3>
            <span className="text-[11px] text-ink-subtle">
              Citations reflect retrieved source evidence and do not verify every generated claim.
            </span>
          </div>
          <div className="space-y-2">
            {message.citations.map((cit) => (
              <QaCitationCard
                key={`${message.id}-${cit.evidence_id}-${cit.vector_id}`}
                repositoryId={repositoryId}
                citation={cit}
                isFocused={focusedCitationId === cit.evidence_id}
                isHistoricalGeneration={Boolean(
                  activeGenerationId && cit.generation_id !== activeGenerationId,
                )}
              />
            ))}
          </div>
        </div>
      ) : null}
    </article>
  );
}
