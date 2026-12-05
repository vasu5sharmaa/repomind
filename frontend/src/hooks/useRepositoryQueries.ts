import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiClientError } from '../api/client';
import {
  analyzeRepository,
  getHealth,
  getRepository,
  getRepositoryFiles,
  getRepositoryStructure,
} from '../api/repositories';
import type {
  AnalyzeRepositoryRequest,
  RepositoryDetailResponse,
  RepositoryFilesQueryParams,
} from '../types/api';

export const repositoryQueryKeys = {
  all: ['repositories'] as const,
  health: ['health'] as const,
  detail: (repositoryId: string) => ['repositories', 'detail', repositoryId] as const,
  files: (repositoryId: string, params?: RepositoryFilesQueryParams) =>
    ['repositories', 'files', repositoryId, params ?? {}] as const,
  structure: (repositoryId: string) =>
    ['repositories', 'structure', repositoryId] as const,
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

export function useAnalyzeRepositoryMutation() {
  const queryClient = useQueryClient();

  return useMutation<RepositoryDetailResponse, ApiClientError, AnalyzeRepositoryRequest>({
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
        queryKey: repositoryQueryKeys.structure(repository.id),
      });
    },
  });
}
