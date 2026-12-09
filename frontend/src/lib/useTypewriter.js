import { useEffect, useState } from 'react';

export function prefersReducedMotion() {
  return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches);
}

/**
 * Reveals `text` one character at a time. Returns how many characters are
 * visible and whether typing has finished. With reduced motion the whole
 * text is shown at once.
 */
export function useTypewriter(text, { speed = 45, startDelay = 400 } = {}) {
  const [reduced] = useState(prefersReducedMotion);
  const [count, setCount] = useState(reduced ? text.length : 0);

  useEffect(() => {
    if (reduced) {
      setCount(text.length);
      return undefined;
    }
    setCount(0);
    let typed = 0;
    let timer;
    const tick = () => {
      typed += 1;
      setCount(typed);
      if (typed < text.length) {
        // A short pause after punctuation reads more like typing.
        const pause = /[,.]/.test(text[typed - 1]) ? speed * 6 : speed;
        timer = setTimeout(tick, pause);
      }
    };
    timer = setTimeout(tick, startDelay);
    return () => clearTimeout(timer);
  }, [text, speed, startDelay, reduced]);

  return { count, done: count >= text.length };
}
