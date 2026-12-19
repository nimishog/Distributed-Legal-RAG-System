import { useEffect, useRef, useState } from 'react';
import { LogoMark } from './Brand';

// The real pipeline stages, reported by the gateway as the request runs.
export const STAGES = ['understanding', 'searching', 'reading', 'writing'];

export function stageLabel(stage, passages, followUp = false) {
  switch (stage) {
    case 'understanding':
      return followUp ? 'Understanding your follow-up' : 'Understanding your question';
    case 'searching':
      return 'Searching the charge book';
    case 'reading':
      if (passages === 1) return 'Reading 1 passage';
      return passages ? `Reading ${passages} passages` : 'Reading the passages';
    case 'writing':
    default:
      return 'Writing the answer';
  }
}

// Each stage stays on screen at least this long. On the local stack the
// first three stages finish within ~30 ms, which would otherwise flash past
// as a flicker; pacing the display (never the work) keeps it readable.
const MIN_STAGE_MS = 450;

/**
 * The stage to display: follows the real stage, but advances one step at a
 * time with a minimum dwell, so skipped or very fast stages are still shown
 * briefly and in order.
 */
function usePacedStage(stage) {
  const target = Math.max(0, STAGES.indexOf(stage));
  const [shown, setShown] = useState(0);
  const changedAt = useRef(performance.now());
  useEffect(() => {
    if (shown >= target) return undefined;
    const wait = Math.max(0, MIN_STAGE_MS - (performance.now() - changedAt.current));
    const id = setTimeout(() => {
      changedAt.current = performance.now();
      setShown((i) => Math.min(i + 1, target));
    }, wait);
    return () => clearTimeout(id);
  }, [shown, target]);
  return STAGES[shown];
}

// After this long in "writing" the model is probably queueing on the
// provider's side (the free Gemini tier is often busy); say so.
const SLOW_WRITING_MS = 8000;

/**
 * Keeps the previous label for one exit animation so a stage change
 * crossfades instead of snapping.
 */
function useCrossfade(label) {
  const [state, setState] = useState({ current: label, previous: null, n: 0 });
  useEffect(() => {
    setState((s) => (s.current === label ? s : { current: label, previous: s.current, n: s.n + 1 }));
  }, [label]);
  return state;
}

function Elapsed({ since }) {
  const [now, setNow] = useState(() => performance.now());
  useEffect(() => {
    const id = setInterval(() => setNow(performance.now()), 100);
    return () => clearInterval(id);
  }, []);
  const seconds = Math.max(0, (now - since) / 1000);
  return (
    <span className="font-mono text-[11px] tabular-nums text-ink-400 dark:text-ink-400" aria-hidden="true">
      {seconds.toFixed(1)}s
    </span>
  );
}

function StatusIndicator({ stage: realStage = 'understanding', passages, startedAt, followUp = false }) {
  const since = useRef(startedAt ?? performance.now()).current;
  const stage = usePacedStage(realStage);
  const stageIndex = Math.max(0, STAGES.indexOf(stage));
  const label = stageLabel(stage, passages, followUp);
  const { current, previous, n } = useCrossfade(label);

  // Time spent in the current stage, for the "slow model" note.
  const [stageSince, setStageSince] = useState(() => performance.now());
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setStageSince(performance.now());
    setSlow(false);
  }, [stage]);
  useEffect(() => {
    if (stage !== 'writing') return undefined;
    const id = setTimeout(() => setSlow(true), Math.max(0, SLOW_WRITING_MS - (performance.now() - stageSince)));
    return () => clearTimeout(id);
  }, [stage, stageSince]);

  return (
    <div className="flex gap-3 animate-fade-in" role="status" aria-live="polite" aria-label={label}>
      <span className="relative mt-0.5 h-7 w-7 shrink-0">
        <span className="absolute inset-0 rounded-full bg-azure-500/30 animate-soft-ping" aria-hidden="true" />
        <LogoMark className="relative h-7 w-7 text-ink-950 dark:text-white" />
      </span>

      <div className="min-w-0 flex-1 pt-0.5">
        <div className="flex items-center gap-3">
          {/* Fixed height: the outgoing and incoming labels overlap while they crossfade. */}
          <span className="relative block h-6 min-w-0 flex-1 overflow-hidden">
            {previous && (
              <span key={`out-${n}`} className="absolute inset-0 truncate text-sm font-medium leading-6 text-ink-500 animate-status-out">
                {previous}
              </span>
            )}
            <span
              key={`in-${n}`}
              className="shimmer-text status-label-in absolute inset-0 truncate text-sm font-medium leading-6"
            >
              {current}
            </span>
          </span>
          <Elapsed since={since} />
        </div>

        {/* One segment per stage: done = filled, current = sweeping, upcoming = empty. */}
        <div className="mt-2 flex max-w-xs gap-1.5" aria-hidden="true" data-testid="status-steps">
          {STAGES.map((s, i) => (
            <span key={s} className="relative h-1 flex-1 overflow-hidden rounded-full bg-ink-200 dark:bg-ink-800">
              <span
                className="absolute inset-y-0 left-0 rounded-full bg-azure-500 transition-[width] duration-500 ease-out"
                style={{ width: i < stageIndex ? '100%' : '0%' }}
              />
              {i === stageIndex && (
                <span className="absolute inset-y-0 left-0 w-2/5 rounded-full bg-gradient-to-r from-transparent via-azure-500 to-transparent animate-sweep" />
              )}
            </span>
          ))}
        </div>

        <p
          className={`mt-2 text-xs text-ink-400 transition-opacity duration-500 dark:text-ink-400 ${slow ? 'opacity-100' : 'opacity-0'}`}
          aria-hidden={!slow}
        >
          The model is busy right now; still working on it…
        </p>
      </div>
    </div>
  );
}

export default StatusIndicator;
