import { MoonIcon, ScaleIcon, SunIcon } from './icons';

export const APP_NAME = 'Juris Core';

export function LogoMark({ className = 'h-8 w-8' }) {
  return (
    <span
      className={`inline-flex shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-amber-300 via-amber-500 to-orange-600 text-zinc-950 shadow-sm shadow-amber-500/20 ${className}`}
      aria-hidden="true"
    >
      <ScaleIcon className="h-[60%] w-[60%]" strokeWidth={2.25} />
    </span>
  );
}

export function Wordmark({ className = '' }) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <LogoMark />
      <span className="text-[1.05rem] font-semibold tracking-tight text-zinc-900 dark:text-white">
        Juris<span className="text-amber-600 dark:text-amber-400"> Core</span>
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
  checking: { dot: 'bg-amber-400 animate-pulse', label: 'Waking up…' },
};

// The backend scales to zero, so the first check can take a few seconds.
export function StatusPill({ status }) {
  const s = STATUS[status] || STATUS.checking;
  return (
    <span
      className="inline-flex items-center gap-1.5 rounded-full border border-zinc-200 px-2.5 py-1 text-xs font-medium text-zinc-600 dark:border-zinc-800 dark:text-zinc-400"
      data-testid="backend-status"
    >
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} />
      {s.label}
    </span>
  );
}
