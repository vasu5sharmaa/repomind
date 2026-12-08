import {
  AlertTriangle,
  ArrowUpRight,
  BarChart3,
  BookOpen,
  Info,
  Network,
  ShieldCheck,
} from 'lucide-react';
import { Link } from 'react-router-dom';
import {
  formatCategoryScoreStatus,
  formatCoveragePercent,
  formatScoreCategoryTitle,
  formatScoreValue,
  formatWeightPercent,
  getOrderedCategoryDetails,
  getScorePresentation,
  readGraphSummaryMetric,
} from '../../lib/healthUtils';
import { formatNumber, formatTimestamp } from '../../lib/format';
import type { AnalysisSummaryResponse } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Card, CardHeader } from '../ui/Card';
import { HealthScoreGauge } from './HealthScoreGauge';

export interface HealthAnalyticsPanelProps {
  repositoryId: string;
  summary: AnalysisSummaryResponse;
}

export function HealthAnalyticsPanel({ repositoryId, summary }: HealthAnalyticsPanelProps) {
  const { scores, severity_counts: sev, category_counts: cat, coverage, graph_summary } = summary;
  const orderedCategories = getOrderedCategoryDetails(scores);
  const overallTone = getScorePresentation(scores.health_score);
  const coveragePct = formatCoveragePercent(coverage);

  const severityRows = [
    { key: 'critical', label: 'Critical', count: sev.critical, barClass: 'bg-rose-500' },
    { key: 'high', label: 'High', count: sev.high, barClass: 'bg-orange-400' },
    { key: 'medium', label: 'Medium', count: sev.medium, barClass: 'bg-amber-400' },
    { key: 'low', label: 'Low', count: sev.low, barClass: 'bg-cyan-400' },
    { key: 'info', label: 'Informational', count: sev.info, barClass: 'bg-slate-400' },
  ];
  const maxSeverityCount = Math.max(1, ...severityRows.map((row) => row.count));

  const categoryDistRows = [
    {
      key: 'security',
      label: 'Security (→ Security Score)',
      count: cat.security,
      barClass: 'bg-rose-400',
    },
    {
      key: 'quality',
      label: 'Code Quality (→ Maintainability Score)',
      count: cat.quality,
      barClass: 'bg-amber-400',
    },
    {
      key: 'architecture',
      label: 'Architecture (→ Architecture Score)',
      count: cat.architecture,
      barClass: 'bg-violet-400',
    },
  ];
  const maxCategoryCount = Math.max(1, ...categoryDistRows.map((row) => row.count));

  const graphStats: Array<{ key: string; label: string }> = [
    { key: 'file_count', label: 'Repository Files' },
    { key: 'python_module_count', label: 'Python Modules' },
    { key: 'verified_package_count', label: 'Verified Packages' },
    { key: 'directory_group_count', label: 'Directory Groups' },
    { key: 'full_node_count', label: 'Graph Nodes' },
    { key: 'full_edge_count', label: 'Graph Edges' },
    { key: 'internal_dependency_count', label: 'Internal Dependencies' },
    { key: 'external_package_count', label: 'External Packages' },
    { key: 'isolated_file_count', label: 'Isolated Files' },
    { key: 'circular_dependency_count', label: 'Circular Dependencies' },
    { key: 'scc_group_count', label: 'SCC Groups' },
  ];

  const hasGraphSummary = graphStats.some(
    (item) => readGraphSummaryMetric(graph_summary, item.key) !== null,
  );

  return (
    <div className="space-y-4">
      {/* A. Overall Health Score & Completeness */}
      <Card className="space-y-4">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex flex-col items-start gap-4 sm:flex-row sm:items-center">
            <HealthScoreGauge score={scores.health_score} label="Overall Repository Health Score" />

            <div className="min-w-0 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold text-ink">
                  Overall Repository Health Score
                </h2>
                <Badge variant={overallTone.badgeVariant}>{overallTone.label}</Badge>
                <Badge variant={scores.is_complete_score ? 'success' : 'warning'}>
                  {scores.is_complete_score ? 'Complete Score' : 'Incomplete Score'}
                </Badge>
                <Badge variant={summary.is_stale ? 'warning' : 'cyan'}>
                  {summary.is_stale ? 'Stale Analysis' : 'Current Analysis'}
                </Badge>
              </div>

              <p className="text-xs text-ink-muted">
                {scores.health_score !== null ? (
                  <>
                    Weighted heuristic score{' '}
                    <span className="font-mono font-semibold text-ink">
                      {formatScoreValue(scores.health_score)} / 100
                    </span>{' '}
                    for run{' '}
                    <span className="font-mono text-ink">
                      {summary.analysis_run_id.slice(0, 8)}
                    </span>
                  </>
                ) : (
                  <>
                    Overall numeric health score is{' '}
                    <span className="font-semibold text-amber-200">Unavailable</span> (missing or
                    blocked category evidence is never coerced to zero or renormalized).
                  </>
                )}
              </p>

              <p className="font-mono text-[11px] text-ink-subtle">
                Analyzer v{summary.analyzer_version}
                {summary.analyzed_at ? ` · Analyzed ${formatTimestamp(summary.analyzed_at)}` : ''}
                {` · File coverage ${coveragePct}`}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 lg:shrink-0">
            <Badge variant={coverage.is_complete_coverage ? 'success' : 'warning'}>
              {coverage.is_complete_coverage ? 'Complete Coverage' : 'Partial Coverage'}
            </Badge>
          </div>
        </div>

        {scores.insufficient_evidence_reason ? (
          <div
            role="status"
            className="flex items-start gap-2 rounded-lg border border-amber-500/40 bg-amber-950/20 px-3 py-2 text-xs text-amber-100"
          >
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
            <p className="break-words">
              <span className="font-semibold">Score Completeness Note:</span>{' '}
              {scores.insufficient_evidence_reason}
            </p>
          </div>
        ) : null}

        <div className="flex items-start gap-2 rounded-lg border border-border-subtle bg-canvas/60 px-3 py-2 text-[11px] text-ink-muted">
          <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
          <p>
            Score completeness and repository coverage are tracked independently. A numeric score
            does not imply full repository coverage across unsupported languages, nor does a high
            heuristic score guarantee secure or defect-free code.
          </p>
        </div>
      </Card>

      {/* B. Category Scores (Security, Maintainability, Architecture) */}
      <section aria-label="Category health scores" className="space-y-2.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
            Category Score Breakdown (Non-Renormalized Weights)
          </h3>
          <span className="font-mono text-[11px] text-ink-subtle">
            Security 40% · Maintainability 35% · Architecture 25%
          </span>
        </div>

        <div className="grid grid-cols-1 gap-3 lg:grid-cols-3">
          {orderedCategories.map((catDetail) => {
            const catTone = getScorePresentation(catDetail.score);
            const hasScore =
              typeof catDetail.score === 'number' && Number.isFinite(catDetail.score);
            const pctWidth = hasScore
              ? Math.max(0, Math.min(100, catDetail.score as number))
              : 0;

            return (
              <Card key={catDetail.category} padding="md" className="flex flex-col space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <h4 className="text-sm font-semibold text-ink">
                        {formatScoreCategoryTitle(catDetail.category)}
                      </h4>
                      <Badge variant="neutral">Weight {formatWeightPercent(catDetail.weight)}</Badge>
                    </div>
                    <p className="mt-1 text-[11px] text-ink-subtle">
                      Status: {formatCategoryScoreStatus(catDetail.status)}
                    </p>
                  </div>

                  <div className="text-right">
                    {hasScore ? (
                      <p className="font-mono text-lg font-bold text-ink">
                        {formatScoreValue(catDetail.score)}
                        <span className="text-xs font-normal text-ink-subtle"> / 100</span>
                      </p>
                    ) : (
                      <Badge variant="warning">Insufficient Evidence</Badge>
                    )}
                    <p className="mt-0.5 font-mono text-[11px] text-ink-subtle">
                      -{catDetail.deduction_points.toFixed(1)} pts
                    </p>
                  </div>
                </div>

                {/* Accessible progress bar */}
                <div className="space-y-1">
                  <div
                    role="progressbar"
                    aria-label={`${formatScoreCategoryTitle(catDetail.category)} score`}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={hasScore ? Math.round(pctWidth) : undefined}
                    aria-valuetext={
                      hasScore
                        ? `${formatScoreValue(catDetail.score)} out of 100`
                        : 'Insufficient Evidence'
                    }
                    className="h-2.5 w-full overflow-hidden rounded-full bg-canvas"
                  >
                    {hasScore ? (
                      <div
                        className={`h-full rounded-full ${catTone.barClass}`}
                        style={{ width: `${pctWidth}%` }}
                      />
                    ) : null}
                  </div>
                </div>

                <p className="break-words text-xs leading-relaxed text-ink-muted">
                  {catDetail.rationale}
                </p>

                {catDetail.factors.length > 0 ? (
                  <div className="space-y-1 border-t border-border-subtle pt-2">
                    <p className="text-[11px] font-medium text-ink-subtle">
                      Backend Rule Factors ({catDetail.factors.length})
                    </p>
                    <ul className="max-h-36 space-y-1 overflow-y-auto pr-1 text-[11px] text-ink-muted">
                      {catDetail.factors.map((factor, idx) => (
                        <li
                          key={`${catDetail.category}-factor-${idx}`}
                          className="break-words rounded border border-border-subtle bg-canvas/55 px-2 py-1 font-mono"
                        >
                          {factor}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </Card>
            );
          })}
        </div>
      </section>

      {/* D. Findings Distribution Charts */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card padding="md" className="space-y-3">
          <CardHeader
            title="Findings Distribution by Severity"
            description="Global active analysis counts paired with visual bar proportions"
            action={<BarChart3 className="h-4 w-4 text-cyan-300" aria-hidden="true" />}
          />

          <div
            role="img"
            aria-label={`Severity distribution across ${sev.total} findings: Critical ${sev.critical}, High ${sev.high}, Medium ${sev.medium}, Low ${sev.low}, Informational ${sev.info}`}
            className="space-y-2.5"
          >
            {severityRows.map((row) => {
              const widthPct = row.count === 0 ? 0 : Math.max(4, (row.count / maxSeverityCount) * 100);
              return (
                <div key={row.key} className="space-y-1 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-ink-muted">{row.label}</span>
                    <span className="font-mono font-semibold text-ink">
                      {formatNumber(row.count)}
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-canvas">
                    {row.count > 0 ? (
                      <div
                        className={`h-full rounded-full ${row.barClass}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
          <p className="font-mono text-[11px] text-ink-subtle">
            Total Active Findings: {formatNumber(sev.total)}
          </p>
        </Card>

        <Card padding="md" className="space-y-3">
          <CardHeader
            title="Findings Distribution by Category"
            description="Finding categories vs. weighted health score categories (point-in-time snapshot)"
            action={<BarChart3 className="h-4 w-4 text-violet-300" aria-hidden="true" />}
          />

          <div
            role="img"
            aria-label={`Category finding distribution across ${cat.total} findings: Security ${cat.security}, Code Quality ${cat.quality}, Architecture ${cat.architecture}`}
            className="space-y-2.5"
          >
            {categoryDistRows.map((row) => {
              const widthPct = row.count === 0 ? 0 : Math.max(4, (row.count / maxCategoryCount) * 100);
              return (
                <div key={row.key} className="space-y-1 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-ink-muted">{row.label}</span>
                    <span className="font-mono font-semibold text-ink">
                      {formatNumber(row.count)}
                    </span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-canvas">
                    {row.count > 0 ? (
                      <div
                        className={`h-full rounded-full ${row.barClass}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    ) : null}
                  </div>
                </div>
              );
            })}
          </div>
          <p className="text-[11px] text-ink-subtle">
            Note: <span className="font-mono text-ink">quality</span> findings feed the{' '}
            <span className="font-semibold text-ink">Maintainability</span> score; historical trend
            lines are intentionally omitted unless historical run comparisons exist.
          </p>
        </Card>
      </div>

      {/* C. Score Methodology & E. Architecture Summary */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card padding="md" className="space-y-3">
          <CardHeader
            title="Scoring Methodology & Guardrails"
            description="Exact M6 deterministic scoring rules and limitations"
            action={<BookOpen className="h-4 w-4 text-emerald-300" aria-hidden="true" />}
          />

          <p className="break-words rounded-lg border border-border-subtle bg-canvas/65 p-3 text-xs leading-relaxed text-ink-muted">
            {scores.methodology_summary}
          </p>

          <ul className="space-y-1.5 text-xs text-ink-muted">
            <li>
              <span className="font-semibold text-ink">Deduplication:</span> Equivalent AST and Ruff
              findings at the same rule family and line are scored once at maximum weight rather
              than double-penalized.
            </li>
            <li>
              <span className="font-semibold text-ink">No weight renormalization:</span> When a
              category lacks complete scanner evidence, its score stays{' '}
              <span className="font-mono text-ink">null</span> and remaining weights are never
              inflated to 100%.
            </li>
          </ul>
        </Card>

        <Card padding="md" className="space-y-3">
          <CardHeader
            title="Architecture Summary Metrics"
            description="Structural graph telemetry recorded during this analysis run"
            action={
              <Link
                to={`/repos/${encodeURIComponent(repositoryId)}/architecture`}
                className="inline-flex items-center gap-1 rounded-lg border border-border-strong bg-elevated px-2.5 py-1 text-xs font-medium text-ink transition-colors hover:bg-slate-800"
              >
                <Network className="h-3.5 w-3.5 text-cyan-300" aria-hidden="true" />
                <span>Open Graph</span>
                <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
              </Link>
            }
          />

          {hasGraphSummary ? (
            <>
              <dl className="grid grid-cols-2 gap-2.5 rounded-lg border border-border-subtle bg-canvas/60 p-3 text-xs sm:grid-cols-3">
                {graphStats.map((stat) => {
                  const val = readGraphSummaryMetric(graph_summary, stat.key);
                  if (val === null) {
                    return null;
                  }
                  return (
                    <div key={stat.key}>
                      <dt className="text-[11px] text-ink-subtle">{stat.label}</dt>
                      <dd className="mt-0.5 font-mono font-semibold text-ink">
                        {formatNumber(val)}
                      </dd>
                    </div>
                  );
                })}
              </dl>
              <div className="flex items-start gap-2 text-[11px] text-ink-subtle">
                <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
                <span>
                  Isolated files report modules with zero internal/external import edges in the
                  dependency graph and are not treated as dead code.
                </span>
              </div>
            </>
          ) : (
            <p className="rounded-lg border border-dashed border-border-subtle bg-canvas/50 p-3 text-xs text-ink-muted">
              No architecture summary metrics were recorded on this analysis payload.
            </p>
          )}
        </Card>
      </div>
    </div>
  );
}
