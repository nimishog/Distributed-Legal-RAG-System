import { MoonIcon, SunIcon } from './icons';

export const APP_NAME = 'Juris Core';

/**
 * The Juris Core mark: a balance, its beam pivoting on a blue node (the
 * search core). No tile or ring: the glyph stands on its own, in the text
 * colour, with only the pivot in the accent blue.
 */
export function LogoMark({ className = 'h-8 w-8' }) {
  return (
    <svg viewBox="4.6 4.2 22.8 22.8" className={`shrink-0 overflow-visible ${className}`} aria-hidden="true" focusable="false">
      <g fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round">
        <path d="M8.6 11.6 Q16 9.2 23.4 11.6" strokeWidth="1.9" />
        <path d="M16 11.4 V22.4 M12.6 22.6 H19.4" strokeWidth="1.9" />
        <path d="M8.6 11.6 L6.9 16.6 M8.6 11.6 L10.3 16.6 M23.4 11.6 L21.7 16.6 M23.4 11.6 L25.1 16.6" strokeWidth="1" opacity="0.7" />
      </g>
      <path d="M6.1 16.6 H11.1 Q10.8 19.3 8.6 19.3 Q6.4 19.3 6.1 16.6 Z" fill="currentColor" />
      <path d="M20.9 16.6 H25.9 Q25.6 19.3 23.4 19.3 Q21.2 19.3 20.9 16.6 Z" fill="currentColor" />
      <circle cx="16" cy="10.2" r="2" fill="#2e96ff" />
    </svg>
  );
}

export function Wordmark({ className = '' }) {
  return (
    <span className={`inline-flex items-center gap-2 ${className}`}>
      <LogoMark className="h-8 w-8 text-ink-950 dark:text-white" />
      <span className="text-[1.1rem] font-medium tracking-[-0.02em] text-ink-950 dark:text-white">
        Juris<span className="text-ink-500 dark:text-ink-300"> Core</span>
      </span>
    </span>
  );
}

export function ThemeToggle({ theme, onToggle, className = '' }) {
  const toDark = theme !== 'dark';
  return (
    <button
      type="button"
      onClick={onToggle}
      className={`icon-btn ${className}`}
      aria-label={toDark ? 'Switch to dark mode' : 'Switch to light mode'}
      title={toDark ? 'Dark mode' : 'Light mode'}
    >
      {toDark ? <MoonIcon className="h-[18px] w-[18px]" /> : <SunIcon className="h-[18px] w-[18px]" />}
    </button>
  );
}

const STATUS = {
  online: { dot: 'bg-emerald-500', label: 'Connected' },
  offline: { dot: 'bg-red-500', label: 'Offline' },
  checking: { dot: 'bg-azure-400 animate-pulse', label: 'Waking up…' },
};

// The backend scales to zero, so the first check can take a few seconds.
export function StatusPill({ status }) {
  const s = STATUS[status] || STATUS.checking;
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-ink-200 px-2.5 py-1 text-xs font-medium text-ink-600 dark:border-ink-800 dark:text-ink-400"
      data-testid="backend-status"
    >
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} />
      {s.label}
    </span>
  );
}
