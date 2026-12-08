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

export interface RepositoryFileContentResponse {
  repository_id: string;
  file_path: string;
  language: string | null;
  size_bytes: number;
  line_count: number;
  sha256: string;
  content: string;
  truncated: boolean;
}

export interface SymbolArgumentItem {
  name: string;
  kind: string;
  annotation: string | null;
  has_default: boolean;
}

export interface CodeSymbolItem {
  file_path: string;
  kind: string;
  name: string;
  qualified_name: string;
  parent_symbol: string | null;
  start_line: number;
  end_line: number;
  arguments: SymbolArgumentItem[];
  decorators: string[];
  return_annotation: string | null;
  docstring: string | null;
  is_async: boolean;
}

export interface RepositorySymbolsResponse {
  repository_id: string;
  total: number;
  limit: number;
  offset: number;
  symbols: CodeSymbolItem[];
}

export interface RepositorySymbolsQueryParams {
  file_path?: string;
  kind?: string;
  name?: string;
  limit?: number;
  offset?: number;
}

export interface CodeImportItem {
  source_file: string;
  target_file: string | null;
  target_module: string;
  imported_names: string[];
  category: string;
  resolution_status: string;
  relative_level: number;
  line_number: number;
}

export interface RepositoryImportsResponse {
  repository_id: string;
  total: number;
  limit: number;
  offset: number;
  imports: CodeImportItem[];
}

export interface RepositoryImportsQueryParams {
  file_path?: string;
  category?: string;
  resolution_status?: string;
  limit?: number;
  offset?: number;
}

export interface ParseStatusResponse {
  repository_id: string;
  status: 'not_parsed' | 'completed' | 'failed' | string;
  parse_run_id: string | null;
  parsed_files_count: number;
  failed_files_count: number;
  skipped_files_count: number;
  unsupported_files_count: number;
  total_symbols: number;
  total_dependencies: number;
  circular_cycles_count: number;
  parsed_at: string | null;
  error_message: string | null;
}

export interface ParseRepositoryRequest {
  force_reparse?: boolean;
}

export interface ParsedFileSummary {
  file_path: string;
  language: string | null;
  parse_status: string;
  error_message: string | null;
  symbol_count: number;
  import_count: number;
}

export interface ParseRepositoryResponse {
  repository_id: string;
  parse_run_id: string;
  status: string;
  parsed_files_count: number;
  failed_files_count: number;
  skipped_files_count: number;
  unsupported_files_count: number;
  total_symbols: number;
  total_dependencies: number;
  circular_cycles_count: number;
  parsed_at: string;
  file_results: ParsedFileSummary[];
}

export interface IndexRepositoryRequest {
  force_rebuild?: boolean;
}

export interface IndexRepositoryResponse {
  repository_id: string;
  generation_id: string;
  parse_run_id: string | null;
  status: string;
  embedding_model: string;
  embedding_dimension: number;
  chunk_count: number;
  vector_count: number;
  indexed_at: string | null;
}

export interface IndexStatusResponse {
  repository_id: string;
  status: 'not_indexed' | 'building' | 'completed' | 'stale' | 'corrupt' | string;
  is_stale: boolean;
  active_generation_id: string | null;
  parse_run_id: string | null;
  embedding_model: string;
  embedding_dimension: number;
  chunk_count: number;
  vector_count: number;
  indexed_at: string | null;
}

export interface RunAnalysisRequest {
  force_reanalyze?: boolean;
  include_ruff?: boolean;
}

export interface SeverityCounts {
  critical: number;
  high: number;
  medium: number;
  low: number;
  info: number;
  total: number;
}

export interface CategoryCounts {
  architecture: number;
  quality: number;
  security: number;
  total: number;
}

export interface ScannerExecutionStatusItem {
  scanner: string;
  status: 'completed' | 'partial' | 'disabled' | 'unavailable' | 'failed' | 'skipped' | string;
  version: string | null;
  files_scanned: number;
  findings_count: number;
  truncated: boolean;
  detail: string | null;
}

export interface AnalysisCoverage {
  total_repo_files: number;
  fully_analyzed_files: number;
  partially_analyzed_files: number;
  unsupported_language_files: number;
  skipped_files: number;
  failed_files: number;
  coverage_ratio: number | null;
  is_complete_coverage: boolean;
  scanner_statuses: ScannerExecutionStatusItem[];
  truncated: boolean;
  truncation_reasons: string[];
}

export interface CategoryScoreDetail {
  category: 'architecture' | 'maintainability' | 'security' | string;
  score: number | null;
  weight: number;
  status: 'scored' | 'insufficient_evidence' | 'partial' | string;
  deduction_points: number;
  factors: string[];
  rationale: string;
}

export interface ScoreBreakdown {
  health_score: number | null;
  architecture_score: number | null;
  maintainability_score: number | null;
  security_score: number | null;
  is_complete_score: boolean;
  insufficient_evidence_reason: string | null;
  categories: CategoryScoreDetail[];
  methodology_summary: string;
}

export interface RunAnalysisResponse {
  repository_id: string;
  analysis_run_id: string;
  parse_run_id: string | null;
  status: 'pending' | 'running' | 'completed' | 'failed' | string;
  is_active: boolean;
  is_stale: boolean;
  repo_fingerprint: string;
  analyzer_version: string;
  scores: ScoreBreakdown;
  severity_counts: SeverityCounts;
  category_counts: CategoryCounts;
  coverage: AnalysisCoverage;
  circular_dependency_count: number;
  findings_truncated: boolean;
  analyzed_at: string | null;
  disclaimer: string;
}

export interface AnalysisSummaryResponse {
  repository_id: string;
  analysis_run_id: string;
  parse_run_id: string | null;
  status: 'pending' | 'running' | 'completed' | 'failed' | string;
  is_active: boolean;
  is_stale: boolean;
  repo_fingerprint: string;
  analyzer_version: string;
  config_fingerprint: string;
  tool_versions: Record<string, string | null>;
  scores: ScoreBreakdown;
  severity_counts: SeverityCounts;
  category_counts: CategoryCounts;
  coverage: AnalysisCoverage;
  graph_summary: Record<string, number>;
  findings_truncated: boolean;
  analyzed_at: string | null;
  disclaimer: string;
}

export interface SemanticSearchRequest {
  query: string;
  top_k?: number;
  file_path_prefix?: string | null;
  language?: string | null;
  symbol_type?: string | null;
}

export interface SemanticSearchResultItem {
  vector_id: number;
  score: number;
  file_path: string;
  language: string | null;
  symbol_name: string | null;
  symbol_type: string | null;
  start_line: number;
  end_line: number;
  snippet: string;
}

export interface SemanticSearchResponse {
  repository_id: string;
  generation_id: string;
  query: string;
  top_k: number;
  total_results: number;
  results: SemanticSearchResultItem[];
}

export type QaAnswerMode = 'ollama' | 'extractive' | 'insufficient_evidence';

export interface AskQuestionRequest {
  question: string;
  session_id?: string;
  top_k?: number | null;
  use_llm?: boolean;
  file_path_prefix?: string | null;
  language?: string | null;
  symbol_type?: string | null;
}

export interface QaCitationItem {
  evidence_id: string;
  vector_id: number;
  generation_id: string;
  file_path: string;
  language: string | null;
  symbol_name: string | null;
  symbol_type: string | null;
  start_line: number;
  end_line: number;
  score: number;
  snippet: string;
}

export interface AskQuestionResponse {
  repository_id: string;
  session_id: string;
  generation_id: string;
  turn_index: number;
  question: string;
  answer: string;
  answer_mode: QaAnswerMode;
  used_llm: boolean;
  model_name: string | null;
  fallback_reason: string | null;
  insufficient_evidence: boolean;
  max_relevance_score: number;
  citations: QaCitationItem[];
  created_at: string;
}

export interface QaSessionSummaryItem {
  session_id: string;
  repository_id: string;
  title: string | null;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface QaSessionListResponse {
  repository_id: string;
  total: number;
  limit: number;
  offset: number;
  sessions: QaSessionSummaryItem[];
}

export interface QaMessageItem {
  turn_index: number;
  role: 'user' | 'assistant';
  content: string;
  answer_mode: QaAnswerMode | null;
  used_llm: boolean;
  model_name: string | null;
  generation_id: string | null;
  citations: QaCitationItem[];
  created_at: string;
}

export interface QaSessionDetailResponse {
  session_id: string;
  repository_id: string;
  title: string | null;
  total_messages: number;
  limit: number;
  offset: number;
  messages: QaMessageItem[];
  created_at: string;
  updated_at: string;
}

export type ArchitectureGraphView = 'file' | 'package' | 'symbol';
export type ArchitectureGraphNodeType = 'package' | 'file' | 'symbol' | 'external_package';
export type ArchitectureGraphEdgeType =
  | 'internal_import'
  | 'external_import'
  | 'package_dependency'
  | 'contains_file'
  | 'contains_symbol';
export type ArchitectureGraphRelationshipKind = 'dependency' | 'containment' | 'aggregation';
export type ArchitectureGraphGroupKind = 'python_package' | 'directory_group';

export interface ArchitectureGraphQueryParams {
  view?: ArchitectureGraphView;
  focus_path?: string | null;
  include_external?: boolean;
  include_cycles_only?: boolean;
  max_nodes?: number;
  max_edges?: number;
}

export interface ArchitectureGraphPosition {
  x: number;
  y: number;
}

export interface ArchitectureGraphNodeData {
  file_path: string | null;
  package_name: string | null;
  group_kind: ArchitectureGraphGroupKind | null;
  language: string | null;
  symbol_kind: string | null;
  line_start: number | null;
  line_end: number | null;
  line_count: number | null;
  symbol_count: number;
  member_count: number | null;
  in_degree: number;
  out_degree: number;
  is_important: boolean;
  in_cycle: boolean;
  finding_counts: SeverityCounts | null;
}

export interface ArchitectureGraphNode {
  id: string;
  type: ArchitectureGraphNodeType;
  label: string;
  position: ArchitectureGraphPosition;
  data: ArchitectureGraphNodeData;
}

export interface ArchitectureGraphEdgeData {
  imported_modules: string[];
  line_numbers: number[];
  weight: number;
  is_cycle: boolean;
}

export interface ArchitectureGraphEdge {
  id: string;
  source: string;
  target: string;
  type: ArchitectureGraphEdgeType;
  relationship_kind: ArchitectureGraphRelationshipKind;
  animated: boolean;
  data: ArchitectureGraphEdgeData;
}

export interface ArchitectureGraphMetrics {
  full_node_count: number;
  full_edge_count: number;
  full_file_count: number;
  full_package_count: number;
  isolated_node_count: number;
  circular_dependency_count: number;
  scc_group_count: number;
  returned_node_count: number;
  returned_edge_count: number;
}

export type FindingSeverity = 'critical' | 'high' | 'medium' | 'low' | 'info';
export type FindingCategory = 'architecture' | 'quality' | 'security';
export type FindingSource = 'architecture' | 'ast_quality' | 'ast_security' | 'ruff';
export type FindingConfidence = 'high' | 'medium' | 'low';

export interface FindingEvidenceItem {
  snippet: string | null;
  redacted: boolean;
  context_tags: string[];
  metadata: Record<string, string | number | boolean>;
}

export interface AnalysisFindingItem {
  id: number;
  rule_id: string;
  source: FindingSource;
  category: FindingCategory;
  severity: FindingSeverity;
  confidence: FindingConfidence;
  file_path: string | null;
  line_start: number | null;
  line_end: number | null;
  symbol_name: string | null;
  title: string;
  description: string;
  remediation: string;
  evidence: FindingEvidenceItem;
}

export interface AnalysisFindingsQueryParams {
  category?: FindingCategory | null;
  severity?: FindingSeverity | null;
  source?: FindingSource | null;
  file_path?: string | null;
  rule_id?: string | null;
  limit?: number;
  offset?: number;
}

export interface AnalysisFindingsResponse {
  repository_id: string;
  analysis_run_id: string;
  is_stale: boolean;
  total: number;
  limit: number;
  offset: number;
  truncated: boolean;
  severity_counts: SeverityCounts;
  items: AnalysisFindingItem[];
  disclaimer: string;
}

export interface ArchitectureGraphResponse {
  repository_id: string;
  parse_run_id: string;
  analysis_run_id: string | null;
  view: ArchitectureGraphView;
  focus_path: string | null;
  nodes: ArchitectureGraphNode[];
  edges: ArchitectureGraphEdge[];
  cycles: string[][];
  scc_groups: string[][];
  cycles_truncated: boolean;
  metrics: ArchitectureGraphMetrics;
  truncated: boolean;
  truncation_reason: string | null;
  coverage: AnalysisCoverage;
  disclaimer: string;
}
