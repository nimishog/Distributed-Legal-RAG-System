import { useEffect, useMemo, useState } from 'react';
import { useInView, usePrefersReducedMotion, useStages } from '../../lib/useInView';

// A simplified consistent-hash ring: 3 shards at fixed points, 12 passages
// around it. Each passage is stored on the first shard clockwise from it
// (primary) and the next one (replica): replication factor 2, as in the real
// router. The real ring gives each shard 50 points, so its arcs interleave.
const SHARDS = [0, 120, 240]; // degrees, clockwise from the top
const PASSAGES = Array.from({ length: 12 }, (_, i) => i * 30 + 15);
const RF = 2;
const CX = 170;
const CY = 170;
const R = 118;

const point = (deg, r = R) => {
  const rad = ((deg - 90) * Math.PI) / 180;
  return [CX + r * Math.cos(rad), CY + r * Math.sin(rad)];
};

function owners(deg) {
  const primary = SHARDS.findIndex((s) => s >= deg);
  const first = primary === -1 ? 0 : primary;
  return Array.from({ length: RF }, (_, k) => (first + k) % SHARDS.length);
}

// The autoplay story: all up, one shard down (still complete), all up, two
// down (some passages unreachable: the result is flagged partial).
const SCENES = [[], [1], [], [0, 2]];
const SCENE_MS = [2600, 4200, 2200, 4200];

function ShardRing() {
  const [ref, inView] = useInView(0.4);
  const reduced = usePrefersReducedMotion();
  // Once the reader toggles a shard, the demo is theirs: autoplay stops.
  const [manual, setManual] = useState(null);
  const [scene] = useStages(SCENE_MS, inView && !reduced && manual === null);
  const down = manual ?? SCENES[scene];

  const passages = useMemo(
    () =>
      PASSAGES.map((deg) => {
        const own = owners(deg);
        return { deg, own, reachable: own.some((s) => !down.includes(s)) };
      }),
    [down]
  );
  const reachable = passages.filter((p) => p.reachable).length;
  const partial = down.length >= RF;

  const toggle = (s) => {
    const current = manual ?? SCENES[scene];
    setManual(current.includes(s) ? current.filter((x) => x !== s) : [...current, s].sort());
  };

  // Reset to autoplay when it scrolls out of view and back.
  useEffect(() => {
    if (!inView) setManual(null);
  }, [inView]);

  return (
    <div ref={ref} className="grid items-center gap-10 lg:grid-cols-[minmax(0,340px)_1fr] lg:gap-16">
      <svg viewBox="0 0 340 340" className="hashring mx-auto w-full max-w-[340px]" role="img" aria-label={`${reachable} of 12 passages reachable with ${down.length} of 3 shards down`}>
        <circle cx={CX} cy={CY} r={R} className="hashring-track" />

        {/* Each passage's two copies: a line to each shard holding it. */}
        {passages.map(({ deg, own }) =>
          own.map((s) => {
            const [x1, y1] = point(deg);
            const [x2, y2] = point(SHARDS[s]);
            return (
              <line
                key={`${deg}-${s}`}
                x1={x1}
                y1={y1}
                x2={x2}
                y2={y2}
                className="hashring-link"
                data-down={down.includes(s) || undefined}
              />
            );
          })
        )}

        {passages.map(({ deg, reachable: ok }) => {
          const [x, y] = point(deg);
          return <circle key={deg} cx={x} cy={y} r="6.5" className="hashring-passage" data-lost={!ok || undefined} />;
        })}

        {SHARDS.map((deg, s) => {
          const [x, y] = point(deg);
          const off = down.includes(s);
          return (
            <g key={s} className="hashring-shard" data-down={off || undefined} transform={`translate(${x} ${y})`}>
              <circle r="22" className="hashring-shard-dot" />
              <text y="5" textAnchor="middle" className="hashring-shard-label">
                S{s}
              </text>
            </g>
          );
        })}
      </svg>

      <div>
        <p className="text-sm text-ink-500 dark:text-ink-400">Try it: take shards down.</p>
        <div className="mt-3 flex flex-wrap gap-2">
          {SHARDS.map((_, s) => {
            const off = down.includes(s);
            return (
              <button
                key={s}
                type="button"
                onClick={() => toggle(s)}
                aria-pressed={off}
                className={`focus-ring inline-flex items-center gap-2 rounded-xl px-4 py-2 text-sm font-medium transition-[background-color,color,transform] duration-200 active:scale-[0.97] ${
                  off
                    ? 'bg-red-500/10 text-red-700 hover:bg-red-500/15 dark:text-red-300'
                    : 'bg-ink-100 text-ink-950 hover:bg-ink-200 dark:bg-ink-850 dark:text-white dark:hover:bg-ink-800'
                }`}
              >
                <span className={`h-2 w-2 rounded-full transition-colors duration-300 ${off ? 'bg-red-500' : 'bg-emerald-500'}`} />
                Shard {s} {off ? 'down' : 'up'}
              </button>
            );
          })}
        </div>

        <dl className="mt-8 grid grid-cols-2 gap-4">
          <div className="rounded-2xl bg-ink-50 p-5 dark:bg-ink-900">
            <dt className="text-sm text-ink-500 dark:text-ink-400">Passages reachable</dt>
            <dd className="mt-1 font-mono text-3xl tabular-nums tracking-[-0.02em] text-ink-950 dark:text-white">
              {reachable}
              <span className="text-ink-400 dark:text-ink-500"> / 12</span>
            </dd>
          </div>
          <div className="rounded-2xl bg-ink-50 p-5 dark:bg-ink-900">
            <dt className="text-sm text-ink-500 dark:text-ink-400">Search result</dt>
            <dd
              className={`mt-1 text-3xl font-medium tracking-[-0.02em] transition-colors duration-300 ${
                partial ? 'text-red-600 dark:text-red-400' : 'text-ink-950 dark:text-white'
              }`}
            >
              {partial ? 'Partial' : 'Complete'}
            </dd>
          </div>
        </dl>
        <p className="mt-5 max-w-lg text-sm leading-relaxed text-ink-600 dark:text-ink-300" aria-live="polite">
          {down.length === 0 && 'Every passage is stored on two shards, its primary and the next one around the ring.'}
          {down.length === 1 && 'One shard is down, but every passage still has a copy on another shard: the answer is unchanged.'}
          {down.length >= RF &&
            'With two shards down, some passages lose both copies. The router still answers, and flags the result as partial so it is never cached.'}
        </p>
        <p className="mt-4 text-xs text-ink-500 dark:text-ink-400">
          Simplified: one point per shard and 12 passages. The real ring gives each shard 50 points and holds the full corpus.
        </p>
      </div>
    </div>
  );
}

export default ShardRing;
