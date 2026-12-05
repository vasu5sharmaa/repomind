import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiClientError } from '../api/client';
import {
  analyzeRepository,
  getAllRepositoryFileImports,
  getAllRepositoryFileSymbols,
  getAllRepositoryFiles,
  getAnalysisSummary,
  getHealth,
  getIndexStatus,
  getParseStatus,
  getRepository,
  getRepositoryFileContent,
  getRepositoryFiles,
  getRepositoryStructure,
  indexRepository,
  parseRepository,
  runRepositoryAnalysis,
} from '../api/repositories';
import type {
  AnalysisSummaryResponse,
  AnalyzeRepositoryRequest,
  IndexRepositoryRequest,
  IndexRepositoryResponse,
  ParseRepositoryRequest,
  ParseRepositoryResponse,
  RepositoryDetailResponse,
  RepositoryFilesQueryParams,
  RunAnalysisRequest,
  RunAnalysisResponse,
} from '../types/api';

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
};

function shouldRetryApiQuery(failureCount: number, error: Error): boolean {
  if (error instanceof ApiClientError) {
    if (error.status >= 400 && error.status < 500) {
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
    },
  });
}
