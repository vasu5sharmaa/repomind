import { useId } from 'react';
import type { ReactNode } from 'react';

export interface TabOption<T extends string> {
  id: T;
  label: string;
  badge?: string | number;
  icon?: ReactNode;
}

export interface TabsProps<T extends string> {
  items: ReadonlyArray<TabOption<T>>;
  activeId: T;
  onChange: (id: T) => void;
  ariaLabel: string;
  className?: string;
}

export function Tabs<T extends string>({
  items,
  activeId,
  onChange,
  ariaLabel,
  className = '',
}: TabsProps<T>) {
  const baseId = useId();

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={`inline-flex flex-wrap items-center gap-1 rounded-lg border border-border-subtle bg-canvas/80 p-1 ${className}`.trim()}
    >
      {items.map((item) => {
        const isSelected = item.id === activeId;
        return (
          <button
            key={item.id}
            id={`${baseId}-tab-${item.id}`}
            type="button"
            role="tab"
            aria-selected={isSelected}
            onClick={() => onChange(item.id)}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors ${
              isSelected
                ? 'bg-elevated text-ink shadow-sm ring-1 ring-border-strong'
                : 'text-ink-muted hover:text-ink'
            }`.trim()}
          >
            {item.icon}
            <span>{item.label}</span>
            {item.badge !== undefined ? (
              <span className="rounded bg-canvas px-1.5 py-0.5 text-[11px] text-ink-subtle">
                {item.badge}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}
