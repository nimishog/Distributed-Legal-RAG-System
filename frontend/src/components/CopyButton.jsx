import { useEffect, useRef, useState } from 'react';
import { CheckIcon, CopyIcon } from './icons';

/**
 * Copies text to the clipboard. Uses the async Clipboard API, falling back to
 * a hidden textarea + execCommand where that API is unavailable (it needs a
 * secure context: https or localhost).
 */
export async function copyText(text) {
  if (navigator.clipboard?.writeText && window.isSecureContext !== false) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Permission denied or not focused: try the fallback.
    }
  }
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand?.('copy') ?? false;
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

/**
 * A copy button that confirms with a check mark ("Copied") for 1.5 s.
 * `label` names what is copied, e.g. "Copy answer"; `showLabel` also shows
 * a short visible "Copy" text next to the icon.
 */
function CopyButton({ text, label = 'Copy', showLabel = false, className = '' }) {
  const [state, setState] = useState('idle'); // idle | copied | failed
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = async () => {
    const ok = await copyText(text);
    setState(ok ? 'copied' : 'failed');
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setState('idle'), 1500);
  };

  const status = state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed' : label;
  return (
    <button
      type="button"
      onClick={copy}
      aria-label={status}
      title={status}
      className={`focus-ring inline-flex h-7 items-center gap-1.5 rounded-md px-1.5 text-xs font-medium text-zinc-500 transition hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100 ${className}`}
    >
      {state === 'copied' ? (
        <CheckIcon className="h-3.5 w-3.5 text-emerald-500" />
      ) : (
        <CopyIcon className="h-3.5 w-3.5" />
      )}
      {showLabel && <span aria-hidden="true">{state === 'copied' ? 'Copied' : 'Copy'}</span>}
    </button>
  );
}

export default CopyButton;
