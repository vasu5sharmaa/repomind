import { Cpu, FileSearch, Send, SlidersHorizontal, Sparkles } from 'lucide-react';
import { useState } from 'react';
import type { FormEvent, KeyboardEvent } from 'react';
import {
  EFFECTIVE_MAX_QUESTION_CHARS,
  QA_MAX_PATH_PREFIX_LENGTH,
  QA_MAX_TOP_K,
  QA_MIN_TOP_K,
  STARTER_QUESTIONS,
  validateQaDraft,
} from '../../lib/qaUtils';
import type { QaDraftState } from '../../lib/qaUtils';
import { CHUNKER_SYMBOL_TYPE_OPTIONS } from '../../lib/searchUtils';
import type { AskQuestionRequest } from '../../types/api';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

export interface QaComposerProps {
  draft: QaDraftState;
  onDraftChange: (next: QaDraftState) => void;
  availableLanguages: string[];
  qaEnabled: boolean;
  isSubmitting: boolean;
  hasExistingSession: boolean;
  onSubmit: (request: AskQuestionRequest) => void;
}

export function QaComposer({
  draft,
  onDraftChange,
  availableLanguages,
  qaEnabled,
  isSubmitting,
  hasExistingSession,
  onSubmit,
}: QaComposerProps) {
  const [validationError, setValidationError] = useState<string | null>(null);
  const [showFilters, setShowFilters] = useState(false);

  const attemptSubmit = () => {
    if (!qaEnabled || isSubmitting) {
      return;
    }
    const checked = validateQaDraft(draft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }
    setValidationError(null);
    onSubmit(checked.request);
  };

  const handleFormSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    attemptSubmit();
  };

  const handleTextareaKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    const isImeComposing = event.nativeEvent.isComposing || event.keyCode === 229;
    if (event.key === 'Enter' && !event.shiftKey && !isImeComposing) {
      event.preventDefault();
      attemptSubmit();
    }
  };

  return (
    <Card padding="md">
      <div className="space-y-3">
        {!hasExistingSession ? (
          <div className="space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-ink-muted">
                <Sparkles className="h-3.5 w-3.5 text-violet-300" aria-hidden="true" />
                <span>Starter questions (populates input only)</span>
              </span>
              <span className="text-[11px] text-ink-subtle">
                Suggestions do not assume specific repository features.
              </span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {STARTER_QUESTIONS.map((suggestion) => (
                <button
                  key={suggestion}
                  type="button"
                  disabled={!qaEnabled || isSubmitting}
                  onClick={() => {
                    onDraftChange({ ...draft, question: suggestion });
                    setValidationError(null);
                  }}
                  className="rounded-lg border border-border-subtle bg-canvas/70 px-2.5 py-1.5 text-left text-xs text-ink-muted transition-colors hover:border-violet-500/40 hover:bg-elevated hover:text-ink disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {suggestion}
                </button>
              ))}
            </div>
          </div>
        ) : null}

        <form
          noValidate
          aria-label="Ask repository AI assistant"
          onSubmit={handleFormSubmit}
          className="space-y-3"
        >
          <div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label htmlFor="qa-question-input" className="text-xs font-medium text-ink">
                Ask about the indexed codebase
              </label>
              <span
                className={`font-mono text-[11px] ${
                  draft.question.length > EFFECTIVE_MAX_QUESTION_CHARS
                    ? 'text-rose-300'
                    : 'text-ink-subtle'
                }`}
              >
                {draft.question.length} / {EFFECTIVE_MAX_QUESTION_CHARS}
              </span>
            </div>

            <textarea
              id="qa-question-input"
              rows={3}
              value={draft.question}
              onChange={(event) => {
                onDraftChange({ ...draft, question: event.target.value });
                if (validationError) setValidationError(null);
              }}
              onKeyDown={handleTextareaKeyDown}
              placeholder="Ask a question about modules, error handling, symbols, or control flow (Enter to send, Shift+Enter for newline)..."
              disabled={!qaEnabled}
              aria-invalid={Boolean(validationError)}
              aria-describedby={validationError ? 'qa-validation-error' : undefined}
              className="mt-1.5 w-full resize-y rounded-lg border border-border-strong bg-canvas px-3 py-2 text-sm text-ink placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:opacity-60"
            />
          </div>

          <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <div
                role="group"
                aria-label="Answer generation mode"
                className="inline-flex rounded-lg border border-border-strong bg-canvas p-0.5 text-xs"
              >
                <button
                  type="button"
                  disabled={!qaEnabled}
                  aria-pressed={draft.useLlm}
                  onClick={() => onDraftChange({ ...draft, useLlm: true })}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors ${
                    draft.useLlm
                      ? 'bg-violet-600 text-white'
                      : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  <Cpu className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Local AI (Ollama)</span>
                </button>
                <button
                  type="button"
                  disabled={!qaEnabled}
                  aria-pressed={!draft.useLlm}
                  onClick={() => onDraftChange({ ...draft, useLlm: false })}
                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition-colors ${
                    !draft.useLlm
                      ? 'bg-cyan-600 text-white'
                      : 'text-ink-muted hover:text-ink'
                  }`}
                >
                  <FileSearch className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Extractive Only</span>
                </button>
              </div>

              <Button
                variant="ghost"
                size="sm"
                onClick={() => setShowFilters((prev) => !prev)}
                aria-expanded={showFilters}
              >
                <span className="inline-flex items-center gap-1.5">
                  <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
                  <span>Retrieval filters</span>
                </span>
              </Button>
            </div>

            <Button
              type="submit"
              variant="primary"
              size="md"
              isLoading={isSubmitting}
              disabled={!qaEnabled || isSubmitting}
              className="shrink-0"
            >
              <span className="inline-flex items-center gap-1.5">
                <Send className="h-3.5 w-3.5" aria-hidden="true" />
                <span>{isSubmitting ? 'Sending...' : 'Send Question'}</span>
              </span>
            </Button>
          </div>

          {showFilters ? (
            <div className="grid grid-cols-1 gap-3 border-t border-border-subtle pt-3 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <label htmlFor="qa-language-filter" className="block text-[11px] text-ink-muted">
                  Language
                </label>
                <select
                  id="qa-language-filter"
                  value={draft.language}
                  onChange={(event) => {
                    onDraftChange({ ...draft, language: event.target.value });
                    if (validationError) setValidationError(null);
                  }}
                  disabled={!qaEnabled}
                  className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 text-xs text-ink disabled:opacity-60"
                >
                  <option value="">All languages</option>
                  {availableLanguages.map((lang) => (
                    <option key={lang} value={lang}>
                      {lang}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="qa-symbol-type-filter" className="block text-[11px] text-ink-muted">
                  Symbol type
                </label>
                <select
                  id="qa-symbol-type-filter"
                  value={draft.symbolType}
                  onChange={(event) => {
                    onDraftChange({ ...draft, symbolType: event.target.value });
                    if (validationError) setValidationError(null);
                  }}
                  disabled={!qaEnabled}
                  className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 text-xs text-ink disabled:opacity-60"
                >
                  <option value="">All symbol types</option>
                  {CHUNKER_SYMBOL_TYPE_OPTIONS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label htmlFor="qa-path-prefix-filter" className="block text-[11px] text-ink-muted">
                  File path prefix
                </label>
                <input
                  id="qa-path-prefix-filter"
                  type="text"
                  maxLength={QA_MAX_PATH_PREFIX_LENGTH}
                  value={draft.filePathPrefix}
                  onChange={(event) => {
                    onDraftChange({ ...draft, filePathPrefix: event.target.value });
                    if (validationError) setValidationError(null);
                  }}
                  placeholder="e.g. src/app/"
                  disabled={!qaEnabled}
                  className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink placeholder:text-ink-subtle disabled:opacity-60"
                />
              </div>

              <div>
                <label htmlFor="qa-top-k-input" className="block text-[11px] text-ink-muted">
                  Top-k chunks (1–{QA_MAX_TOP_K})
                </label>
                <input
                  id="qa-top-k-input"
                  type="number"
                  min={QA_MIN_TOP_K}
                  max={QA_MAX_TOP_K}
                  value={draft.topKInput}
                  onChange={(event) => {
                    onDraftChange({ ...draft, topKInput: event.target.value });
                    if (validationError) setValidationError(null);
                  }}
                  disabled={!qaEnabled}
                  className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink disabled:opacity-60"
                />
              </div>
            </div>
          ) : null}

          {validationError ? (
            <p
              id="qa-validation-error"
              role="alert"
              className="rounded-lg border border-rose-500/40 bg-rose-950/25 px-3 py-2 text-xs text-rose-200"
            >
              {validationError}
            </p>
          ) : null}
        </form>
      </div>
    </Card>
  );
}
