import { isValidRepoRelativeFocusPath } from './architectureUtils';
import { buildExplorerTarget } from './searchUtils';
import type {
  AnalysisFindingItem,
  FindingCategory,
  FindingConfidence,
  FindingSeverity,
  FindingSource,
  ScannerExecutionStatusItem,
} from '../types/api';

export const DEFAULT_FINDINGS_LIMIT = 50;
export const MIN_FINDINGS_LIMIT = 1;
export const MAX_FINDINGS_LIMIT = 200;
export const FINDINGS_PAGE_SIZE_OPTIONS: ReadonlyArray<number> = [25, 50, 100, 200];
export const MAX_FINDING_FILE_PATH_LENGTH = 1024;
export const MAX_FINDING_RULE_ID_LENGTH = 64;

export const FINDING_CATEGORIES: ReadonlyArray<{ value: FindingCategory; label: string }> = [
  { value: 'security', label: 'Security' },
  { value: 'quality', label: 'Code Quality' },
  { value: 'architecture', label: 'Architecture' },
];

export const FINDING_SEVERITIES: ReadonlyArray<{ value: FindingSeverity; label: string }> = [
  { value: 'critical', label: 'Critical' },
  { value: 'high', label: 'High' },
  { value: 'medium', label: 'Medium' },
  { value: 'low', label: 'Low' },
  { value: 'info', label: 'Informational' },
];

export const FINDING_SOURCES: ReadonlyArray<{ value: FindingSource; label: string }> = [
  { value: 'ast_security', label: 'AST Security' },
  { value: 'ast_quality', label: 'AST Quality' },
  { value: 'ruff', label: 'Ruff Linter' },
  { value: 'architecture', label: 'Architecture Analyzer' },
];

export interface FindingsFilterDraft {
  category: FindingCategory | '';
  severity: FindingSeverity | '';
  source: FindingSource | '';
  filePath: string;
  ruleId: string;
  limit: number;
}

export function validateFindingsFilters(draft: FindingsFilterDraft):
  | {
      valid: true;
      filters: {
        category: FindingCategory | null;
        severity: FindingSeverity | null;
        source: FindingSource | null;
        file_path: string | null;
        rule_id: string | null;
        limit: number;
      };
    }
  | { valid: false; error: string } {
  const trimmedFilePath = draft.filePath.trim();
  if (trimmedFilePath.length > MAX_FINDING_FILE_PATH_LENGTH) {
    return {
      valid: false,
      error: `File path filter must not exceed ${MAX_FINDING_FILE_PATH_LENGTH} characters.`,
    };
  }
  if (!isValidRepoRelativeFocusPath(trimmedFilePath)) {
    return {
      valid: false,
      error: 'File path filter must be repository-relative (no leading /, \\, drive prefix, or ..).',
    };
  }

  const trimmedRuleId = draft.ruleId.trim();
  if (trimmedRuleId.length > MAX_FINDING_RULE_ID_LENGTH) {
    return {
      valid: false,
      error: `Rule ID filter must not exceed ${MAX_FINDING_RULE_ID_LENGTH} characters.`,
    };
  }
  if (trimmedRuleId && /\s/.test(trimmedRuleId)) {
    return {
      valid: false,
      error: 'Rule ID filter must not contain whitespace (e.g. QUAL_COMPLEXITY or SEC_EVAL_EXEC).',
    };
  }

  const boundedLimit =
    Number.isSafeInteger(draft.limit) &&
    draft.limit >= MIN_FINDINGS_LIMIT &&
    draft.limit <= MAX_FINDINGS_LIMIT
      ? draft.limit
      : DEFAULT_FINDINGS_LIMIT;

  return {
    valid: true,
    filters: {
      category: draft.category ? draft.category : null,
      severity: draft.severity ? draft.severity : null,
      source: draft.source ? draft.source : null,
      file_path: trimmedFilePath ? trimmedFilePath : null,
      rule_id: trimmedRuleId ? trimmedRuleId : null,
      limit: boundedLimit,
    },
  };
}

/**
 * Only generate Explorer links when findings belong to a fresh run and carry a clean repo-relative file path.
 * Stale findings may point to outdated line numbers after repository edits.
 */
export function buildFindingExplorerTarget(
  repositoryId: string,
  finding: AnalysisFindingItem,
  isStaleAnalysis: boolean,
): string | null {
  if (isStaleAnalysis) {
    return null;
  }
  const rawPath = finding.file_path?.trim();
  if (!rawPath || !isValidRepoRelativeFocusPath(rawPath)) {
    return null;
  }
  if (
    typeof finding.line_start === 'number' &&
    Number.isFinite(finding.line_start) &&
    finding.line_start >= 1
  ) {
    return buildExplorerTarget(repositoryId, rawPath, finding.line_start);
  }
  const params = new URLSearchParams({ file: rawPath });
  return `/repos/${encodeURIComponent(repositoryId)}/explorer?${params.toString()}`;
}

export function formatFindingSeverityLabel(severity: FindingSeverity | string): string {
  switch (severity) {
    case 'critical':
      return 'Critical';
    case 'high':
      return 'High';
    case 'medium':
      return 'Medium';
    case 'low':
      return 'Low';
    case 'info':
      return 'Info';
    default:
      return severity;
  }
}

export function formatFindingCategoryLabel(category: FindingCategory | string): string {
  switch (category) {
    case 'security':
      return 'Security';
    case 'quality':
      return 'Code Quality';
    case 'architecture':
      return 'Architecture';
    default:
      return category;
  }
}

export function formatFindingSourceLabel(source: FindingSource | string): string {
  switch (source) {
    case 'ast_security':
      return 'AST Security';
    case 'ast_quality':
      return 'AST Quality';
    case 'ruff':
      return 'Ruff';
    case 'architecture':
      return 'Architecture';
    default:
      return source;
  }
}

export function formatConfidenceLabel(confidence: FindingConfidence | string): string {
  switch (confidence) {
    case 'high':
      return 'High confidence';
    case 'medium':
      return 'Medium confidence';
    case 'low':
      return 'Low confidence';
    default:
      return `${confidence} confidence`;
  }
}

export function formatScannerStatusLabel(status: ScannerExecutionStatusItem['status']): string {
  switch (status) {
    case 'completed':
      return 'Completed';
    case 'partial':
      return 'Partial';
    case 'disabled':
      return 'Disabled';
    case 'unavailable':
      return 'Unavailable';
    case 'failed':
      return 'Failed';
    case 'skipped':
      return 'Skipped';
    default:
      return status;
  }
}

export function formatFindingsRange(
  total: number,
  offset: number,
  itemCount: number,
): string {
  if (total === 0 || itemCount === 0) {
    return 'Showing 0 of 0';
  }
  const start = offset + 1;
  const end = Math.min(total, offset + itemCount);
  return `Showing ${start}–${end} of ${total}`;
}
