import { useEffect, useState } from 'react';

export function prefersReducedMotion() {
  return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
}

const DEFAULT_FRAME_MS = 1000 / 60;

/**
 * Types `prefix + phrases[0]`, holds, deletes back to the prefix, then types
 * the next phrase, looping forever. The prefix is typed once and never
 * deleted.
 *
 * Steps are counted in whole display frames (requestAnimationFrame), not
 * timeouts. A 45 ms timeout lands on alternating 2- and 3-frame gaps at
 * 60 Hz, which reads as stutter; a fixed number of frames per character
 * gives an even rhythm. The frame period is measured, so the speed is the
 * same on 60 Hz and 120 Hz screens. The animation pauses while the tab is
 * hidden.
 *
 * Returns the current phrase index, how many characters of
 * `prefix + phrases[index]` are visible, and whether it is idle (holding a
 * finished line; the caret blinks only then). With reduced motion the first
 * full line is shown and nothing animates.
 *
 * `phrases` must be a stable array (e.g. a module constant): a new array on
 * every render would restart the animation.
 */
export function useTypewriterLoop(
  prefix,
  phrases,
  { typeSpeed = 50, deleteSpeed = 33, holdMs = 2200, gapMs = 450, startDelay = 400, punctuationPause = 5 } = {}
) {
  const [reduced] = useState(prefersReducedMotion);
  const [state, setState] = useState({
    index: 0,
    count: reduced ? prefix.length + phrases[0].length : 0,
    idle: reduced,
  });

  useEffect(() => {
    if (reduced) return undefined;
    let index = 0;
    let count = 0;
    let deleting = false;

    // One step of the animation. Returns the delay (ms) before the next one,
    // or null to stop.
    const step = () => {
      const text = prefix + phrases[index];
      if (!deleting) {
        if (count < text.length) {
          count += 1;
          setState({ index, count, idle: false });
          // A short pause after punctuation reads more like typing.
          return /[,.]/.test(text[count - 1]) ? typeSpeed * punctuationPause : typeSpeed;
        }
        setState({ index, count, idle: true });
        if (phrases.length < 2) return null; // Nothing to rotate to: stay put.
        deleting = true;
        return holdMs;
      }
      if (count > prefix.length) {
        count -= 1;
        setState({ index, count, idle: false });
        return deleteSpeed;
      }
      deleting = false;
      index = (index + 1) % phrases.length;
      setState({ index, count, idle: false });
      return gapMs;
    };

    let frameMs = DEFAULT_FRAME_MS;
    let last = null;
    let framesLeft = Math.max(1, Math.round(startDelay / frameMs));
    let raf;

    const onFrame = (now) => {
      if (last !== null) {
        const dt = now - last;
        // Smoothed frame period; ignore gaps from a hidden tab or a hiccup.
        if (dt > 4 && dt < 50) frameMs = frameMs * 0.9 + dt * 0.1;
      }
      last = now;
      framesLeft -= 1;
      if (framesLeft <= 0) {
        const delay = step();
        if (delay === null) return;
        framesLeft = Math.max(1, Math.round(delay / frameMs));
      }
      raf = requestAnimationFrame(onFrame);
    };

    raf = requestAnimationFrame(onFrame);
    return () => cancelAnimationFrame(raf);
  }, [prefix, phrases, typeSpeed, deleteSpeed, holdMs, gapMs, startDelay, punctuationPause, reduced]);

  return state;
}
