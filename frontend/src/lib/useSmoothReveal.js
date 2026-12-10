import { useEffect, useRef, useState } from 'react';
import { prefersReducedMotion } from './useTypewriter';

// Characters per second before the incoming rate is known: start gently so
// the first chunk lasts until the second arrives.
const INITIAL_CPS = 60;
const MIN_CPS = 20;
const MAX_CPS = 2000;

/**
 * Smoothly reveals `text` as it grows, one frame at a time.
 *
 * LLM text arrives in bursts (Gemma sends 60–130 characters about every
 * 0.5 s). Printing each burst as it lands looks jerky, and revealing each
 * burst as fast as possible stalls while waiting for the next one. Instead
 * the reveal runs at the stream's *average* rate and keeps a buffer of about
 * one chunk: with less buffered it eases down (to 55% of the rate), with
 * more it speeds up, so the text never stops while the stream is live. In a
 * simulation of bursty arrivals this removed the ~250 ms stalls of a
 * catch-up-as-fast-as-possible reveal and halved the speed variation. Once
 * the stream has ended the rest is finished within about half a second.
 *
 * Returns how many characters to show and whether the reveal has caught up.
 * With reduced motion, or enabled=false, everything is shown immediately.
 */
export function useSmoothReveal(text, { streaming = false, enabled = true } = {}) {
  const [motionOff] = useState(prefersReducedMotion);
  // Disabled (e.g. an answer restored from history) behaves like reduced motion.
  const reduced = motionOff || !enabled;
  const [count, setCount] = useState(() => (reduced ? text.length : 0));

  const s = useRef({
    shown: reduced ? text.length : 0,
    target: text.length,
    streaming,
    cps: 0, // smoothed arrival rate (characters per second)
    gap: 0, // smoothed time between chunks (seconds)
    lastArrival: null,
    lastFrame: null,
    raf: null,
  }).current;

  // Track arrivals: how fast characters come in, on average.
  useEffect(() => {
    const now = performance.now();
    const added = text.length - s.target;
    if (added > 0) {
      if (s.lastArrival !== null) {
        const dt = Math.max((now - s.lastArrival) / 1000, 0.016);
        const inst = added / dt;
        s.cps = s.cps ? s.cps * 0.6 + inst * 0.4 : inst;
        s.gap = s.gap ? s.gap * 0.6 + dt * 0.4 : dt;
      }
      s.lastArrival = now;
    }
    s.target = text.length;
    s.streaming = streaming;
    if (reduced) {
      s.shown = text.length;
      setCount(text.length);
      return;
    }
    if (s.shown > text.length) s.shown = text.length; // text replaced by a shorter one
    if (s.raf === null && s.shown < s.target) {
      s.lastFrame = null;
      s.raf = requestAnimationFrame(frame);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, streaming, reduced]);

  function frame(now) {
    const dt = s.lastFrame === null ? 1 / 60 : Math.min((now - s.lastFrame) / 1000, 0.1);
    s.lastFrame = now;
    const backlog = s.target - s.shown;
    if (backlog <= 0) {
      s.raf = null;
      return;
    }
    const base = s.cps || INITIAL_CPS;
    let cps;
    if (s.streaming) {
      // Aim to stay about one chunk behind the stream.
      const desired = Math.max(base * (s.gap || 0.5) * 0.8, 1);
      cps = base * (0.55 + (0.45 * backlog) / desired);
    } else {
      cps = Math.max(base, backlog / 0.5); // finished: wrap up quickly
    }
    cps = Math.min(Math.max(cps, MIN_CPS), MAX_CPS);
    s.shown = Math.min(s.target, s.shown + cps * dt);
    const whole = Math.floor(s.shown);
    setCount((c) => (c === whole ? c : whole));
    s.raf = requestAnimationFrame(frame);
  }

  useEffect(
    () => () => {
      if (s.raf !== null) cancelAnimationFrame(s.raf);
      s.raf = null;
    },
    [s]
  );

  const shown = Math.min(count, text.length);
  return { count: shown, caughtUp: shown >= text.length };
}
