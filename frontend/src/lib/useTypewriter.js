import { useEffect, useState } from 'react';

export function prefersReducedMotion() {
  return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
}

/**
 * Types `prefix + phrases[0]`, holds, deletes back to the prefix, then types
 * the next phrase, looping forever. The prefix is typed once and never
 * deleted.
 *
 * Returns the current phrase index and how many characters of
 * `prefix + phrases[index]` are visible. With reduced motion the first full
 * line is shown and nothing animates.
 *
 * `phrases` must be a stable array (e.g. a module constant): a new array on
 * every render would restart the animation.
 */
export function useTypewriterLoop(
  prefix,
  phrases,
  { typeSpeed = 45, deleteSpeed = 22, holdMs = 2200, gapMs = 350, startDelay = 400 } = {}
) {
  const [reduced] = useState(prefersReducedMotion);
  const [state, setState] = useState({
    index: 0,
    count: reduced ? prefix.length + phrases[0].length : 0,
  });

  useEffect(() => {
    if (reduced) return undefined;
    let index = 0;
    let count = 0;
    let deleting = false;
    let timer;

    const step = () => {
      const text = prefix + phrases[index];
      if (!deleting) {
        if (count < text.length) {
          count += 1;
          setState({ index, count });
          // A short pause after punctuation reads more like typing.
          timer = setTimeout(step, /[,.]/.test(text[count - 1]) ? typeSpeed * 6 : typeSpeed);
          return;
        }
        if (phrases.length < 2) return; // Nothing to rotate to: stay put.
        deleting = true;
        timer = setTimeout(step, holdMs);
        return;
      }
      if (count > prefix.length) {
        count -= 1;
        setState({ index, count });
        timer = setTimeout(step, deleteSpeed);
        return;
      }
      deleting = false;
      index = (index + 1) % phrases.length;
      setState({ index, count });
      timer = setTimeout(step, gapMs);
    };

    timer = setTimeout(step, startDelay);
    return () => clearTimeout(timer);
  }, [prefix, phrases, typeSpeed, deleteSpeed, holdMs, gapMs, startDelay, reduced]);

  return state;
}
