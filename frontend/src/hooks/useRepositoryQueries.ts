import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef } from 'react';
import { ApiClientError } from '../api/client';
import {
  analyzeRepository,
  askRepositoryQuestion,
  getAllRepositoryFileImports,
  getAllRepositoryFileSymbols,
  getAllRepositoryFiles,
  getAnalysisFindings,
  getAnalysisSummary,
  getArchitectureGraph,
  getHealth,
  getIndexStatus,
  getParseStatus,
  getQaSessionDetail,
  getQaSessions,
  getRepository,
  getRepositoryFileContent,
  getRepositoryFiles,
  getRepositoryStructure,
  indexRepository,
  parseRepository,
  runRepositoryAnalysis,
  searchRepository,
} from '../api/repositories';
import type {
  AnalysisFindingsQueryParams,
  AnalysisFindingsResponse,
  AnalysisSummaryResponse,
  AnalyzeRepositoryRequest,
  ArchitectureGraphQueryParams,
  ArchitectureGraphResponse,
  ArchitectureGraphView,
  AskQuestionRequest,
  AskQuestionResponse,
  FindingCategory,
  FindingSeverity,
  FindingSource,
  IndexRepositoryRequest,
  IndexRepositoryResponse,
  ParseRepositoryRequest,
  ParseRepositoryResponse,
  QaSessionDetailResponse,
  RepositoryDetailResponse,
  RepositoryFilesQueryParams,
  RunAnalysisRequest,
  RunAnalysisResponse,
  SemanticSearchRequest,
  SemanticSearchResponse,
} from '../types/api';

export interface NormalizedSemanticSearchParams {
  query: string;
  top_k: number;
  file_path_prefix: string | null;
  language: string | null;
  symbol_type: string | null;
}

export function normalizeSemanticSearchParams(
  payload: SemanticSearchRequest,
): NormalizedSemanticSearchParams {
  const cleanOptional = (value?: string | null): string | null => {
    const trimmed = typeof value === 'string' ? value.trim() : '';
    return trimmed ? trimmed : null;
  };
  const topK =
    typeof payload.top_k === 'number' && Number.isFinite(payload.top_k)
      ? Math.min(50, Math.max(1, Math.trunc(payload.top_k)))
      : 10;

  return {
    query: payload.query.trim(),
    top_k: topK,
    file_path_prefix: cleanOptional(payload.file_path_prefix),
    language: cleanOptional(payload.language),
    symbol_type: cleanOptional(payload.symbol_type),
  };
}

export interface NormalizedArchitectureGraphParams {
  view: ArchitectureGraphView;
  focus_path: string | null;
  include_external: boolean;
  include_cycles_only: boolean;
  max_nodes: number;
  max_edges: number;
}

export function normalizeArchitectureGraphParams(
  params: ArchitectureGraphQueryParams = {},
): NormalizedArchitectureGraphParams {
  const view: ArchitectureGraphView =
    params.view === 'package' || params.view === 'symbol' ? params.view : 'file';
  const trimmedFocus = typeof params.focus_path === 'string' ? params.focus_path.trim() : '';
  const maxNodes =
    typeof params.max_nodes === 'number' && Number.isFinite(params.max_nodes)
      ? Math.min(1000, Math.max(1, Math.trunc(params.max_nodes)))
      : 120;
  const maxEdges =
    typeof params.max_edges === 'number' && Number.isFinite(params.max_edges)
      ? Math.min(3000, Math.max(1, Math.trunc(params.max_edges)))
      : 350;

  return {
    view,
    focus_path: trimmedFocus ? trimmedFocus : null,
    include_external: Boolean(params.include_external),
    include_cycles_only: Boolean(params.include_cycles_only),
    max_nodes: maxNodes,
    max_edges: maxEdges,
  };
}

export interface NormalizedFindingsQueryParams {
  category: FindingCategory | null;
  severity: FindingSeverity | null;
  source: FindingSource | null;
  file_path: string | null;
  rule_id: string | null;
  limit: number;
  offset: number;
}

export function normalizeFindingsQueryParams(
  params: AnalysisFindingsQueryParams = {},
): NormalizedFindingsQueryParams {
  const category =
    params.category === 'security' ||
    params.category === 'quality' ||
    params.category === 'architecture'
      ? params.category
      : null;
  const severity =
    params.severity === 'critical' ||
    params.severity === 'high' ||
    params.severity === 'medium' ||
    params.severity === 'low' ||
    params.severity === 'info'
      ? params.severity
      : null;
  const source =
    params.source === 'architecture' ||
    params.source === 'ast_quality' ||
    params.source === 'ast_security' ||
    params.source === 'ruff'
      ? params.source
      : null;
  const trimmedPath = typeof params.file_path === 'string' ? params.file_path.trim() : '';
  const trimmedRule = typeof params.rule_id === 'string' ? params.rule_id.trim() : '';
  const limit =
    typeof params.limit === 'number' && Number.isFinite(params.limit)
      ? Math.min(200, Math.max(1, Math.trunc(params.limit)))
      : 50;
  const offset =
    typeof params.offset === 'number' && Number.isFinite(params.offset)
      ? Math.max(0, Math.trunc(params.offset))
      : 0;

  return {
    category,
    severity,
    source,
    file_path: trimmedPath ? trimmedPath : null,
    rule_id: trimmedRule ? trimmedRule : null,
    limit,
    offset,
  };
}

export const repositoryQueryKeys = {
  all: ['repositories'] as const,
  health: ['health'] as const,
  detail: (repositoryId: string) => ['repositories', 'detail', repositoryId] as const,
  files: (repositoryId: string, params?: RepositoryFilesQueryParams) =>
    ['repositories', 'files', repositoryId, params ?? {}] as const,
  allFiles: (repositoryId: string) =>
    ['repositories', 'files', 'all', repositoryId] as const,
  structure: (repositoryId: string) =>
    ['repositories', 'structure', repositoryId] as const,
  content: (repositoryId: string, filePath: string) =>
    ['repositories', 'content', repositoryId, filePath] as const,
  symbols: (repositoryId: string, filePath: string) =>
    ['repositories', 'symbols', repositoryId, filePath] as const,
  imports: (repositoryId: string, filePath: string) =>
    ['repositories', 'imports', repositoryId, filePath] as const,
  parseStatus: (repositoryId: string) =>
    ['repositories', 'parse-status', repositoryId] as const,
  indexStatus: (repositoryId: string) =>
    ['repositories', 'index-status', repositoryId] as const,
  analysisSummary: (repositoryId: string) =>
    ['repositories', 'analysis-summary', repositoryId] as const,
  analysisFindings: (
    repositoryId: string,
    params: NormalizedFindingsQueryParams,
    analysisRunId?: string | null,
  ) =>
    [
      'repositories',
      'analysis-findings',
      repositoryId,
      analysisRunId ?? null,
      {
        category: params.category,
        severity: params.severity,
        source: params.source,
        file_path: params.file_path,
        rule_id: params.rule_id,
        limit: params.limit,
        offset: params.offset,
      },
    ] as const,
  architectureGraph: (repositoryId: string, params: NormalizedArchitectureGraphParams) =>
    [
      'repositories',
      'architecture-graph',
      repositoryId,
      {
        view: params.view,
        focus_path: params.focus_path,
        include_external: params.include_external,
        include_cycles_only: params.include_cycles_only,
        max_nodes: params.max_nodes,
        max_edges: params.max_edges,
      },
    ] as const,
  search: (repositoryId: string, params: NormalizedSemanticSearchParams) =>
    [
      'repositories',
      'search',
      repositoryId,
      {
        query: params.query,
        top_k: params.top_k,
        file_path_prefix: params.file_path_prefix,
        language: params.language,
        symbol_type: params.symbol_type,
      },
    ] as const,
  qaSessions: (repositoryId: string) =>
    ['repositories', 'qa', repositoryId, 'sessions'] as const,
  qaSession: (repositoryId: string, sessionId: string) =>
    ['repositories', 'qa', repositoryId, 'session', sessionId] as const,
};

function shouldRetryApiQuery(failureCount: number, error: Error): boolean {
  if (error instanceof ApiClientError) {
    if (error.status >= 400 && error.status < 500) {
      return false;
    }
    if (error.isTimeout || error.errorCode === 'request_aborted') {
      return false;
    }
  }
  return failureCount < 1;
}

export function useHealthQuery() {
  return useQuery({
    queryKey: repositoryQueryKeys.health,
    queryFn: ({ signal }) => getHealth(signal),
    staleTime: 30_000,
    refetchInterval: 60_000,
    retry: 1,
  });
}

export function useRepositoryQuery(repositoryId?: string) {
  return useQuery({
    queryKey: repositoryQueryKeys.detail(repositoryId ?? ''),
    queryFn: ({ signal }) => getRepository(repositoryId as string, signal),
    enabled: Boolean(repositoryId),
    retry: shouldRetryApiQuery,
  });
}

export function useRepositoryFilesQuery(
  repositoryId?: string,
  params: RepositoryFilesQueryParams = { limit: 25, offset: 0 },
) {
  return useQuery({
    queryKey: repositoryQueryKeys.files(repositoryId ?? '', params),
    queryFn: ({ signal }) => getRepositoryFiles(repositoryId as string, params, signal),
    enabled: Boolean(repositoryId),
    retry: shouldRetryApiQuery,
  });
}

export function useRepositoryStructureQuery(repositoryId?: string) {
  return useQuery({
    queryKey: repositoryQueryKeys.structure(repositoryId ?? ''),
    queryFn: ({ signal }) => getRepositoryStructure(repositoryId as string, signal),
    enabled: Boolean(repositoryId),
    retry: shouldRetryApiQuery,
  });
}

export function useAllRepositoryFilesQuery(repositoryId?: string) {
  return useQuery({
    queryKey: repositoryQueryKeys.allFiles(repositoryId ?? ''),
    queryFn: ({ signal }) => getAllRepositoryFiles(repositoryId as string, {}, signal),
    enabled: Boolean(repositoryId),
    staleTime: 60_000,
    retry: shouldRetryApiQuery,
  });
}

export function useRepositoryFileContentQuery(
  repositoryId?: string,
  filePath?: string | null,
) {
  return useQuery({
    queryKey: repositoryQueryKeys.content(repositoryId ?? '', filePath ?? ''),
    queryFn: ({ signal }) =>
      getRepositoryFileContent(repositoryId as string, filePath as string, signal),
    enabled: Boolean(repositoryId && filePath),
    staleTime: 60_000,
    gcTime: 2 * 60_000,
    retry: shouldRetryApiQuery,
  });
}

export function useRepositoryFileSymbolsQuery(
  repositoryId?: string,
  filePath?: string | null,
) {
  return useQuery({
    queryKey: repositoryQueryKeys.symbols(repositoryId ?? '', filePath ?? ''),
    queryFn: ({ signal }) =>
      getAllRepositoryFileSymbols(repositoryId as string, filePath as string, signal),
    enabled: Boolean(repositoryId && filePath),
    staleTime: 60_000,
    retry: shouldRetryApiQuery,
  });
}

export function useRepositoryFileImportsQuery(
  repositoryId?: string,
  filePath?: string | null,
) {
  return useQuery({
    queryKey: repositoryQueryKeys.imports(repositoryId ?? '', filePath ?? ''),
    queryFn: ({ signal }) =>
      getAllRepositoryFileImports(repositoryId as string, filePath as string, signal),
    enabled: Boolean(repositoryId && filePath),
    staleTime: 60_000,
    retry: shouldRetryApiQuery,
  });
}

export function useParseStatusQuery(repositoryId?: string, enabled = true) {
  return useQuery({
    queryKey: repositoryQueryKeys.parseStatus(repositoryId ?? ''),
    queryFn: ({ signal }) => getParseStatus(repositoryId as string, signal),
    enabled: Boolean(repositoryId && enabled),
    staleTime: 30_000,
    retry: shouldRetryApiQuery,
  });
}

export function useIndexStatusQuery(repositoryId?: string, enabled = true) {
  return useQuery({
    queryKey: repositoryQueryKeys.indexStatus(repositoryId ?? ''),
    queryFn: ({ signal }) => getIndexStatus(repositoryId as string, signal),
    enabled: Boolean(repositoryId && enabled),
    staleTime: 15_000,
    refetchInterval: (query) =>
      query.state.data?.status === 'building' ? 2500 : false,
    retry: shouldRetryApiQuery,
  });
}

export function useAnalysisSummaryQuery(repositoryId?: string, enabled = true) {
  return useQuery<AnalysisSummaryResponse, ApiClientError>({
    queryKey: repositoryQueryKeys.analysisSummary(repositoryId ?? ''),
    queryFn: ({ signal }) => getAnalysisSummary(repositoryId as string, signal),
    enabled: Boolean(repositoryId && enabled),
    staleTime: 30_000,
    retry: shouldRetryApiQuery,
  });
}

export function useAnalyzeRepositoryMutation() {
  const queryClient = useQueryClient();

  return useMutation<RepositoryDetailResponse, ApiClientError, AnalyzeRepositoryRequest>({
    retry: false,
    mutationFn: (payload) => analyzeRepository(payload),
    onSuccess: (repository) => {
      queryClient.setQueryData(
        repositoryQueryKeys.detail(repository.id),
        repository,
      );
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'files', repository.id],
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.allFiles(repository.id),
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.structure(repository.id),
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'content', repository.id],
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'symbols', repository.id],
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'imports', repository.id],
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.parseStatus(repository.id),
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.indexStatus(repository.id),
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.analysisSummary(repository.id),
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'architecture-graph', repository.id],
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'analysis-findings', repository.id],
      });
      queryClient.removeQueries({
        queryKey: ['repositories', 'search', repository.id],
      });
      queryClient.removeQueries({
        queryKey: ['repositories', 'qa', repository.id],
      });
    },
  });
}

export function useParseRepositoryMutation(repositoryId: string) {
  const queryClient = useQueryClient();

  return useMutation<ParseRepositoryResponse, ApiClientError, ParseRepositoryRequest>({
    retry: false,
    mutationFn: (payload) => parseRepository(repositoryId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.parseStatus(repositoryId),
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'symbols', repositoryId],
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'imports', repositoryId],
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.indexStatus(repositoryId),
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.analysisSummary(repositoryId),
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'architecture-graph', repositoryId],
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'analysis-findings', repositoryId],
      });
      queryClient.removeQueries({
        queryKey: ['repositories', 'search', repositoryId],
      });
    },
  });
}

export function useIndexRepositoryMutation(repositoryId: string) {
  const queryClient = useQueryClient();

  return useMutation<IndexRepositoryResponse, ApiClientError, IndexRepositoryRequest>({
    retry: false,
    mutationFn: (payload) => indexRepository(repositoryId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.indexStatus(repositoryId),
      });
      queryClient.removeQueries({
        queryKey: ['repositories', 'search', repositoryId],
      });
    },
  });
}

export function useRunAnalysisMutation(repositoryId: string) {
  const queryClient = useQueryClient();

  return useMutation<RunAnalysisResponse, ApiClientError, RunAnalysisRequest>({
    retry: false,
    mutationFn: (payload) => runRepositoryAnalysis(repositoryId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.analysisSummary(repositoryId),
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'architecture-graph', repositoryId],
      });
      void queryClient.invalidateQueries({
        queryKey: ['repositories', 'analysis-findings', repositoryId],
      });
    },
  });
}

export function useSemanticSearchMutation(repositoryId: string) {
  const queryClient = useQueryClient();
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, [repositoryId]);

  return useMutation<SemanticSearchResponse, ApiClientError, SemanticSearchRequest>({
    mutationKey: ['repositories', 'search-mutation', repositoryId],
    retry: false,
    mutationFn: (payload) => {
      abortControllerRef.current?.abort();
      const controller = new AbortController();
      abortControllerRef.current = controller;
      return searchRepository(
        repositoryId,
        normalizeSemanticSearchParams(payload),
        controller.signal,
      );
    },
    onSuccess: (data, variables) => {
      const normalized = normalizeSemanticSearchParams(variables);
      queryClient.setQueryData(
        repositoryQueryKeys.search(repositoryId, normalized),
        data,
      );
    },
  });
}

export const QA_SESSIONS_PAGE_SIZE = 20;
export const QA_MESSAGES_PAGE_SIZE = 50;

export function useQaSessionsInfiniteQuery(repositoryId?: string, enabled = true) {
  return useInfiniteQuery({
    queryKey: repositoryQueryKeys.qaSessions(repositoryId ?? ''),
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      getQaSessions(
        repositoryId as string,
        { limit: QA_SESSIONS_PAGE_SIZE, offset: pageParam },
        signal,
      ),
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, page) => sum + page.sessions.length, 0);
      if (loaded >= lastPage.total || lastPage.sessions.length === 0) {
        return undefined;
      }
      return loaded;
    },
    enabled: Boolean(repositoryId && enabled),
    staleTime: 30_000,
    retry: shouldRetryApiQuery,
  });
}

export function normalizeQaQuestionRequest(payload: AskQuestionRequest): AskQuestionRequest {
  const cleanOptional = (value?: string | null): string | null => {
    const trimmed = typeof value === 'string' ? value.trim() : '';
    return trimmed ? trimmed : null;
  };
  const topK =
    typeof payload.top_k === 'number' && Number.isFinite(payload.top_k)
      ? Math.min(20, Math.max(1, Math.trunc(payload.top_k)))
      : undefined;

  const cleanSessionId = typeof payload.session_id === 'string' ? payload.session_id.trim() : '';
  const requestBody: AskQuestionRequest = {
    question: payload.question.trim(),
    use_llm: payload.use_llm ?? true,
    file_path_prefix: cleanOptional(payload.file_path_prefix),
    language: cleanOptional(payload.language),
    symbol_type: cleanOptional(payload.symbol_type),
  };

  if (cleanSessionId) {
    requestBody.session_id = cleanSessionId;
  }
  if (topK !== undefined) {
    requestBody.top_k = topK;
  }
  return requestBody;
}

export function useRepositoryQaMutation(repositoryId: string) {
  const queryClient = useQueryClient();
  const abortControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, [repositoryId]);

  const abortActiveRequest = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
  };

  const mutation = useMutation<AskQuestionResponse, ApiClientError, AskQuestionRequest>({
    mutationKey: ['repositories', 'qa-mutation', repositoryId],
    retry: false,
    mutationFn: (payload) => {
      abortControllerRef.current?.abort();
      const controller = new AbortController();
      abortControllerRef.current = controller;
      return askRepositoryQuestion(
        repositoryId,
        normalizeQaQuestionRequest(payload),
        controller.signal,
      );
    },
    onSuccess: (data) => {
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.qaSessions(repositoryId),
      });
      void queryClient.invalidateQueries({
        queryKey: repositoryQueryKeys.qaSession(repositoryId, data.session_id),
      });
    },
  });

  return {
    ...mutation,
    abortActiveRequest,
  };
}

export function useFetchQaSessionPage(repositoryId: string) {
  const queryClient = useQueryClient();

  return async (
    sessionId: string,
    params: { limit?: number; offset?: number } = {},
  ): Promise<QaSessionDetailResponse> => {
    const limit = params.limit ?? QA_MESSAGES_PAGE_SIZE;
    const offset = params.offset ?? 0;
    return queryClient.fetchQuery({
      queryKey: [...repositoryQueryKeys.qaSession(repositoryId, sessionId), { limit, offset }],
      queryFn: ({ signal }) =>
        getQaSessionDetail(repositoryId, sessionId, { limit, offset }, signal),
      staleTime: 0,
      retry: shouldRetryApiQuery,
    });
  };
}

export function useReconcileQaSession(repositoryId: string) {
  const fetchPage = useFetchQaSessionPage(repositoryId);

  return async (sessionId: string): Promise<QaSessionDetailResponse> => {
    return fetchPage(sessionId, { limit: 200, offset: 0 });
  };
}

export function useArchitectureGraphQuery(
  repositoryId: string | undefined,
  params: ArchitectureGraphQueryParams,
  enabled = true,
) {
  const normalized = normalizeArchitectureGraphParams(params);
  const symbolRequiresFocus = normalized.view === 'symbol' && !normalized.focus_path;

  return useQuery<ArchitectureGraphResponse, ApiClientError>({
    queryKey: repositoryQueryKeys.architectureGraph(repositoryId ?? '', normalized),
    queryFn: ({ signal }) =>
      getArchitectureGraph(repositoryId as string, normalized, signal),
    enabled: Boolean(repositoryId && enabled && !symbolRequiresFocus),
    staleTime: 30_000,
    retry: shouldRetryApiQuery,
  });
}

export function useAnalysisFindingsQuery(
  repositoryId: string | undefined,
  params: AnalysisFindingsQueryParams,
  options: { enabled?: boolean; analysisRunId?: string | null } = {},
) {
  const normalized = normalizeFindingsQueryParams(params);
  const enabled = options.enabled ?? true;
  const analysisRunId = options.analysisRunId ?? null;

  return useQuery<AnalysisFindingsResponse, ApiClientError>({
    queryKey: repositoryQueryKeys.analysisFindings(
      repositoryId ?? '',
      normalized,
      analysisRunId,
    ),
    queryFn: ({ signal }) =>
      getAnalysisFindings(repositoryId as string, normalized, signal),
    enabled: Boolean(repositoryId && enabled),
    staleTime: 30_000,
    retry: shouldRetryApiQuery,
  });
}
