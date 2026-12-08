import { AlertTriangle, CheckCircle2, Info, ShieldAlert, ShieldCheck, XCircle } from 'lucide-react';
import { formatScannerStatusLabel } from '../../lib/findingsUtils';
import { formatCoveragePercent } from '../../lib/healthUtils';
import { formatNumber } from '../../lib/format';
import type { AnalysisCoverage, ScannerExecutionStatusItem } from '../../types/api';
import { Badge } from '../ui/Badge';
import { Card, CardHeader } from '../ui/Card';

export interface AnalysisCoverageCardProps {
  coverage: AnalysisCoverage;
  disclaimer: string;
}

function getScannerBadgeVariant(
  status: ScannerExecutionStatusItem['status'],
): 'success' | 'warning' | 'danger' | 'neutral' {
  switch (status) {
    case 'completed':
      return 'success';
    case 'partial':
    case 'disabled':
    case 'unavailable':
      return 'warning';
    case 'failed':
      return 'danger';
    default:
      return 'neutral';
  }
}

export function AnalysisCoverageCard({ coverage, disclaimer }: AnalysisCoverageCardProps) {
  const coveragePct = formatCoveragePercent(coverage);
  const ruffScanner = coverage.scanner_statuses.find((item) => item.scanner === 'ruff');
  const ruffIncomplete =
    Boolean(ruffScanner) &&
    ruffScanner !== undefined &&
    ruffScanner.status !== 'completed';

  return (
    <Card padding="md" className="space-y-3">
      <CardHeader
        title="Scan Coverage & Scanner Transparency"
        description="Static file scope, language support, and individual analyzer execution state"
        action={
          coverage.is_complete_coverage ? (
            <Badge variant="success">
              <ShieldCheck className="h-3 w-3" aria-hidden="true" />
              <span>Complete static coverage</span>
            </Badge>
          ) : (
            <Badge variant="warning">
              <AlertTriangle className="h-3 w-3" aria-hidden="true" />
              <span>Partial static coverage</span>
            </Badge>
          )
        }
      />

      <dl className="grid grid-cols-2 gap-2.5 rounded-lg border border-border-subtle bg-canvas/60 p-3 text-xs sm:grid-cols-4 lg:grid-cols-7">
        <div>
          <dt className="text-[11px] text-ink-subtle">Total Repo Files</dt>
          <dd className="mt-0.5 font-mono font-semibold text-ink">
            {formatNumber(coverage.total_repo_files)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-ink-subtle">Fully Analyzed</dt>
          <dd className="mt-0.5 font-mono font-semibold text-emerald-200">
            {formatNumber(coverage.fully_analyzed_files)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-ink-subtle">Partially Analyzed</dt>
          <dd className="mt-0.5 font-mono font-semibold text-amber-200">
            {formatNumber(coverage.partially_analyzed_files)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-ink-subtle">Unsupported Lang</dt>
          <dd className="mt-0.5 font-mono font-semibold text-ink-muted">
            {formatNumber(coverage.unsupported_language_files)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-ink-subtle">Skipped Files</dt>
          <dd className="mt-0.5 font-mono font-semibold text-ink-muted">
            {formatNumber(coverage.skipped_files)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-ink-subtle">Failed Files</dt>
          <dd className="mt-0.5 font-mono font-semibold text-rose-200">
            {formatNumber(coverage.failed_files)}
          </dd>
        </div>
        <div>
          <dt className="text-[11px] text-ink-subtle">Coverage Ratio</dt>
          <dd className="mt-0.5 font-mono font-semibold text-cyan-200">{coveragePct}</dd>
        </div>
      </dl>

      {ruffIncomplete ? (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/35 bg-amber-950/20 px-3 py-2 text-xs text-amber-100">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-300" aria-hidden="true" />
          <p>
            Ruff status is <span className="font-mono font-semibold">{ruffScanner?.status}</span>.
            Missing or partial Ruff execution means static coverage is incomplete and additional
            lint or security patterns may remain undetected.
          </p>
        </div>
      ) : null}

      {coverage.scanner_statuses.length > 0 ? (
        <div className="space-y-1.5">
          <p className="text-[11px] font-semibold uppercase tracking-wider text-ink-subtle">
            Scanner Execution Statuses ({coverage.scanner_statuses.length})
          </p>
          <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
            {coverage.scanner_statuses.map((scanner) => (
              <div
                key={scanner.scanner}
                className="rounded-lg border border-border-subtle bg-canvas/55 p-2.5 text-xs"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {scanner.status === 'completed' ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-300" aria-hidden="true" />
                    ) : scanner.status === 'failed' ? (
                      <XCircle className="h-3.5 w-3.5 text-rose-300" aria-hidden="true" />
                    ) : (
                      <AlertTriangle className="h-3.5 w-3.5 text-amber-300" aria-hidden="true" />
                    )}
                    <span className="font-mono font-semibold text-ink">{scanner.scanner}</span>
                    {scanner.version ? (
                      <span className="font-mono text-[11px] text-ink-subtle">
                        v{scanner.version}
                      </span>
                    ) : null}
                  </div>
                  <Badge variant={getScannerBadgeVariant(scanner.status)}>
                    {formatScannerStatusLabel(scanner.status)}
                  </Badge>
                </div>

                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-ink-muted">
                  <span>{formatNumber(scanner.files_scanned)} files scanned</span>
                  <span>{formatNumber(scanner.findings_count)} findings</span>
                  {scanner.truncated ? <span className="text-amber-300">truncated</span> : null}
                </div>

                {scanner.detail ? (
                  <p className="mt-1 break-words text-[11px] text-ink-subtle">{scanner.detail}</p>
                ) : null}
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {coverage.truncation_reasons.length > 0 ? (
        <div className="rounded-lg border border-amber-500/35 bg-amber-950/15 p-2.5 text-xs text-amber-100">
          <p className="font-semibold">Scanner Truncation Reasons</p>
          <ul className="mt-1 list-inside list-disc space-y-0.5 text-[11px] text-amber-200/90">
            {coverage.truncation_reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <div className="flex items-start gap-2 rounded-lg border border-border-subtle bg-surface/80 p-2.5 text-[11px] leading-relaxed text-ink-subtle">
        <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-cyan-300" aria-hidden="true" />
        <p>{disclaimer}</p>
      </div>
    </Card>
  );
}
