import { apiRequest } from './client';
import type {
  AnalysisFindingsQueryParams,
  AnalysisFindingsResponse,
  AnalysisSummaryResponse,
  AnalyzeRepositoryRequest,
  ArchitectureGraphQueryParams,
  ArchitectureGraphResponse,
  CodeImportItem,
  CodeSymbolItem,
  HealthResponse,
  IndexRepositoryRequest,
  IndexRepositoryResponse,
  IndexStatusResponse,
  ParseRepositoryRequest,
  ParseRepositoryResponse,
  ParseStatusResponse,
  RepositoryDetailResponse,
  RepositoryFileContentResponse,
  RepositoryFileItem,
  RepositoryFilesQueryParams,
  RepositoryFilesResponse,
  RepositoryImportsQueryParams,
  RepositoryImportsResponse,
  RepositoryStructureResponse,
  RepositorySymbolsQueryParams,
  RepositorySymbolsResponse,
  RunAnalysisRequest,
  RunAnalysisResponse,
  AskQuestionRequest,
  AskQuestionResponse,
  QaSessionDetailResponse,
  QaSessionListResponse,
  SemanticSearchRequest,
  SemanticSearchResponse,
} from '../types/api';

const ANALYZE_TIMEOUT_MS = 120_000;
const PARSE_TIMEOUT_MS = 120_000;
const INDEX_TIMEOUT_MS = 180_000;
const STATIC_ANALYSIS_TIMEOUT_MS = 180_000;
const ARCHITECTURE_GRAPH_TIMEOUT_MS = 30_000;
const ANALYSIS_FINDINGS_TIMEOUT_MS = 30_000;
const SEARCH_TIMEOUT_MS = 30_000;
// Backend Ollama connect (1.5s) + read (30s) plus CPU FAISS embedding/retrieval
const QA_TIMEOUT_MS = 45_000;
const FILES_PAGE_LIMIT = 1000;
const SYMBOLS_IMPORTS_PAGE_LIMIT = 500;
const MAX_PAGINATION_PAGES = 20;

export function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiRequest<HealthResponse>('/health', { signal });
}

export function analyzeRepository(
  payload: AnalyzeRepositoryRequest,
  signal?: AbortSignal,
): Promise<RepositoryDetailResponse> {
  return apiRequest<RepositoryDetailResponse>('/repositories/analyze', {
    method: 'POST',
    body: payload,
    signal,
    timeoutMs: ANALYZE_TIMEOUT_MS,
  });
}

export function getRepository(
  repositoryId: string,
  signal?: AbortSignal,
): Promise<RepositoryDetailResponse> {
  return apiRequest<RepositoryDetailResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}`,
    { signal },
  );
}

export function getRepositoryFiles(
  repositoryId: string,
  params: RepositoryFilesQueryParams = {},
  signal?: AbortSignal,
): Promise<RepositoryFilesResponse> {
  const search = new URLSearchParams();
  if (params.language) {
    search.set('language', params.language);
  }
  if (params.path_prefix) {
    search.set('path_prefix', params.path_prefix);
  }
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }

  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<RepositoryFilesResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/files${suffix}`,
    { signal },
  );
}

export function getRepositoryStructure(
  repositoryId: string,
  signal?: AbortSignal,
): Promise<RepositoryStructureResponse> {
  return apiRequest<RepositoryStructureResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/structure`,
    { signal },
  );
}

export async function getAllRepositoryFiles(
  repositoryId: string,
  params: Omit<RepositoryFilesQueryParams, 'limit' | 'offset'> = {},
  signal?: AbortSignal,
): Promise<RepositoryFilesResponse> {
  const seenPaths = new Set<string>();
  const allFiles: RepositoryFileItem[] = [];
  let offset = 0;
  let expectedTotal = 0;

  for (let pageIndex = 0; pageIndex < MAX_PAGINATION_PAGES; pageIndex += 1) {
    const page = await getRepositoryFiles(
      repositoryId,
      { ...params, limit: FILES_PAGE_LIMIT, offset },
      signal,
    );
    expectedTotal = page.total;
    for (const file of page.files) {
      if (!seenPaths.has(file.path)) {
        seenPaths.add(file.path);
        allFiles.push(file);
      }
    }
    if (allFiles.length >= page.total || page.files.length === 0) {
      break;
    }
    offset += page.files.length;
  }

  return {
    repository_id: repositoryId,
    total: expectedTotal,
    limit: allFiles.length,
    offset: 0,
    files: allFiles,
  };
}

export function getRepositoryFileContent(
  repositoryId: string,
  filePath: string,
  signal?: AbortSignal,
): Promise<RepositoryFileContentResponse> {
  const search = new URLSearchParams({ path: filePath });
  return apiRequest<RepositoryFileContentResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/content?${search.toString()}`,
    { signal },
  );
}

export function getRepositorySymbols(
  repositoryId: string,
  params: RepositorySymbolsQueryParams = {},
  signal?: AbortSignal,
): Promise<RepositorySymbolsResponse> {
  const search = new URLSearchParams();
  if (params.file_path) {
    search.set('file_path', params.file_path);
  }
  if (params.kind) {
    search.set('kind', params.kind);
  }
  if (params.name) {
    search.set('name', params.name);
  }
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }

  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<RepositorySymbolsResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/symbols${suffix}`,
    { signal },
  );
}

export async function getAllRepositoryFileSymbols(
  repositoryId: string,
  filePath: string,
  signal?: AbortSignal,
): Promise<RepositorySymbolsResponse> {
  const allSymbols: CodeSymbolItem[] = [];
  let offset = 0;
  let expectedTotal = 0;

  for (let pageIndex = 0; pageIndex < MAX_PAGINATION_PAGES; pageIndex += 1) {
    const page = await getRepositorySymbols(
      repositoryId,
      { file_path: filePath, limit: SYMBOLS_IMPORTS_PAGE_LIMIT, offset },
      signal,
    );
    expectedTotal = page.total;
    allSymbols.push(...page.symbols);
    if (allSymbols.length >= page.total || page.symbols.length === 0) {
      break;
    }
    offset += page.symbols.length;
  }

  return {
    repository_id: repositoryId,
    total: expectedTotal,
    limit: allSymbols.length,
    offset: 0,
    symbols: allSymbols,
  };
}

export function getRepositoryImports(
  repositoryId: string,
  params: RepositoryImportsQueryParams = {},
  signal?: AbortSignal,
): Promise<RepositoryImportsResponse> {
  const search = new URLSearchParams();
  if (params.file_path) {
    search.set('file_path', params.file_path);
  }
  if (params.category) {
    search.set('category', params.category);
  }
  if (params.resolution_status) {
    search.set('resolution_status', params.resolution_status);
  }
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }

  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<RepositoryImportsResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/imports${suffix}`,
    { signal },
  );
}

export async function getAllRepositoryFileImports(
  repositoryId: string,
  filePath: string,
  signal?: AbortSignal,
): Promise<RepositoryImportsResponse> {
  const allImports: CodeImportItem[] = [];
  let offset = 0;
  let expectedTotal = 0;

  for (let pageIndex = 0; pageIndex < MAX_PAGINATION_PAGES; pageIndex += 1) {
    const page = await getRepositoryImports(
      repositoryId,
      { file_path: filePath, limit: SYMBOLS_IMPORTS_PAGE_LIMIT, offset },
      signal,
    );
    expectedTotal = page.total;
    allImports.push(...page.imports);
    if (allImports.length >= page.total || page.imports.length === 0) {
      break;
    }
    offset += page.imports.length;
  }

  return {
    repository_id: repositoryId,
    total: expectedTotal,
    limit: allImports.length,
    offset: 0,
    imports: allImports,
  };
}

export function getParseStatus(
  repositoryId: string,
  signal?: AbortSignal,
): Promise<ParseStatusResponse> {
  return apiRequest<ParseStatusResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/parse/status`,
    { signal },
  );
}

export function parseRepository(
  repositoryId: string,
  payload: ParseRepositoryRequest = {},
  signal?: AbortSignal,
): Promise<ParseRepositoryResponse> {
  return apiRequest<ParseRepositoryResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/parse`,
    {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: PARSE_TIMEOUT_MS,
    },
  );
}

export function getIndexStatus(
  repositoryId: string,
  signal?: AbortSignal,
): Promise<IndexStatusResponse> {
  return apiRequest<IndexStatusResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/index/status`,
    { signal },
  );
}

export function indexRepository(
  repositoryId: string,
  payload: IndexRepositoryRequest = {},
  signal?: AbortSignal,
): Promise<IndexRepositoryResponse> {
  return apiRequest<IndexRepositoryResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/index`,
    {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: INDEX_TIMEOUT_MS,
    },
  );
}

export function getAnalysisSummary(
  repositoryId: string,
  signal?: AbortSignal,
): Promise<AnalysisSummaryResponse> {
  return apiRequest<AnalysisSummaryResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/analysis/summary`,
    { signal },
  );
}

export function getAnalysisFindings(
  repositoryId: string,
  params: AnalysisFindingsQueryParams = {},
  signal?: AbortSignal,
): Promise<AnalysisFindingsResponse> {
  const search = new URLSearchParams();
  if (params.category) {
    search.set('category', params.category);
  }
  if (params.severity) {
    search.set('severity', params.severity);
  }
  if (params.source) {
    search.set('source', params.source);
  }
  if (params.file_path && params.file_path.trim()) {
    search.set('file_path', params.file_path.trim());
  }
  if (params.rule_id && params.rule_id.trim()) {
    search.set('rule_id', params.rule_id.trim());
  }
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }
  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<AnalysisFindingsResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/analysis/findings${suffix}`,
    {
      signal,
      timeoutMs: ANALYSIS_FINDINGS_TIMEOUT_MS,
    },
  );
}

export function runRepositoryAnalysis(
  repositoryId: string,
  payload: RunAnalysisRequest = {},
  signal?: AbortSignal,
): Promise<RunAnalysisResponse> {
  return apiRequest<RunAnalysisResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/analysis/run`,
    {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: STATIC_ANALYSIS_TIMEOUT_MS,
    },
  );
}

export function searchRepository(
  repositoryId: string,
  payload: SemanticSearchRequest,
  signal?: AbortSignal,
): Promise<SemanticSearchResponse> {
  return apiRequest<SemanticSearchResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/search`,
    {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: SEARCH_TIMEOUT_MS,
    },
  );
}

export function askRepositoryQuestion(
  repositoryId: string,
  payload: AskQuestionRequest,
  signal?: AbortSignal,
): Promise<AskQuestionResponse> {
  return apiRequest<AskQuestionResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/qa`,
    {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: QA_TIMEOUT_MS,
    },
  );
}

export function getQaSessions(
  repositoryId: string,
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<QaSessionListResponse> {
  const search = new URLSearchParams();
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }
  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<QaSessionListResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/qa/sessions${suffix}`,
    { signal },
  );
}

export function getQaSessionDetail(
  repositoryId: string,
  sessionId: string,
  params: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<QaSessionDetailResponse> {
  const search = new URLSearchParams();
  if (params.limit !== undefined) {
    search.set('limit', String(params.limit));
  }
  if (params.offset !== undefined) {
    search.set('offset', String(params.offset));
  }
  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<QaSessionDetailResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/qa/sessions/${encodeURIComponent(sessionId)}${suffix}`,
    { signal },
  );
}

export function getArchitectureGraph(
  repositoryId: string,
  params: ArchitectureGraphQueryParams = {},
  signal?: AbortSignal,
): Promise<ArchitectureGraphResponse> {
  const search = new URLSearchParams();
  if (params.view) {
    search.set('view', params.view);
  }
  if (params.focus_path && params.focus_path.trim()) {
    search.set('focus_path', params.focus_path.trim());
  }
  if (params.include_external !== undefined) {
    search.set('include_external', String(params.include_external));
  }
  if (params.include_cycles_only !== undefined) {
    search.set('include_cycles_only', String(params.include_cycles_only));
  }
  if (params.max_nodes !== undefined) {
    search.set('max_nodes', String(params.max_nodes));
  }
  if (params.max_edges !== undefined) {
    search.set('max_edges', String(params.max_edges));
  }

  const query = search.toString();
  const suffix = query ? `?${query}` : '';
  return apiRequest<ArchitectureGraphResponse>(
    `/repositories/${encodeURIComponent(repositoryId)}/architecture/graph${suffix}`,
    {
      signal,
      timeoutMs: ARCHITECTURE_GRAPH_TIMEOUT_MS,
    },
  );
}
