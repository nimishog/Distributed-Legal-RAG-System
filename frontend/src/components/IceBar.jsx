import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';

// The chat bar freezes over after sitting idle this long (as on AI Studio's
// start screen, which freezes after ~10 s), and sooner while it is locked
// waiting for an answer. Quick (cached) answers finish before the lock delay.
export const IDLE_DELAY_MS = 10000;
export const LOCKED_DELAY_MS = 1000;
// The freeze creeping in from the edges, then the scenes start.
const FREEZE_MS = 3600;
// Matches the melt animation in globals.css (.ice[data-phase='out']).
const MELT_MS = 650;

/**
 * 'off' | 'in' | 'out': whether the ice is shown and which way it is going.
 * It appears `delay` ms after `active` turns on and stays mounted for its
 * melt when it turns off.
 */
export function useIcePhase(active, delay) {
  const [phase, setPhase] = useState('off');
  useEffect(() => {
    if (active) {
      if (phase === 'in') return undefined;
      if (phase === 'out') {
        setPhase('in');
        return undefined;
      }
      const id = setTimeout(() => setPhase('in'), delay);
      return () => clearTimeout(id);
    }
    if (phase === 'in') {
      setPhase('out');
      return undefined;
    }
    if (phase === 'out') {
      const id = setTimeout(() => setPhase('off'), MELT_MS);
      return () => clearTimeout(id);
    }
    return undefined;
  }, [active, phase, delay]);
  return phase;
}

// ---------------------------------------------------------------------------
// Small maths helpers
// ---------------------------------------------------------------------------

const clamp01 = (v) => Math.min(1, Math.max(0, v));
const seg = (t, t0, t1) => clamp01((t - t0) / (t1 - t0));
const lerp = (a, b, k) => a + (b - a) * k;
const easeInOut = (k) => (k < 0.5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2);
const easeOut = (k) => 1 - (1 - k) ** 3;

// Deterministic pseudo-random, so the ice looks the same on every visit.
function rng(seed) {
  let s = seed >>> 0;
  return () => {
    s = (s * 1664525 + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function useSize(ref) {
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const read = () => setSize({ w: el.clientWidth, h: el.clientHeight });
    read();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return size;
}

/** Runs `onFrame(seconds since start, dt)` every animation frame. */
function useFrames(onFrame) {
  const cb = useRef(onFrame);
  cb.current = onFrame;
  useEffect(() => {
    let raf;
    let start;
    let last;
    const loop = (now) => {
      start ??= now;
      const t = (now - start) / 1000;
      const dt = last === undefined ? 0 : Math.min(0.05, (now - last) / 1000);
      last = now;
      cb.current(t, dt);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, []);
}

const place = (el, x, y, flip = false, rot = 0) => {
  if (!el) return;
  el.setAttribute('transform', `translate(${x.toFixed(1)} ${y.toFixed(1)})${rot ? ` rotate(${rot.toFixed(1)})` : ''}${flip ? ' scale(-1 1)' : ''}`);
};
const show = (el, opacity) => el && el.setAttribute('opacity', opacity.toFixed(2));
const moving = (el, on) => el && el.classList.toggle('ice-moving', on);

// ---------------------------------------------------------------------------
// Sprites (drawn with feet at 0,0, facing right, about 25 px tall)
// ---------------------------------------------------------------------------

const SKIN = '#f3cba8';
const BOOT = '#3b2b22';
const BLADE = '#d6e2ee';

/** A leg from the hip (0, -8.2) down: trousers, boot, maybe a skate blade. */
function Leg({ x, pants, skates, pad, front }) {
  return (
    <g className={front ? 'ice-leg-a' : 'ice-leg-b'}>
      <rect x={x} y="-8.2" width="2.7" height="6.8" rx="1.25" fill={pants} />
      {!front && <rect x={x} y="-8.2" width="2.7" height="6.8" rx="1.25" className="ice-shade" />}
      {pad && <rect x={x - 0.7} y="-8" width="4.1" height="7.4" rx="1.4" fill="#f3f6fa" stroke="#c9d3de" strokeWidth="0.4" />}
      {pad && <path d={`M${x - 0.4} -5.6 h3.5 M${x - 0.4} -3.4 h3.5`} stroke="#c9d3de" strokeWidth="0.4" />}
      <path d={`M${x - 0.4} -1.9 h3.4 q1.2 0 1.2 1.1 v0.9 h-4.6 z`} fill={BOOT} />
      {skates && <path d={`M${x - 0.9} 0.65 h5.4 q0.7 0 0.9 -0.7`} fill="none" stroke={BLADE} strokeWidth="0.75" strokeLinecap="round" />}
    </g>
  );
}

/**
 * A person in winter kit. kind: 'walker' (boots), 'skater', 'player'
 * (helmet and stick) or 'goalie' (helmet with cage, leg pads, wide stance).
 */
function Person({ coat, hat = '#ffffff', scarf = '#e0524a', pants = '#2d3747', kind = 'walker', rod = false }) {
  const skates = kind !== 'walker';
  const helmet = kind === 'player' || kind === 'goalie';
  const goalie = kind === 'goalie';
  const half = goalie ? 5.6 : 4.7;
  return (
    <g className="ice-person">
      <ellipse cx="0.3" cy="0.7" rx={goalie ? 7.2 : 5.6} ry="1.7" className="ice-shadow" />
      <Leg x={-2.8} pants={pants} skates={skates} pad={goalie} />
      <Leg x={0.3} pants={pants} skates={skates} pad={goalie} front />
      {/* back arm, in shadow */}
      <g className="ice-arm-back">
        <rect x={-half - 0.4} y="-14.2" width="2.6" height="6.2" rx="1.3" fill={coat} />
        <rect x={-half - 0.4} y="-14.2" width="2.6" height="6.2" rx="1.3" className="ice-shade" />
      </g>
      {/* parka: rounded body, shaded back, light hem, zip */}
      <path d={`M${-half} -7.6 Q${-half - 0.5} -14.8 0 -15.3 Q${half + 0.5} -14.8 ${half} -7.6 Q0 -6.5 ${-half} -7.6 Z`} fill={coat} />
      <path d={`M${-half} -7.6 Q${-half - 0.5} -14.8 0 -15.3 Q-1.6 -11 -1.2 -6.9 Q${-half / 2} -6.9 ${-half} -7.6 Z`} className="ice-shade" />
      <path d={`M${-half + 0.1} -8.7 Q0 -7.7 ${half - 0.1} -8.7 L${half} -7.6 Q0 -6.5 ${-half} -7.6 Z`} fill="#ffffff" opacity="0.32" />
      <path d="M1.7 -14.2 L1.5 -7.4" stroke="#ffffff" strokeOpacity="0.4" strokeWidth="0.45" />
      {goalie && <path d={`M${-half + 0.6} -12.4 H${half - 0.6}`} stroke="#ffffff" strokeOpacity="0.55" strokeWidth="1.1" />}
      {/* scarf, its tail flying out behind */}
      {!helmet && (
        <>
          <path className="ice-scarf" d="M-2.6 -15 L-6.6 -13.4 L-6.1 -11.9 L-2.4 -13.5 Z" fill={scarf} />
          <rect x="-3.5" y="-16.2" width="7.4" height="2.1" rx="1" fill={scarf} />
        </>
      )}
      {/* head */}
      <circle cx="0.4" cy="-19.2" r="3.7" fill={SKIN} />
      <circle cx="2.5" cy="-18" r="0.95" fill="#ef8f7e" opacity="0.55" />
      <circle cx="2.75" cy="-19.5" r="0.55" fill="#1b1f27" />
      {helmet ? (
        <>
          <path d="M-3.4 -19.6 A3.95 3.95 0 0 1 4.3 -19.9 L4.3 -19.1 L-3.4 -18.6 Z" fill={hat} />
          <path d="M-3.4 -19.6 A3.95 3.95 0 0 1 0.4 -23.3" fill="none" stroke="#ffffff" strokeOpacity="0.4" strokeWidth="0.6" />
          {goalie ? (
            <path d="M2.2 -21 h2.6 v4.4 h-2.6 M3.5 -21 v4.4 M2.2 -18.8 h2.6" fill="none" stroke="#eef3f8" strokeWidth="0.45" />
          ) : (
            <path d="M3.2 -19.4 h1.6" stroke="#eef3f8" strokeWidth="0.5" />
          )}
        </>
      ) : (
        <>
          <path d="M-3.3 -20.2 A3.85 3.85 0 0 1 4.1 -20.2 Z" fill={hat} />
          <rect x="-3.7" y="-20.9" width="8.2" height="1.9" rx="0.9" fill={hat} />
          <rect x="-3.7" y="-20.9" width="8.2" height="1.9" rx="0.9" fill="#ffffff" opacity="0.28" />
          <circle cx="0.4" cy="-24.4" r="1.45" fill={scarf} />
          <circle cx="0" cy="-24.8" r="0.45" fill="#ffffff" opacity="0.7" />
        </>
      )}
      {/* front arm with a mitten */}
      <g className="ice-arm">
        <rect x="2.3" y="-14.3" width="2.6" height="6.3" rx="1.3" fill={coat} />
        <circle cx="3.6" cy="-8" r="1.45" fill={goalie ? '#f3f6fa' : scarf} />
      </g>
      {kind === 'player' && (
        <>
          <path d="M4.2 -8.6 L10.8 -0.7" stroke="#c99a6b" strokeWidth="1.1" strokeLinecap="round" />
          <path d="M10.4 -0.6 H14.6" stroke="#1b1f27" strokeWidth="1.5" strokeLinecap="round" />
        </>
      )}
      {goalie && <rect x="3.6" y="-11.8" width="3.4" height="4.2" rx="0.8" fill="#f3f6fa" stroke="#c9d3de" strokeWidth="0.4" />}
      {rod && (
        <>
          <path d="M3.9 -9 L13 -18.6" stroke="#8a5a3a" strokeWidth="0.95" strokeLinecap="round" />
          <circle cx="5.3" cy="-10.4" r="0.85" fill="#c0c8d2" />
        </>
      )}
    </g>
  );
}

function Kite({ a, b }) {
  return (
    <g className="ice-kite">
      <polygon points="0,-9 6.5,0 0,10 -6.5,0" fill={a} />
      <polygon points="0,-9 6.5,0 0,0" fill={b} />
      <polygon points="0,0 -6.5,0 0,10" fill={b} />
      <polygon points="0,-9 6.5,0 0,10 -6.5,0" fill="none" stroke="#ffffff" strokeOpacity="0.5" strokeWidth="0.5" />
      <path d="M0 -9 V10 M-6.5 0 H6.5" stroke="#3b2b22" strokeOpacity="0.45" strokeWidth="0.45" />
      <path className="ice-kite-tail" d="M0 10 q3 3.5 0 7 q-3 3.5 0 7 q3 3 0.5 6" fill="none" stroke="#f4f7fb" strokeWidth="0.7" />
      {[14, 21, 27.5].map((y, i) => (
        <path key={y} d={`M-1.8 ${y} l1.8 0.9 l1.8 -0.9 l-1.8 -0.9 z`} fill={i % 2 ? b : a} />
      ))}
    </g>
  );
}

function Hut({ glowId }) {
  return (
    <g>
      <circle cx="9" cy="-8" r="20" fill={`url(#${glowId})`} className="ice-flicker" />
      <ellipse cx="0" cy="0.6" rx="14" ry="2.4" className="ice-shadow" />
      {/* walls: planks */}
      <rect x="-10.5" y="-14" width="21" height="14" rx="1.2" fill="#a8734a" />
      <path d="M-10.5 -10.5 H10.5 M-10.5 -7 H10.5 M-10.5 -3.5 H10.5" stroke="#7d5236" strokeWidth="0.5" />
      <rect x="-10.5" y="-14" width="5" height="14" rx="1.2" className="ice-shade" />
      {/* roof with a snow cap, and a chimney */}
      <rect x="5" y="-24" width="3" height="6" fill="#6b4a36" />
      <path d="M-12.6 -13.4 L0 -22.6 L12.6 -13.4 Z" fill="#5c6b7d" />
      <path d="M-12.6 -13.4 L0 -22.6 L12.6 -13.4 L11.2 -12.5 Q6 -14.6 0 -14.2 Q-6 -14.6 -11.2 -12.5 Z" fill="#f4f8fc" opacity="0.9" />
      <path d="M-7 -18.2 L0 -22.8 L7 -18.2 Q0 -20.8 -7 -18.2 Z" fill="#ffffff" />
      {[0, 1, 2].map((i) => (
        <circle key={i} cx="6.5" cy="-25.5" r="1.4" className="ice-smoke" style={{ animationDelay: `${i * 0.8}s` }} />
      ))}
      {/* door, handle, lit window */}
      <rect x="-3.4" y="-9.8" width="6.8" height="9.8" rx="0.8" fill="#3a2a20" />
      <circle cx="2" cy="-4.8" r="0.45" fill="#e3c27a" />
      <rect x="5" y="-11.8" width="4" height="4" rx="0.5" fill="#ffd27a" className="ice-flicker" />
      <path d="M7 -11.8 V-7.8 M5 -9.8 H9" stroke="#7d5236" strokeWidth="0.5" />
    </g>
  );
}

function Sled() {
  return (
    <g>
      <ellipse cx="0" cy="0.5" rx="7.5" ry="1.4" className="ice-shadow" />
      <path d="M-7.2 0 H6.8 Q9.6 0 9.4 -2.8" fill="none" stroke="#5e3b27" strokeWidth="1.1" strokeLinecap="round" />
      <path d="M-5 0 V-2.4 M4 0 V-2.4" stroke="#5e3b27" strokeWidth="0.8" />
      <rect x="-6.4" y="-4.8" width="12" height="2.6" rx="0.6" fill="#c08a58" />
      <path d="M-6.4 -3.5 H5.6" stroke="#9a6a40" strokeWidth="0.4" />
      <rect x="-4.6" y="-9.2" width="6.6" height="4.4" rx="0.6" fill="#d9a066" />
      <path d="M-4.6 -7 H2" stroke="#a8764a" strokeWidth="0.5" />
    </g>
  );
}

function Goal({ color }) {
  return (
    <g>
      <ellipse cx="0" cy="0.6" rx="7.5" ry="1.7" className="ice-shadow" />
      {/* back of the net, then the mesh, then the red posts in front */}
      <path d="M-5 -11 L-2 -13 H3 L5 -11 Z" fill="rgba(255,255,255,0.12)" />
      <rect x="-5" y="-11" width="10" height="11" fill="rgba(255,255,255,0.16)" />
      <path d="M-5 -8.2 H5 M-5 -5.5 H5 M-5 -2.8 H5 M-2.5 -11 V0 M0 -11 V0 M2.5 -11 V0" stroke="rgba(255,255,255,0.5)" strokeWidth="0.4" />
      <path d="M-5 0 V-11 H5 V0" fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" />
      <path d="M-5 -11 L-2 -13 H3 L5 -11" fill="none" stroke={color} strokeWidth="0.8" opacity="0.8" />
    </g>
  );
}

function Fish() {
  return (
    <g>
      <ellipse rx="3.6" ry="1.6" fill="#8fd0ff" />
      <ellipse cx="0.4" cy="0.6" rx="2.6" ry="0.8" fill="#e6f6ff" opacity="0.8" />
      <path d="M-3.3 0 L-6 -2 L-5.3 0 L-6 2 Z" fill="#6cbcf2" />
      <path d="M-0.6 -1.4 L0.8 -2.6 L1.4 -1.4 Z" fill="#6cbcf2" />
      <circle cx="2.3" cy="-0.35" r="0.45" fill="#0b1a33" />
    </g>
  );
}

// ---------------------------------------------------------------------------
// Scenes. Each one animates itself from t = 0 over its duration; positions
// are fractions of the bar, so they fit any width.
// ---------------------------------------------------------------------------

function KiteScene({ w, h, clip }) {
  const r = useRef({});
  useFrames((t) => {
    const { pa, pb, ka, kb, sa, sb } = r.current;
    const people = [
      { el: pa, kite: ka, line: sa, x: 0.78 * w, y: 0.74 * h, in0: 0, out0: 16.2, sway: 0 },
      { el: pb, kite: kb, line: sb, x: 0.87 * w, y: 0.84 * h, in0: 0.5, out0: 16.6, sway: 1.7 },
    ];
    people.forEach((p, i) => {
      const enter = easeOut(seg(t, p.in0, p.in0 + 3.2));
      const leave = easeInOut(seg(t, p.out0, p.out0 + 2.4));
      const x = lerp(w + 14, p.x, enter) + leave * (w + 20 - p.x);
      // Walking in (leftwards) and standing they face left; leaving, right.
      place(p.el, x, p.y, leave === 0);
      moving(p.el, (enter > 0 && enter < 1) || (leave > 0 && leave < 1));
      // Kites climb above the bar, dance, then come back down.
      const up = easeOut(seg(t, 3.4 + i * 0.4, 6.4 + i * 0.4)) * (1 - easeInOut(seg(t, 14.4, 16.2)));
      // The mitten, mirrored: they face left while flying.
      const hx = x - 3.6;
      const hy = p.y - 8;
      const kx = lerp(hx, x - 34 + i * 18 + 7 * Math.sin(1.2 * t + p.sway), up);
      const ky = lerp(hy, -30 - i * 12 + 4 * Math.sin(1.7 * t + p.sway), up);
      place(p.kite, kx, ky, false, 10 * Math.sin(1.9 * t + p.sway) * up);
      show(p.kite, up > 0.02 ? 1 : 0);
      if (p.line) {
        const mx = (hx + kx) / 2 + 6;
        const my = (hy + ky) / 2 + 8;
        p.line.setAttribute('d', `M${hx.toFixed(1)} ${hy.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${kx.toFixed(1)} ${(ky + 8).toFixed(1)}`);
        show(p.line, up > 0.02 ? 1 : 0);
      }
    });
  });
  return (
    <g>
      <path ref={(el) => (r.current.sa = el)} className="ice-string" />
      <path ref={(el) => (r.current.sb = el)} className="ice-string" />
      <g ref={(el) => (r.current.ka = el)} opacity="0">
        <Kite a="#ff6b5e" b="#ffd166" />
      </g>
      <g ref={(el) => (r.current.kb = el)} opacity="0">
        <Kite a="#2e96ff" b="#f4f7fb" />
      </g>
      {/* The fliers stay inside the bar; only the kites rise above it. */}
      <g clipPath={clip}>
        <g ref={(el) => (r.current.pa = el)}>
          <Person coat="#f08a3c" hat="#ffffff" scarf="#2a9d8f" />
        </g>
        <g ref={(el) => (r.current.pb = el)}>
          <Person coat="#eef2f6" hat="#2a9d8f" scarf="#f08a3c" pants="#3a4458" />
        </g>
      </g>
    </g>
  );
}

function FishingScene({ w, h, glowId, clip }) {
  const r = useRef({});
  useFrames((t) => {
    const { p, sled, rope, hut, hole, ripple, line, fish } = r.current;
    const hutX = 0.88 * w;
    const baseY = 0.76 * h;
    const holeX = 0.75 * w;
    const holeY = 0.86 * h;
    // Arrive pulling the sled, put up the hut, walk to the hole, fish, leave.
    const arrive = easeOut(seg(t, 0, 3.6));
    const toHole = easeInOut(seg(t, 4.6, 6.2));
    const back = easeInOut(seg(t, 20.6, 21.8));
    const leave = easeInOut(seg(t, 22.6, 26));
    let x = lerp(w + 30, 0.8 * w, arrive);
    x = lerp(x, holeX + 9, toHole);
    x = lerp(x, 0.8 * w, back);
    x += leave * (w + 40 - 0.8 * w);
    const y = lerp(baseY, holeY - 1, toHole - back);
    // Faces left arriving and while fishing (the hole is to the left).
    place(p, x, y, t < 20.6);
    moving(p, (arrive > 0 && arrive < 1) || (toHole > 0 && toHole < 1) || (back > 0 && back < 1) || (leave > 0 && leave < 1));
    // The sled trails behind on its rope until it is parked by the hut.
    const sledX = t < 3.6 ? x + 16 : t < 22.6 ? 0.8 * w + 16 : x + 16;
    place(sled, sledX, baseY + 2);
    rope.setAttribute('d', t < 3.6 || t > 22.6 ? `M${(x + 3).toFixed(1)} ${(y - 8).toFixed(1)} L${(sledX - 7).toFixed(1)} ${(baseY).toFixed(1)}` : '');
    // Hut pops up, then folds away before they go.
    const hutK = easeOut(seg(t, 3.7, 4.5)) * (1 - easeInOut(seg(t, 21.8, 22.6)));
    place(hut, hutX, baseY - 2);
    hut.setAttribute('transform', `${hut.getAttribute('transform')} scale(${hutK.toFixed(3)})`);
    show(hut, hutK > 0.01 ? 1 : 0);
    // The hole opens, glows while fishing, refreezes after they leave.
    const holeK = easeOut(seg(t, 6, 6.8)) * (1 - seg(t, 23, 26));
    place(hole, holeX, holeY);
    show(hole, holeK);
    const rk = (t * 0.6) % 1;
    ripple.setAttribute('transform', `scale(${(1 + rk * 0.8).toFixed(2)})`);
    show(ripple, t > 7 && t < 20.6 ? (1 - rk) * 0.8 : 0);
    // Line from the rod tip down into the hole, twitching now and then.
    if (t > 6.6 && t < 20.6) {
      const tipX = x - 13;
      const tipY = y - 18.6;
      const bob = Math.sin(t * 5) * (Math.sin(t * 0.9) > 0.7 ? 1.6 : 0.3);
      line.setAttribute('d', `M${tipX.toFixed(1)} ${tipY.toFixed(1)} Q${(tipX - 2).toFixed(1)} ${(holeY - 6).toFixed(1)} ${holeX.toFixed(1)} ${(holeY + bob).toFixed(1)}`);
      show(line, 1);
    } else show(line, 0);
    // Two catches: a fish leaps out of the hole and back.
    const jump = [12.4, 17.6].map((t0) => seg(t, t0, t0 + 0.9)).find((k) => k > 0 && k < 1);
    if (jump !== undefined) {
      place(fish, holeX + lerp(-2, 6, jump), holeY - Math.sin(jump * Math.PI) * 15, false, lerp(-50, 60, jump));
      show(fish, 1);
    } else show(fish, 0);
    // A splash as it leaves the water and again as it drops back in.
    const splashK = [12.4, 13.15, 17.6, 18.35].map((t0) => seg(t, t0, t0 + 0.45)).find((k) => k > 0 && k < 1);
    const { splash } = r.current;
    if (splashK !== undefined) {
      [...splash.children].forEach((d, i) => {
        const a = (-150 + i * 40) * (Math.PI / 180);
        d.setAttribute('cx', (holeX + Math.cos(a) * 7 * splashK).toFixed(1));
        d.setAttribute('cy', (holeY + Math.sin(a) * 6 * splashK + 10 * splashK * splashK).toFixed(1));
      });
      show(splash, 1 - splashK);
    } else show(splash, 0);
  });
  return (
    <g clipPath={clip}>
      <g ref={(el) => (r.current.hole = el)} opacity="0">
        <ellipse rx="7.5" ry="3.2" fill="#08223d" stroke="#8fd8ff" strokeWidth="1.2" className="ice-hole" />
        <ellipse cx="-1.5" cy="-0.6" rx="3.5" ry="1" fill="#1b4c78" opacity="0.8" />
        {/* broken ice around the edge */}
        {[[-9, 0.4], [-6.5, -3.2], [6.8, -3], [9.2, 0.6], [4, 3.6], [-4.4, 3.4]].map(([cx, cy]) => (
          <path key={`${cx}`} d={`M${cx - 1.2} ${cy} l1 -1 l1.5 0.3 l-0.4 1.1 z`} fill="#eef7ff" opacity="0.9" />
        ))}
        <ellipse ref={(el) => (r.current.ripple = el)} rx="7.5" ry="3.2" fill="none" stroke="#8fd8ff" strokeWidth="0.7" opacity="0" />
      </g>
      <path ref={(el) => (r.current.line = el)} className="ice-string" opacity="0" />
      <g ref={(el) => (r.current.fish = el)} opacity="0">
        <Fish />
      </g>
      <g ref={(el) => (r.current.splash = el)} opacity="0">
        {[0, 1, 2, 3, 4].map((i) => (
          <circle key={i} r="0.8" fill="#cdeeff" />
        ))}
      </g>
      <g ref={(el) => (r.current.hut = el)} opacity="0">
        <Hut glowId={glowId} />
      </g>
      <path ref={(el) => (r.current.rope = el)} className="ice-string" />
      <g ref={(el) => (r.current.sled = el)}>
        <Sled />
      </g>
      <g ref={(el) => (r.current.p = el)}>
        <Person coat="#f08a3c" hat="#2e4a6b" scarf="#f4c542" rod />
      </g>
    </g>
  );
}

/** A skater's position at time t: a gliding line with a wave, maybe a loop. */
function skaterPath(s, t, w, h) {
  const k = (t - s.t0) / s.dur;
  const dir = s.dir;
  let x = dir > 0 ? lerp(-16, w + 16, k) : lerp(w + 16, -16, k);
  let y = (s.y + s.amp * Math.sin(k * Math.PI * s.waves)) * h;
  if (s.loop) {
    const lk = seg(k, s.loop[0], s.loop[1]);
    if (lk > 0 && lk < 1) {
      const a = easeInOut(lk) * Math.PI * 2;
      x += dir * 12 * Math.sin(a);
      y -= 12 * (1 - Math.cos(a));
    }
  }
  return [x, y];
}

const SKATERS = [
  { t0: 0, dur: 11, y: 0.66, amp: 0.1, waves: 3, dir: 1, coat: '#eef2f6', hat: '#2e96ff', scarf: '#e0524a' },
  { t0: 1.6, dur: 12.5, y: 0.84, amp: 0.06, waves: 2, dir: 1, coat: '#f08a3c', hat: '#ffffff', scarf: '#2e96ff', loop: [0.45, 0.62] },
  { t0: 3.4, dur: 10.5, y: 0.52, amp: 0.12, waves: 2.5, dir: -1, coat: '#e0524a', hat: '#f4c542', scarf: '#f4f7fb' },
  { t0: 5.6, dur: 11.5, y: 0.75, amp: 0.08, waves: 3, dir: 1, coat: '#2a9d8f', hat: '#ffffff', scarf: '#f4c542', loop: [0.3, 0.46] },
];

function SkatingScene({ w, h, clip }) {
  const r = useRef({ trails: SKATERS.map(() => []) });
  useFrames((t) => {
    SKATERS.forEach((s, i) => {
      const el = r.current[`s${i}`];
      const trailEl = r.current[`t${i}`];
      const k = (t - s.t0) / s.dur;
      const trail = r.current.trails[i];
      if (k <= 0 || k >= 1.0) {
        show(el, 0);
      } else {
        const [x, y] = skaterPath(s, t, w, h);
        const [px] = skaterPath(s, t - 0.05, w, h);
        place(el, x, y, x < px, 0);
        show(el, 1);
        trail.push([x + (x < px ? 3 : -3), y + 0.5, t]);
      }
      while (trail.length && t - trail[0][2] > 1.9) trail.shift();
      trailEl.setAttribute('d', trail.length > 1 ? `M${trail.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' L')}` : '');
    });
  });
  return (
    <g clipPath={clip}>
      {SKATERS.map((s, i) => (
        <path key={`t${i}`} ref={(el) => (r.current[`t${i}`] = el)} className="ice-trail" />
      ))}
      {SKATERS.map((s, i) => (
        <g key={`s${i}`} ref={(el) => (r.current[`s${i}`] = el)} opacity="0" className="ice-moving ice-skating">
          <Person coat={s.coat} hat={s.hat} scarf={s.scarf} kind="skater" />
        </g>
      ))}
    </g>
  );
}

// Where the puck goes, and when (seconds into the scene). Two of the targets
// are inside a goal.
const PUCK_PATH = [
  [3, 0.5, 0.62],
  [4.6, 0.58, 0.42],
  [6.2, 0.44, 0.78],
  [7.8, 0.6, 0.7],
  [9.2, 0.705, 0.66, 'goal'],
  [10.4, 0.5, 0.62],
  [12, 0.42, 0.45],
  [13.6, 0.56, 0.84],
  [15.2, 0.4, 0.7],
  [16.6, 0.295, 0.66, 'goal'],
  [17.8, 0.5, 0.62],
  [19.4, 0.6, 0.5],
  [21, 0.46, 0.74],
  [22.4, 0.5, 0.62],
];

const PLAYERS = [
  { team: 'red', coat: '#e0524a', hat: '#ffffff', off: [-16, -8], home: [0.36, 0.5], speed: 105 },
  { team: 'red', coat: '#e0524a', hat: '#ffffff', off: [-30, 12], home: [0.4, 0.82], speed: 80 },
  { team: 'teal', coat: '#2a9d8f', hat: '#ffffff', off: [16, -6], home: [0.64, 0.5], speed: 100 },
  { team: 'teal', coat: '#2a9d8f', hat: '#ffffff', off: [32, 10], home: [0.6, 0.82], speed: 78 },
];

function puckAt(t) {
  let prev = [0, 0.5, 0.62];
  for (const p of PUCK_PATH) {
    if (t < p[0]) {
      const k = easeOut(seg(t, prev[0], p[0]));
      return [lerp(prev[1], p[1], k), lerp(prev[2], p[2], k), null];
    }
    prev = p;
  }
  return [prev[1], prev[2], null];
}

function HockeyScene({ w, h, clip }) {
  const r = useRef({ pos: null, trails: PLAYERS.map(() => []) });
  useFrames((t, dt) => {
    const c = r.current;
    c.pos ??= PLAYERS.map((p, i) => [i < 2 ? -16 : w + 16, p.home[1] * h]);
    const fieldIn = easeOut(seg(t, 0, 1.2)) * (1 - seg(t, 24, 25.5));
    show(c.goals, fieldIn);
    // Goalies glide in to their nets and shuffle with the puck.
    const [pu, pv] = puckAt(t);
    const goalieIn = easeOut(seg(t, 0.3, 2.2));
    const goalieOut = easeInOut(seg(t, 23.4, 25.6));
    const gy = 0.66 * h + (pv - 0.62) * h * 0.25;
    const lx = lerp(-16, 0.295 * w + 9, goalieIn) - goalieOut * (0.295 * w + 30);
    const rx = lerp(w + 16, 0.705 * w - 9, goalieIn) + goalieOut * (w * 0.3 + 30);
    place(c.gl, lx, gy, false);
    place(c.gr, rx, gy, true);
    // Players chase the puck (each to its own spot around it), then leave.
    const leaving = t > 23;
    PLAYERS.forEach((p, i) => {
      const pos = c.pos[i];
      const target = t < 2.4
        ? [p.home[0] * w, p.home[1] * h]
        : leaving
          ? [i < 2 ? -30 : w + 30, p.home[1] * h]
          : [pu * w + p.off[0] + 5 * Math.sin(t * 1.3 + i * 2), pv * h + p.off[1] + 3 * Math.cos(t * 1.1 + i)];
      const dx = target[0] - pos[0];
      const dy = target[1] - pos[1];
      const dist = Math.hypot(dx, dy) || 1;
      const speed = Math.min(dist * 2, leaving ? 150 : p.speed);
      const step = Math.min(dist, speed * dt);
      const prevX = pos[0];
      pos[0] += (dx / dist) * step;
      pos[1] += (dy / dist) * step;
      const el = c[`p${i}`];
      const facingLeft = Math.abs(pos[0] - prevX) > 0.05 ? pos[0] < prevX : (el?.dataset.left === '1');
      if (el) el.dataset.left = facingLeft ? '1' : '0';
      place(el, pos[0], pos[1], facingLeft);
      const trail = c.trails[i];
      if (step > 0.2) trail.push([pos[0], pos[1] + 0.5, t]);
      while (trail.length && t - trail[0][2] > 1.4) trail.shift();
      c[`t${i}`]?.setAttribute('d', trail.length > 1 ? `M${trail.map((q) => `${q[0].toFixed(1)} ${q[1].toFixed(1)}`).join(' L')}` : '');
    });
    place(c.puck, pu * w, pv * h);
    show(c.puck, t > 2.6 && t < 23 ? 1 : 0);
    // A flash in the net when the puck goes in.
    const flash = PUCK_PATH.filter((p) => p[3] === 'goal').map((p) => seg(t, p[0] - 0.1, p[0] + 0.7)).find((k) => k > 0 && k < 1);
    if (flash !== undefined) {
      const goal = PUCK_PATH.find((p) => p[3] === 'goal' && t >= p[0] - 0.1 && t <= p[0] + 0.7);
      place(c.flash, goal[1] * w, 0.66 * h - 6);
      c.flash.setAttribute('transform', `${c.flash.getAttribute('transform')} scale(${(0.6 + flash).toFixed(2)})`);
      show(c.flash, 1 - flash);
    } else show(c.flash, 0);
  });
  const c = r.current;
  return (
    <g clipPath={clip}>
      <g ref={(el) => (c.goals = el)} opacity="0">
        <g transform={`translate(${0.295 * w} ${0.66 * h})`}>
          <Goal color="#e0524a" />
        </g>
        <g transform={`translate(${0.705 * w} ${0.66 * h}) scale(-1 1)`}>
          <Goal color="#2a9d8f" />
        </g>
      </g>
      <circle ref={(el) => (c.flash = el)} r="9" className="ice-goal-flash" opacity="0" />
      {PLAYERS.map((p, i) => (
        <path key={`t${i}`} ref={(el) => (c[`t${i}`] = el)} className="ice-trail" />
      ))}
      <g ref={(el) => (c.puck = el)} opacity="0">
        <ellipse rx="1.9" ry="1.05" fill="#0b0f16" />
        <ellipse cx="-0.5" cy="-0.3" rx="0.8" ry="0.3" fill="#ffffff" opacity="0.35" />
      </g>
      <g ref={(el) => (c.gl = el)} className="ice-moving ice-skating">
        <Person coat="#e0524a" hat="#e0524a" pants="#2b2f3a" kind="goalie" />
      </g>
      <g ref={(el) => (c.gr = el)} className="ice-moving ice-skating">
        <Person coat="#2a9d8f" hat="#2a9d8f" pants="#2b2f3a" kind="goalie" />
      </g>
      {PLAYERS.map((p, i) => (
        <g key={`p${i}`} ref={(el) => (c[`p${i}`] = el)} className="ice-moving ice-skating">
          <Person coat={p.coat} hat={p.coat} pants="#2b2f3a" kind="player" />
        </g>
      ))}
    </g>
  );
}

// The programme, looped while the bar stays frozen.
const SCENES = [
  { id: 'kites', seconds: 19, Scene: KiteScene },
  { id: 'fishing', seconds: 26.5, Scene: FishingScene },
  { id: 'skating', seconds: 18.5, Scene: SkatingScene },
  { id: 'hockey', seconds: 26, Scene: HockeyScene },
  { id: 'rest', seconds: 3, Scene: null },
];

function Programme({ w, h, glowId, clip }) {
  const [i, setI] = useState(0);
  useEffect(() => {
    const id = setTimeout(() => setI((n) => (n + 1) % SCENES.length), SCENES[i].seconds * 1000);
    return () => clearTimeout(id);
  }, [i]);
  const { Scene, id } = SCENES[i];
  return Scene ? (
    <g className="ice-scene" data-scene={id}>
      <Scene key={`${id}-${i}`} w={w} h={h} glowId={glowId} clip={clip} />
    </g>
  ) : null;
}

// ---------------------------------------------------------------------------
// The ice itself
// ---------------------------------------------------------------------------

const NOISE =
  "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='180' height='180'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.012 0.05' numOctaves='3' seed='7' stitchTiles='stitch'/%3E%3CfeColorMatrix values='0 0 0 0 0.85 0 0 0 0 0.93 0 0 0 0 1 0 0 0 0.9 -0.25'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E";

/** A jagged closed outline around the centre: the edge of the unfrozen water. */
function holePath(w, h) {
  const rand = rng(11);
  // Many small teeth with a slow wobble: a wispy frost line, not a saw.
  const n = 140;
  const pts = [];
  for (let i = 0; i < n; i += 1) {
    const a = (i / n) * Math.PI * 2;
    const jag = 1 + (rand() - 0.5) * 0.06 + (i % 2 ? 0.012 : -0.012) + 0.03 * Math.sin(a * 5 + 1.3);
    pts.push([w / 2 + Math.cos(a) * w * 0.62 * jag, h / 2 + Math.sin(a) * h * 0.9 * jag]);
  }
  return `M${pts.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(' L')} Z`;
}

/** Cracks in the ice: jagged lines with a branch or two, fixed per width. */
function crackPaths(w, h) {
  const rand = rng(5);
  const line = (pts) => {
    let d = '';
    for (let i = 0; i < pts.length - 1; i += 1) {
      const [x0, y0] = pts[i];
      const [x1, y1] = pts[i + 1];
      const steps = 6;
      for (let s = i === 0 ? 0 : 1; s <= steps; s += 1) {
        const k = s / steps;
        const jx = s && s < steps ? (rand() - 0.5) * 4 : 0;
        const jy = s && s < steps ? (rand() - 0.5) * 3 : 0;
        d += `${d ? ' L' : 'M'}${(lerp(x0, x1, k) * w + jx).toFixed(1)} ${(lerp(y0, y1, k) * h + jy).toFixed(1)}`;
      }
    }
    return d;
  };
  return [
    line([[0.6, 0.38], [0.76, 0.2], [0.97, 0.03]]),
    line([[0.76, 0.2], [0.82, 0.34], [0.99, 0.4]]),
    line([[0.33, 1], [0.31, 0.72], [0.28, 0.5]]),
    line([[0.53, 0], [0.55, 0.22], [0.58, 0.4]]),
    line([[0, 0.5], [0.06, 0.48], [0.12, 0.55]]),
    line([[0.18, 0.95], [0.2, 0.82]]),
  ];
}

/**
 * The chat bar freezing into a frozen lake, after the idle prompt box on
 * Google AI Studio's start screen. Frost creeps in from the edges until the
 * box is ice, then little scenes play on it in turn: kites flown above the
 * bar, ice fishing from a hut, skaters leaving trails, a game of hockey.
 *
 * Original drawings; the idea and sequence follow AI Studio. Shown while the
 * bar sits idle (it melts the moment the reader hovers, focuses or types)
 * and while it is locked waiting for an answer. Purely decorative: hidden
 * from assistive tech, never takes clicks.
 */
function IceBar({ active, delay = IDLE_DELAY_MS }) {
  const phase = useIcePhase(active, delay);
  if (phase === 'off') return null;
  return <Ice phase={phase} />;
}

function Ice({ phase }) {
  const ref = useRef(null);
  const { w, h } = useSize(ref);
  const uid = useId().replace(/:/g, '');
  const [frozen, setFrozen] = useState(false);
  const reduced = useMemo(() => window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches ?? false, []);
  useEffect(() => {
    if (reduced) {
      setFrozen(true);
      return undefined;
    }
    const id = setTimeout(() => setFrozen(true), FREEZE_MS);
    return () => clearTimeout(id);
  }, [reduced]);

  const hole = useMemo(() => (w ? holePath(w, h) : ''), [w, h]);
  const cracks = useMemo(() => (w ? crackPaths(w, h) : []), [w, h]);
  const sparkles = useMemo(() => {
    const rand = rng(3);
    return Array.from({ length: 14 }, () => [0.56 + rand() * 0.08, 0.12 + rand() * 0.3, 0.4 + rand() * 0.6]);
  }, []);
  const origin = { transformOrigin: `${w / 2}px ${h / 2}px` };

  return (
    <div ref={ref} className="ice" data-phase={phase} data-frozen={frozen || undefined} data-testid="ice-bar" aria-hidden="true">
      {w > 0 && (
        <>
          <svg className="ice-sheet" width={w} height={h} viewBox={`0 0 ${w} ${h}`}>
            <defs>
              <linearGradient id={`${uid}-ice`} x1="0" y1="0" x2="1" y2="1">
                <stop offset="0" className="ice-stop-a" />
                <stop offset="0.55" className="ice-stop-b" />
                <stop offset="1" className="ice-stop-c" />
              </linearGradient>
              <radialGradient id={`${uid}-edge`} cx="50%" cy="50%" r="75%">
                <stop offset="0.6" stopColor="#ffffff" stopOpacity="0" />
                <stop offset="1" stopColor="#e6f4ff" stopOpacity="0.55" />
              </radialGradient>
              <filter id={`${uid}-soft`} x="-10%" y="-50%" width="120%" height="200%">
                <feGaussianBlur stdDeviation="2.2" />
              </filter>
              <mask id={`${uid}-mask`} maskUnits="userSpaceOnUse" x="0" y="0" width={w} height={h}>
                <rect width={w} height={h} fill="#fff" />
                {!reduced && <path d={hole} fill="#000" className="ice-hole-shape" style={origin} />}
              </mask>
            </defs>
            <g mask={`url(#${uid}-mask)`}>
              <rect width={w} height={h} fill={`url(#${uid}-ice)`} className="ice-body" />
              {/* One noise image stretched over the sheet (no tile seams): it
                  reads as streaks in the ice. */}
              <image href={NOISE} width={w} height={h} preserveAspectRatio="none" className="ice-grain" />
              <rect width={w} height={h} fill={`url(#${uid}-edge)`} />
              {cracks.map((d) => (
                <path key={d} d={d} className="ice-crack" />
              ))}
              {sparkles.map(([x, y, o], i) => (
                <circle key={i} cx={x * w} cy={y * h} r="0.8" fill="#eaf6ff" opacity={o} />
              ))}
              {/* Frost ferns in the top-right corner. */}
              <g transform={`translate(${w - 8} 6) scale(-1 1)`} className="ice-fern">
                <path d="M0 0 Q14 4 24 16 M6 2 L8 -2 M6 2 L2 6 M12 5 L15 0 M12 5 L8 10 M18 9 L23 6 M18 9 L15 14 M0 0 Q3 9 1 18 M1 8 L5 10 M1 13 L-2 16" />
              </g>
            </g>
            {/* The freezing edge: a bright, soft rim that closes in. */}
            {!reduced && (
              <g className="ice-rim" style={origin}>
                <path d={hole} className="ice-rim-glow" filter={`url(#${uid}-soft)`} />
                <path d={hole} className="ice-rim-line" />
              </g>
            )}
          </svg>
          {frozen && !reduced && (
            <svg className="ice-stage" width={w} height={h} viewBox={`0 0 ${w} ${h}`}>
              <defs>
                {/* The bar's own outline: anyone walking or skating out of it
                    vanishes at its edge. */}
                <clipPath id={`${uid}-box`}>
                  <rect width={w} height={h} rx="28" ry="28" />
                </clipPath>
                <radialGradient id={`${uid}-lantern`}>
                  <stop offset="0" stopColor="#ffd27a" stopOpacity="0.55" />
                  <stop offset="1" stopColor="#ffd27a" stopOpacity="0" />
                </radialGradient>
              </defs>
              <Programme w={w} h={h} glowId={`${uid}-lantern`} clip={`url(#${uid}-box)`} />
            </svg>
          )}
        </>
      )}
    </div>
  );
}

export default IceBar;
