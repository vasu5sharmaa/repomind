import type { HTMLAttributes, ReactNode } from 'react';

export type BadgeVariant = 'neutral' | 'violet' | 'cyan' | 'success' | 'warning' | 'danger';

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
  children: ReactNode;
}

const BADGE_CLASSES: Record<BadgeVariant, string> = {
  neutral: 'border-border-strong bg-elevated text-ink-muted',
  violet: 'border-violet-500/35 bg-violet-500/15 text-violet-200',
  cyan: 'border-cyan-500/35 bg-cyan-500/15 text-cyan-200',
  success: 'border-emerald-500/35 bg-emerald-500/15 text-emerald-200',
  warning: 'border-amber-500/35 bg-amber-500/15 text-amber-200',
  danger: 'border-rose-500/35 bg-rose-500/15 text-rose-200',
};

export function Badge({
  variant = 'neutral',
  className = '',
  children,
  ...rest
}: BadgeProps) {
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium ${BADGE_CLASSES[variant]} ${className}`.trim()}
      {...rest}
    >
      {children}
    </span>
  );
}
