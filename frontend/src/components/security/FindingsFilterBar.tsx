import { Filter, RotateCcw, SlidersHorizontal, X } from 'lucide-react';
import { useState } from 'react';
import type { FormEvent } from 'react';
import {
  FINDING_CATEGORIES,
  FINDING_SEVERITIES,
  FINDING_SOURCES,
  FINDINGS_PAGE_SIZE_OPTIONS,
  MAX_FINDING_FILE_PATH_LENGTH,
  MAX_FINDING_RULE_ID_LENGTH,
  formatFindingCategoryLabel,
  formatFindingSeverityLabel,
  formatFindingSourceLabel,
} from '../../lib/findingsUtils';
import type { FindingsFilterDraft } from '../../lib/findingsUtils';
import type {
  AnalysisFindingsQueryParams,
  FindingCategory,
  FindingSeverity,
  FindingSource,
} from '../../types/api';
import { Badge } from '../ui/Badge';
import { Button } from '../ui/Button';
import { Card } from '../ui/Card';

export interface FindingsFilterBarProps {
  draft: FindingsFilterDraft;
  applied: AnalysisFindingsQueryParams;
  validationError: string | null;
  onDraftChange: (next: FindingsFilterDraft) => void;
  onApply: () => void;
  onReset: () => void;
  onClearSingleFilter: (
    field: 'category' | 'severity' | 'source' | 'file_path' | 'rule_id',
  ) => void;
}

export function FindingsFilterBar({
  draft,
  applied,
  validationError,
  onDraftChange,
  onApply,
  onReset,
  onClearSingleFilter,
}: FindingsFilterBarProps) {
  const [mobileFiltersOpen, setMobileFiltersOpen] = useState(false);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onApply();
  };

  const activeChips: Array<{
    key: 'category' | 'severity' | 'source' | 'file_path' | 'rule_id';
    label: string;
  }> = [];
  if (applied.category) {
    activeChips.push({
      key: 'category',
      label: `Category: ${formatFindingCategoryLabel(applied.category)}`,
    });
  }
  if (applied.severity) {
    activeChips.push({
      key: 'severity',
      label: `Severity: ${formatFindingSeverityLabel(applied.severity)}`,
    });
  }
  if (applied.source) {
    activeChips.push({
      key: 'source',
      label: `Scanner: ${formatFindingSourceLabel(applied.source)}`,
    });
  }
  if (applied.file_path) {
    activeChips.push({ key: 'file_path', label: `Path: ${applied.file_path}` });
  }
  if (applied.rule_id) {
    activeChips.push({ key: 'rule_id', label: `Rule: ${applied.rule_id}` });
  }

  return (
    <Card padding="md" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Filter className="h-4 w-4 text-cyan-300" aria-hidden="true" />
          <h2 className="text-xs font-semibold uppercase tracking-wider text-ink-muted">
            Server-Side Finding Filters
          </h2>
          {activeChips.length > 0 ? (
            <Badge variant="violet">{activeChips.length} active</Badge>
          ) : null}
        </div>

        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="sm:hidden"
            onClick={() => setMobileFiltersOpen((prev) => !prev)}
            aria-expanded={mobileFiltersOpen}
          >
            <span className="inline-flex items-center gap-1.5">
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              <span>{mobileFiltersOpen ? 'Hide Filters' : 'Filters'}</span>
            </span>
          </Button>

          <Button type="button" variant="ghost" size="sm" onClick={onReset}>
            <span className="inline-flex items-center gap-1.5">
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Reset Filters</span>
            </span>
          </Button>
        </div>
      </div>

      <form
        onSubmit={handleSubmit}
        className={`${mobileFiltersOpen ? 'block' : 'hidden sm:block'} space-y-3`}
      >
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-6">
          <div>
            <label
              htmlFor="finding-filter-category"
              className="mb-1 block text-[11px] font-medium text-ink-muted"
            >
              Category
            </label>
            <select
              id="finding-filter-category"
              value={draft.category}
              onChange={(event) =>
                onDraftChange({
                  ...draft,
                  category: event.target.value as FindingCategory | '',
                })
              }
              className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2 text-xs text-ink"
            >
              <option value="">All Categories</option>
              {FINDING_CATEGORIES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="finding-filter-severity"
              className="mb-1 block text-[11px] font-medium text-ink-muted"
            >
              Severity
            </label>
            <select
              id="finding-filter-severity"
              value={draft.severity}
              onChange={(event) =>
                onDraftChange({
                  ...draft,
                  severity: event.target.value as FindingSeverity | '',
                })
              }
              className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2 text-xs text-ink"
            >
              <option value="">All Severities</option>
              {FINDING_SEVERITIES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="finding-filter-source"
              className="mb-1 block text-[11px] font-medium text-ink-muted"
            >
              Scanner Source
            </label>
            <select
              id="finding-filter-source"
              value={draft.source}
              onChange={(event) =>
                onDraftChange({
                  ...draft,
                  source: event.target.value as FindingSource | '',
                })
              }
              className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2 text-xs text-ink"
            >
              <option value="">All Scanners</option>
              {FINDING_SOURCES.map((item) => (
                <option key={item.value} value={item.value}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="finding-filter-file-path"
              className="mb-1 block text-[11px] font-medium text-ink-muted"
            >
              File or Directory Path
            </label>
            <input
              id="finding-filter-file-path"
              type="text"
              maxLength={MAX_FINDING_FILE_PATH_LENGTH}
              value={draft.filePath}
              onChange={(event) => onDraftChange({ ...draft, filePath: event.target.value })}
              placeholder="e.g. src/itsdangerous"
              className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink placeholder:text-ink-subtle"
            />
          </div>

          <div>
            <label
              htmlFor="finding-filter-rule-id"
              className="mb-1 block text-[11px] font-medium text-ink-muted"
            >
              Exact Rule ID
            </label>
            <input
              id="finding-filter-rule-id"
              type="text"
              maxLength={MAX_FINDING_RULE_ID_LENGTH}
              value={draft.ruleId}
              onChange={(event) => onDraftChange({ ...draft, ruleId: event.target.value })}
              placeholder="e.g. QUAL_COMPLEXITY"
              className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2.5 font-mono text-xs text-ink placeholder:text-ink-subtle"
            />
          </div>

          <div className="flex items-end gap-2">
            <div className="min-w-0 flex-1">
              <label
                htmlFor="finding-filter-limit"
                className="mb-1 block text-[11px] font-medium text-ink-muted"
              >
                Per Page
              </label>
              <select
                id="finding-filter-limit"
                value={draft.limit}
                onChange={(event) =>
                  onDraftChange({
                    ...draft,
                    limit: Number.parseInt(event.target.value, 10) || 50,
                  })
                }
                className="h-8 w-full rounded-lg border border-border-strong bg-canvas px-2 font-mono text-xs text-ink"
              >
                {FINDINGS_PAGE_SIZE_OPTIONS.map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </div>

            <Button type="submit" variant="primary" size="sm" className="shrink-0">
              Apply Filters
            </Button>
          </div>
        </div>
      </form>

      {validationError ? (
        <p role="alert" className="text-xs text-rose-300">
          {validationError}
        </p>
      ) : null}

      {activeChips.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5 pt-1 text-xs">
          <span className="text-[11px] text-ink-subtle">Active filters:</span>
          {activeChips.map((chip) => (
            <button
              key={chip.key}
              type="button"
              onClick={() => onClearSingleFilter(chip.key)}
              className="inline-flex items-center gap-1 rounded-full border border-violet-500/40 bg-violet-500/15 px-2.5 py-0.5 font-mono text-[11px] text-violet-100 hover:bg-violet-500/25"
            >
              <span className="max-w-[240px] truncate">{chip.label}</span>
              <X className="h-3 w-3 shrink-0" aria-hidden="true" />
            </button>
          ))}
        </div>
      ) : null}
    </Card>
  );
}
