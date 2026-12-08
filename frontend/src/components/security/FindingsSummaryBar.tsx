import { formatFindingSeverityLabel } from '../../lib/findingsUtils';
import { formatNumber } from '../../lib/format';
import type { AnalysisSummaryResponse, FindingCategory } from '../../types/api';

export interface FindingsSummaryBarProps {
  summary: AnalysisSummaryResponse;
  activeCategory: FindingCategory | '';
  onSelectCategory: (category: FindingCategory | '') => void;
}

export function FindingsSummaryBar({
  summary,
  activeCategory,
  onSelectCategory,
}: FindingsSummaryBarProps) {
  const { severity_counts: sev, category_counts: cat } = summary;

  const severityTiles = [
    {
      key: 'critical',
      label: formatFindingSeverityLabel('critical'),
      count: sev.critical,
      tone: 'border-rose-500/45 bg-rose-950/25 text-rose-200',
    },
    {
      key: 'high',
      label: formatFindingSeverityLabel('high'),
      count: sev.high,
      tone: 'border-orange-500/40 bg-orange-950/20 text-orange-200',
    },
    {
      key: 'medium',
      label: formatFindingSeverityLabel('medium'),
      count: sev.medium,
      tone: 'border-amber-500/40 bg-amber-950/20 text-amber-200',
    },
    {
      key: 'low',
      label: formatFindingSeverityLabel('low'),
      count: sev.low,
      tone: 'border-cyan-500/35 bg-cyan-950/20 text-cyan-200',
    },
    {
      key: 'info',
      label: formatFindingSeverityLabel('info'),
      count: sev.info,
      tone: 'border-border-subtle bg-canvas/60 text-ink-muted',
    },
    {
      key: 'total',
      label: 'Global Total',
      count: sev.total,
      tone: 'border-violet-500/40 bg-violet-950/25 text-violet-100',
    },
  ];

  const categoryTabs: Array<{ value: FindingCategory | ''; label: string; count: number }> = [
    { value: '', label: 'All Findings', count: cat.total },
    { value: 'security', label: 'Security', count: cat.security },
    { value: 'quality', label: 'Code Quality', count: cat.quality },
    { value: 'architecture', label: 'Architecture', count: cat.architecture },
  ];

  return (
    <div className="space-y-4">
      {/* Global Severity Summary (unfiltered active run totals) */}
      <section aria-label="Global severity summary">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-ink-subtle">
            Global Active Run Totals
          </span>
          <span className="font-mono text-[11px] text-ink-subtle">
            run {summary.analysis_run_id.slice(0, 8)} · analyzer {summary.analyzer_version}
          </span>
        </div>

        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
          {severityTiles.map((tile) => (
            <div
              key={tile.key}
              className={`rounded-xl border px-3.5 py-2.5 ${tile.tone}`}
            >
              <p className="text-[11px] font-medium uppercase tracking-wide">{tile.label}</p>
              <p className="mt-1 font-mono text-xl font-semibold text-ink">
                {formatNumber(tile.count)}
              </p>
            </div>
          ))}
        </div>
      </section>

      {/* Category Navigation Tabs */}
      <nav aria-label="Finding categories" className="flex flex-wrap gap-2">
        {categoryTabs.map((tab) => {
          const isSelected = activeCategory === tab.value;
          return (
            <button
              key={tab.label}
              type="button"
              aria-pressed={isSelected}
              onClick={() => onSelectCategory(tab.value)}
              className={`inline-flex items-center gap-2 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors ${
                isSelected
                  ? 'border-violet-500/60 bg-violet-600/25 text-white'
                  : 'border-border-subtle bg-surface/80 text-ink-muted hover:border-border-strong hover:text-ink'
              }`}
            >
              <span>{tab.label}</span>
              <span className="rounded bg-canvas/80 px-1.5 py-0.5 font-mono text-[11px] text-ink">
                {formatNumber(tab.count)}
              </span>
            </button>
          );
        })}
      </nav>
    </div>
  );
}
