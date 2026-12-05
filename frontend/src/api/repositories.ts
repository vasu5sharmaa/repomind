import { apiRequest } from './client';
import type {
  AnalyzeRepositoryRequest,
  HealthResponse,
  RepositoryDetailResponse,
  RepositoryFilesQueryParams,
  RepositoryFilesResponse,
  RepositoryStructureResponse,
} from '../types/api';

const ANALYZE_TIMEOUT_MS = 120_000;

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
