import { useEffect, useRef, useState } from 'react';

/**
 * [ref, inView]: whether the element is (mostly) on screen. Explainer
 * animations only play while visible, so they start where the reader is and
 * cost nothing off screen. Without IntersectionObserver (old browsers, tests)
 * it reports false, and the animations show their finished state.
 */
export function useInView(threshold = 0.35) {
  const ref = useRef(null);
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof IntersectionObserver === 'undefined') return undefined;
    const io = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting), { threshold });
    io.observe(el);
    return () => io.disconnect();
  }, [threshold]);
  return [ref, inView];
}

export function usePrefersReducedMotion() {
  const query = '(prefers-reduced-motion: reduce)';
  const [reduced, setReduced] = useState(() => window.matchMedia?.(query)?.matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.(query);
    if (!mq) return undefined;
    const onChange = () => setReduced(mq.matches);
    mq.addEventListener?.('change', onChange);
    return () => mq.removeEventListener?.('change', onChange);
  }, []);
  return reduced;
}

/**
 * Steps through `durations.length` stages, staying durations[i] ms on stage
 * i, then loops. Only runs while `running`. Returns [stage, setStage] so a
 * reader can jump to a stage (the timer restarts from there).
 */
export function useStages(durations, running, initial = 0) {
  const [stage, setStage] = useState(initial);
  useEffect(() => {
    if (!running) return undefined;
    const id = setTimeout(() => setStage((s) => (s + 1) % durations.length), durations[stage]);
    return () => clearTimeout(id);
  }, [stage, running, durations]);
  return [stage, setStage];
}
