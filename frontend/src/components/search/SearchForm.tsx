import { Search, SlidersHorizontal, X } from 'lucide-react';
import { useState } from 'react';
import type { FormEvent } from 'react';
import type { NormalizedSemanticSearchParams } from '../../hooks/useRepositoryQueries';
import {
  CHUNKER_SYMBOL_TYPE_OPTIONS,
  MAX_SEARCH_PATH_PREFIX_LENGTH,
  MAX_SEARCH_QUERY_LENGTH,
  MAX_SEARCH_TOP_K,
  MIN_SEARCH_TOP_K,
  validateSearchDraft,
} from '../../lib/searchUtils';
import type { SearchDraftState } from '../../lib/searchUtils';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

export interface SearchFormProps {
  draft: SearchDraftState;
  onDraftChange: (next: SearchDraftState) => void;
  availableLanguages: string[];
  searchEnabled: boolean;
  isSubmitting: boolean;
  onSubmit: (params: NormalizedSemanticSearchParams) => void;
  onClearFilters?: () => void;
}

export function SearchForm({
  draft,
  onDraftChange,
  availableLanguages,
  searchEnabled,
  isSubmitting,
  onSubmit,
  onClearFilters,
}: SearchFormProps) {
  const [validationError, setValidationError] = useState<string | null>(null);

  const hasActiveFilters = Boolean(
    draft.filePathPrefix.trim() || draft.language.trim() || draft.symbolType.trim(),
  );

  const handleFormSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!searchEnabled || isSubmitting) {
      return;
    }

    const checked = validateSearchDraft(draft);
    if (!checked.valid) {
      setValidationError(checked.error);
      return;
    }

    setValidationError(null);
    onSubmit(checked.params);
  };

  const resetFilters = () => {
    setValidationError(null);
    onDraftChange({
      ...draft,
      filePathPrefix: '',
      language: '',
      symbolType: '',
      topKInput: '10',
    });
    onClearFilters?.();
  };

  return (
    <Card padding="md">
      <form
        role="search"
        noValidate
        aria-label="Semantic code search"
        onSubmit={handleFormSubmit}
        className="space-y-4"
      >
        <div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label htmlFor="semantic-search-query" className="text-xs font-medium text-ink">
              Semantic query
            </label>
            <span
              className={`font-mono text-[11px] ${
                draft.query.length > MAX_SEARCH_QUERY_LENGTH ? 'text-rose-300' : 'text-ink-subtle'
              }`}
            >
              {draft.query.length} / {MAX_SEARCH_QUERY_LENGTH}
            </span>
          </div>

          <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
            <div className="relative min-w-0 flex-1">
              <Search
                className="pointer-events-none absolute left-3 top-3 h-4 w-4 text-ink-subtle"
                aria-hidden="true"
              />
              <input
                id="semantic-search-query"
                type="text"
                value={draft.query}
                onChange={(event) => {
                  onDraftChange({ ...draft, query: event.target.value });
                  if (validationError) {
                    setValidationError(null);
                  }
                }}
                placeholder="e.g. How are cryptographic signatures validated or timestamped?"
                disabled={!searchEnabled}
                aria-invalid={Boolean(validationError)}
                aria-describedby={validationError ? 'search-validation-error' : undefined}
                className="h-10 w-full rounded-lg border border-border-strong bg-canvas pl-9 pr-9 text-sm text-ink placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:opacity-60"
              />
              {draft.query ? (
                <button
                  type="button"
                  onClick={() => {
                    onDraftChange({ ...draft, query: '' });
                    setValidationError(null);
                  }}
                  aria-label="Clear search query"
                  className="absolute right-2.5 top-2.5 rounded p-0.5 text-ink-subtle hover:bg-elevated hover:text-ink"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              ) : null}
            </div>

            <Button
              type="submit"
              variant="primary"
              size="md"
              isLoading={isSubmitting}
              disabled={!searchEnabled || isSubmitting}
              className="shrink-0"
            >
              Search Code
            </Button>
          </div>
        </div>

        <div className="space-y-2 border-t border-border-subtle pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-ink-muted">
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              Optional metadata filters
            </span>
            {hasActiveFilters || draft.topKInput !== '10' ? (
              <Button variant="ghost" size="sm" onClick={resetFilters}>
                Reset filters
              </Button>
            ) : null}
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label htmlFor="search-language-filter" className="block text-[11px] text-ink-muted">
                Language
              </label>
              <select
                id="search-language-filter"
                value={draft.language}
                onChange={(event) => {
                  onDraftChange({ ...draft, language: event.target.value });
                  if (validationError) setValidationError(null);
                }}
                disabled={!searchEnabled}
                className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 text-xs text-ink disabled:cursor-not-allowed disabled:opacity-60"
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
              <label htmlFor="search-symbol-type-filter" className="block text-[11px] text-ink-muted">
                Symbol type
              </label>
              <select
                id="search-symbol-type-filter"
                value={draft.symbolType}
                onChange={(event) => {
                  onDraftChange({ ...draft, symbolType: event.target.value });
                  if (validationError) setValidationError(null);
                }}
                disabled={!searchEnabled}
                className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 text-xs text-ink disabled:cursor-not-allowed disabled:opacity-60"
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
              <label htmlFor="search-path-prefix-filter" className="block text-[11px] text-ink-muted">
                File path prefix
              </label>
              <input
                id="search-path-prefix-filter"
                type="text"
                maxLength={MAX_SEARCH_PATH_PREFIX_LENGTH}
                value={draft.filePathPrefix}
                onChange={(event) => {
                  onDraftChange({ ...draft, filePathPrefix: event.target.value });
                  if (validationError) setValidationError(null);
                }}
                placeholder="e.g. src/app/"
                disabled={!searchEnabled}
                className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink placeholder:text-ink-subtle disabled:cursor-not-allowed disabled:opacity-60"
              />
            </div>

            <div>
              <label htmlFor="search-top-k-input" className="block text-[11px] text-ink-muted">
                Max results (top_k)
              </label>
              <input
                id="search-top-k-input"
                type="number"
                min={MIN_SEARCH_TOP_K}
                max={MAX_SEARCH_TOP_K}
                value={draft.topKInput}
                onChange={(event) => {
                  onDraftChange({ ...draft, topKInput: event.target.value });
                  if (validationError) setValidationError(null);
                }}
                disabled={!searchEnabled}
                className="mt-1 h-9 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink disabled:cursor-not-allowed disabled:opacity-60"
              />
            </div>
          </div>
        </div>

        {validationError ? (
          <p
            id="search-validation-error"
            role="alert"
            className="rounded-lg border border-rose-500/40 bg-rose-950/25 px-3 py-2 text-xs text-rose-200"
          >
            {validationError}
          </p>
        ) : null}
      </form>
    </Card>
  );
}
