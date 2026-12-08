import type { NormalizedSemanticSearchParams } from '../hooks/useRepositoryQueries';
import type { SemanticSearchResultItem } from '../types/api';

export const MAX_SEARCH_QUERY_LENGTH = 1000;
export const MAX_SEARCH_PATH_PREFIX_LENGTH = 512;
export const MIN_SEARCH_TOP_K = 1;
export const MAX_SEARCH_TOP_K = 50;

// Exact CodeChunk.symbol_type values emitted by backend/app/embeddings/chunker.py
export const CHUNKER_SYMBOL_TYPE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: 'function', label: 'function' },
  { value: 'async_function', label: 'async_function' },
  { value: 'class', label: 'class' },
  { value: 'method', label: 'method' },
  { value: 'async_method', label: 'async_method' },
  { value: 'module_header', label: 'module_header' },
  { value: 'file_window', label: 'file_window' },
];

export interface SearchDraftState {
  query: string;
  topKInput: string;
  filePathPrefix: string;
  language: string;
  symbolType: string;
}

export function validateSearchDraft(
  draft: SearchDraftState,
): { valid: true; params: NormalizedSemanticSearchParams } | { valid: false; error: string } {
  const trimmedQuery = draft.query.trim();
  if (!trimmedQuery) {
    return { valid: false, error: 'Enter a non-empty natural-language or code search query.' };
  }
  if (trimmedQuery.length > MAX_SEARCH_QUERY_LENGTH) {
    return {
      valid: false,
      error: `Search query must not exceed ${MAX_SEARCH_QUERY_LENGTH} characters (currently ${trimmedQuery.length}).`,
    };
  }

  const trimmedTopK = draft.topKInput.trim();
  if (!/^\d+$/.test(trimmedTopK)) {
    return {
      valid: false,
      error: `Top-k must be an integer between ${MIN_SEARCH_TOP_K} and ${MAX_SEARCH_TOP_K}.`,
    };
  }
  const parsedTopK = Number.parseInt(trimmedTopK, 10);
  if (!Number.isSafeInteger(parsedTopK) || parsedTopK < MIN_SEARCH_TOP_K || parsedTopK > MAX_SEARCH_TOP_K) {
    return {
      valid: false,
      error: `Top-k must be between ${MIN_SEARCH_TOP_K} and ${MAX_SEARCH_TOP_K}.`,
    };
  }

  const trimmedPrefix = draft.filePathPrefix.trim();
  if (trimmedPrefix.length > MAX_SEARCH_PATH_PREFIX_LENGTH) {
    return {
      valid: false,
      error: `File path prefix must not exceed ${MAX_SEARCH_PATH_PREFIX_LENGTH} characters.`,
    };
  }
  if (
    trimmedPrefix &&
    (trimmedPrefix.includes('..') ||
      trimmedPrefix.includes('\\') ||
      trimmedPrefix.startsWith('/'))
  ) {
    return {
      valid: false,
      error: 'File path prefix must be a clean repository-relative path (no leading /, \\, or ..).',
    };
  }

  const trimmedLanguage = draft.language.trim();
  if (trimmedLanguage.length > 64) {
    return { valid: false, error: 'Language filter must not exceed 64 characters.' };
  }

  const trimmedSymbolType = draft.symbolType.trim();
  if (trimmedSymbolType.length > 64) {
    return { valid: false, error: 'Symbol type filter must not exceed 64 characters.' };
  }

  return {
    valid: true,
    params: {
      query: trimmedQuery,
      top_k: parsedTopK,
      file_path_prefix: trimmedPrefix ? trimmedPrefix : null,
      language: trimmedLanguage ? trimmedLanguage : null,
      symbol_type: trimmedSymbolType ? trimmedSymbolType : null,
    },
  };
}

export function buildExplorerTarget(
  repositoryId: string,
  filePath: string,
  startLine: number,
): string {
  const params = new URLSearchParams();
  params.set('file', filePath);
  if (Number.isSafeInteger(startLine) && startLine >= 1) {
    params.set('line', String(startLine));
  }
  return `/repos/${encodeURIComponent(repositoryId)}/explorer?${params.toString()}`;
}

export function formatSearchCitation(item: SemanticSearchResultItem): string {
  const linePart =
    item.end_line > item.start_line
      ? `L${item.start_line}-L${item.end_line}`
      : `L${item.start_line}`;
  return item.symbol_name
    ? `${item.file_path}:${linePart} (${item.symbol_name})`
    : `${item.file_path}:${linePart}`;
}
