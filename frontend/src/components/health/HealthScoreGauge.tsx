import { formatScoreValue, getScorePresentation } from '../../lib/healthUtils';

export interface HealthScoreGaugeProps {
  score: number | null | undefined;
  compact?: boolean;
  label?: string;
}

export function HealthScoreGauge({
  score,
  compact = false,
  label = 'Repository Health Score',
}: HealthScoreGaugeProps) {
  const hasNumeric = typeof score === 'number' && Number.isFinite(score);
  const clamped = hasNumeric ? Math.max(0, Math.min(100, score)) : 0;
  const presentation = getScorePresentation(score);

  const size = compact ? 92 : 124;
  const radius = compact ? 37 : 50;
  const strokeWidth = compact ? 8 : 10;
  const circumference = 2 * Math.PI * radius;
  const offset = hasNumeric ? circumference * (1 - clamped / 100) : circumference;

  const accessibleText = hasNumeric
    ? `${label}: ${formatScoreValue(score)} out of 100 (${presentation.label})`
    : `${label}: Unavailable — Insufficient Evidence`;

  return (
    <div className="inline-flex flex-col items-center justify-center">
      <div
        className="relative inline-flex items-center justify-center"
        style={{ width: size, height: size }}
      >
        <svg
          width={size}
          height={size}
          viewBox={`0 0 ${size} ${size}`}
          role="img"
          aria-label={accessibleText}
          className="-rotate-90"
        >
          <circle
            cx={size / 2}
            cy={size / 2}
            r={radius}
            fill="none"
            stroke="#1e293b"
            strokeWidth={strokeWidth}
            strokeDasharray={hasNumeric ? undefined : '4 4'}
          />
          {hasNumeric ? (
            <circle
              cx={size / 2}
              cy={size / 2}
              r={radius}
              fill="none"
              stroke={presentation.strokeColor}
              strokeWidth={strokeWidth}
              strokeLinecap="round"
              strokeDasharray={circumference}
              strokeDashoffset={offset}
            />
          ) : null}
        </svg>

        <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center text-center">
          {hasNumeric ? (
            <>
              <span
                className={`font-mono font-bold tracking-tight text-ink ${
                  compact ? 'text-xl' : 'text-2xl'
                }`}
              >
                {formatScoreValue(score)}
              </span>
              <span className="font-mono text-[10px] text-ink-subtle">/ 100</span>
            </>
          ) : (
            <span className="px-2 text-[11px] font-semibold leading-tight text-amber-200">
              Unavailable
            </span>
          )}
        </div>
      </div>
      <span className="sr-only">{accessibleText}</span>
    </div>
  );
}
