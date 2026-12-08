import type {
  AnalysisCoverage,
  CategoryScoreDetail,
  ScoreBreakdown,
} from '../types/api';

export interface ScorePresentation {
  label: string;
  badgeVariant: 'success' | 'cyan' | 'warning' | 'danger' | 'neutral';
  strokeColor: string;
  barClass: string;
}

export function formatScoreValue(score: number | null | undefined): string {
  if (typeof score !== 'number' || !Number.isFinite(score)) {
    return 'Unavailable';
  }
  return score.toFixed(1);
}

export function getScorePresentation(score: number | null | undefined): ScorePresentation {
  if (typeof score !== 'number' || !Number.isFinite(score)) {
    return {
      label: 'Insufficient Evidence',
      badgeVariant: 'warning',
      strokeColor: '#64748b',
      barClass: 'bg-slate-600',
    };
  }
  if (score >= 85) {
    return {
      label: 'Strong Indicator',
      badgeVariant: 'success',
      strokeColor: '#34d399',
      barClass: 'bg-emerald-400',
    };
  }
  if (score >= 65) {
    return {
      label: 'Moderate Indicator',
      badgeVariant: 'cyan',
      strokeColor: '#22d3ee',
      barClass: 'bg-cyan-400',
    };
  }
  if (score >= 40) {
    return {
      label: 'Needs Review',
      badgeVariant: 'warning',
      strokeColor: '#fbbf24',
      barClass: 'bg-amber-400',
    };
  }
  return {
    label: 'Elevated Findings',
    badgeVariant: 'danger',
    strokeColor: '#fb7185',
    barClass: 'bg-rose-400',
  };
}

export function formatScoreCategoryTitle(category: CategoryScoreDetail['category']): string {
  switch (category) {
    case 'architecture':
      return 'Architecture';
    case 'maintainability':
      return 'Maintainability';
    case 'security':
      return 'Security';
    default:
      return category;
  }
}

export function formatCategoryScoreStatus(status: CategoryScoreDetail['status']): string {
  switch (status) {
    case 'scored':
      return 'Scored';
    case 'insufficient_evidence':
      return 'Insufficient Evidence';
    case 'partial':
      return 'Partial';
    default:
      return status;
  }
}

export function formatWeightPercent(weight: number): string {
  if (!Number.isFinite(weight)) {
    return '0%';
  }
  return `${Math.round(weight * 100)}%`;
}

export function formatCoveragePercent(coverage: AnalysisCoverage): string {
  if (
    typeof coverage.coverage_ratio !== 'number' ||
    !Number.isFinite(coverage.coverage_ratio)
  ) {
    return 'Unavailable';
  }
  return `${(coverage.coverage_ratio * 100).toFixed(1)}%`;
}

export function readGraphSummaryMetric(
  graphSummary: Record<string, number> | undefined,
  key: string,
): number | null {
  if (!graphSummary || !(key in graphSummary)) {
    return null;
  }
  const value = graphSummary[key];
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function getOrderedCategoryDetails(scores: ScoreBreakdown): CategoryScoreDetail[] {
  const byCat = new Map<string, CategoryScoreDetail>();
  for (const item of scores.categories) {
    byCat.set(item.category, item);
  }
  const ordered: CategoryScoreDetail[] = [];
  for (const key of ['security', 'maintainability', 'architecture'] as const) {
    const found = byCat.get(key);
    if (found) {
      ordered.push(found);
      byCat.delete(key);
    }
  }
  for (const extra of byCat.values()) {
    ordered.push(extra);
  }
  return ordered;
}
