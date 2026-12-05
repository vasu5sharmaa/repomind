import { X } from 'lucide-react';
import { useEffect } from 'react';
import { SidebarContent } from './Sidebar';
import type { SidebarContentProps } from './Sidebar';

export interface MobileNavProps extends SidebarContentProps {
  isOpen: boolean;
  onClose: () => void;
}

export function MobileNav({ isOpen, onClose, ...sidebarProps }: MobileNavProps) {
  useEffect(() => {
    if (!isOpen) {
      return;
    }

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        onClose();
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) {
    return null;
  }

  return (
    <div
      className="fixed inset-0 z-50 flex md:hidden"
      role="dialog"
      aria-modal="true"
      aria-label="Workspace navigation menu"
    >
      <div
        className="fixed inset-0 bg-black/70 backdrop-blur-sm"
        onClick={onClose}
        aria-hidden="true"
      />
      <div className="relative z-10 flex w-72 max-w-[85vw] flex-col border-r border-border-strong bg-surface shadow-2xl">
        <button
          type="button"
          onClick={onClose}
          aria-label="Close navigation menu"
          className="absolute right-3 top-4 rounded-lg p-1.5 text-ink-muted hover:bg-elevated hover:text-ink"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
        <SidebarContent {...sidebarProps} onNavigate={onClose} />
      </div>
    </div>
  );
}
