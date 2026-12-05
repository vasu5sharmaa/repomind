export interface HealthResponse {
  status: 'ok' | string;
  service: string;
  version: string;
  environment: string;
  python_version: string;
  timestamp: string;
}

export interface AnalyzeRepositoryRequest {
  url: string;
  branch?: string | null;
  force_refresh?: boolean;
}

export interface LanguageStats {
  file_count: number;
  size_bytes: number;
  line_count: number;
  percentage: number;
}

export interface RepositoryDetailResponse {
  id: string;
  url: string;
  owner: string;
  name: string;
  default_branch: string | null;
  description: string | null;
  status: string;
  error_message: string | null;
  total_files: number;
  total_size_bytes: number;
  total_lines: number;
  excluded_files_count: number;
  excluded_reasons: Record<string, number>;
  languages: Record<string, LanguageStats>;
  important_files: string[];
  created_at: string;
  updated_at: string;
}

export interface RepositoryFileItem {
  path: string;
  name: string;
  extension: string;
  language: string | null;
  size_bytes: number;
  line_count: number;
  is_important: boolean;
  sha256: string;
}

export interface RepositoryFilesResponse {
  repository_id: string;
  total: number;
  limit: number;
  offset: number;
  files: RepositoryFileItem[];
}

export interface RepositoryFilesQueryParams {
  language?: string;
  path_prefix?: string;
  limit?: number;
  offset?: number;
}

export interface DirectoryNode {
  name: string;
  path: string;
  type: 'directory' | 'file' | string;
  language?: string | null;
  size_bytes?: number;
  line_count?: number;
  is_important?: boolean;
  children?: DirectoryNode[];
}

export interface RepositoryStructureResponse {
  repository_id: string;
  name: string;
  total_files: number;
  total_size_bytes: number;
  structure: DirectoryNode | Record<string, unknown>;
}

export interface ValidationErrorDetailItem {
  type?: string;
  loc?: Array<string | number>;
  msg?: string;
}

export interface ApiErrorPayload {
  detail?: string | ValidationErrorDetailItem[];
  error_code?: string;
}
