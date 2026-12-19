import { useEffect, useRef } from 'react';

// Layout on a 1000 x 300 board: question -> embed -> router -> 3 shards ->
// merge -> answer. Boxes are 120 wide; shards stack at y 60 / 150 / 240.
const BOX_W = 120;
const BOX_H = 64;
const MID = 150;
const SHARD_Y = [60, 150, 240];
const COL = { question: 20, embed: 190, router: 360, shard: 530, merge: 700, answer: 870 };

const right = (col) => COL[col] + BOX_W;
const curve = (x1, y1, x2, y2) => {
  const mx = (x1 + x2) / 2;
  return `M${x1} ${y1} C${mx} ${y1} ${mx} ${y2} ${x2} ${y2}`;
};

const EDGES = {
  qe: `M${right('question')} ${MID} H${COL.embed}`,
  er: `M${right('embed')} ${MID} H${COL.router}`,
  rs: SHARD_Y.map((y) => curve(right('router'), MID, COL.shard, y)),
  sm: SHARD_Y.map((y) => curve(right('shard'), y, COL.merge, MID)),
  ma: `M${right('merge')} ${MID} H${COL.answer}`,
};

// Which edges carry packets in each step (0 Embed, 1 Scatter, 2 Merge, 3 Answer).
const STEP_EDGES = [[EDGES.qe], [EDGES.er, ...EDGES.rs], EDGES.sm, [EDGES.ma]];
// Which boxes are lit in each step.
const STEP_BOXES = [['question', 'embed'], ['router', 'shard'], ['shard', 'merge'], ['merge', 'answer']];

const EMBED_BARS = [0.55, 0.9, 0.35, 0.75, 1];

/**
 * A packet of light travelling along an SVG path. Positioned each frame with
 * getPointAtLength (works on every browser that draws the SVG, unlike CSS
 * offset-path on SVG elements). Restarts when its key changes.
 */
function Packet({ d, duration = 1100, delay = 0 }) {
  const pathRef = useRef(null);
  const dotRef = useRef(null);
  useEffect(() => {
    const path = pathRef.current;
    const dot = dotRef.current;
    if (!path?.getTotalLength || !dot) return undefined;
    const length = path.getTotalLength();
    let raf;
    let start;
    const ease = (t) => 1 - (1 - t) ** 3;
    const frame = (now) => {
      start ??= now + delay;
      const t = Math.min(1, Math.max(0, (now - start) / duration));
      const p = path.getPointAtLength(length * ease(t));
      dot.setAttribute('cx', p.x);
      dot.setAttribute('cy', p.y);
      dot.setAttribute('opacity', t <= 0 ? 0 : t < 0.92 ? 1 : (1 - t) / 0.08);
      if (t < 1) raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [d, duration, delay]);
  return (
    <>
      <path ref={pathRef} d={d} fill="none" stroke="none" />
      <circle ref={dotRef} r="5" className="pipe-packet" opacity="0" />
    </>
  );
}

function Box({ x, y = MID, title, sub, lit, done, children }) {
  return (
    <g className="pipe-box" data-lit={lit || undefined} data-done={done || undefined}>
      <rect x={x} y={y - BOX_H / 2} width={BOX_W} height={BOX_H} rx="14" className="pipe-box-frame" />
      <text x={x + 14} y={y - 6} className="pipe-title">
        {title}
      </text>
      <text x={x + 14} y={y + 14} className="pipe-sub">
        {sub}
      </text>
      {children}
    </g>
  );
}

/**
 * The question's journey through the system, one step at a time, in step
 * with the "How it works" cards below it. `step` -1 shows everything at rest.
 */
function PipelineDiagram({ step, animate }) {
  const lit = (box) => step >= 0 && STEP_BOXES[step].includes(box);
  const done = (box) => step >= 0 && STEP_BOXES.slice(0, step).flat().includes(box) && !lit(box);
  const edgeOn = (d) => step >= 0 && STEP_EDGES[step].includes(d);

  return (
    <svg
      viewBox="0 0 1000 300"
      className="pipe h-auto w-full min-w-[720px]"
      role="img"
      aria-label="A question is embedded, sent by the router to three shards in parallel, the results are merged, and the top passages are used to write a cited answer."
    >
      {/* Edges: faint at rest, flowing while their step runs. */}
      {[EDGES.qe, EDGES.er, ...EDGES.rs, ...EDGES.sm, EDGES.ma].map((d) => (
        <path key={d} d={d} className="pipe-edge" data-on={edgeOn(d) || undefined} />
      ))}

      <Box x={COL.question} title="Question" sub="“What is theft?”" lit={lit('question')} done={done('question')} />

      <Box x={COL.embed} title="Embed" sub="384-d vector" lit={lit('embed')} done={done('embed')}>
        <g transform={`translate(${COL.embed + 68} ${MID - 7})`}>
          {EMBED_BARS.map((h, i) => (
            <rect
              key={i}
              x={i * 8}
              y={-12 * h}
              width="5"
              height={12 * h}
              rx="1.5"
              className="pipe-bar"
              style={{ animationDelay: `${i * 70}ms` }}
            />
          ))}
        </g>
      </Box>

      <Box x={COL.router} title="Router" sub="scatter to all" lit={lit('router')} done={done('router')} />

      {SHARD_Y.map((y, i) => (
        <Box key={y} x={COL.shard} y={y} title={`Shard ${i}`} sub="C++ vector scan" lit={lit('shard')} done={done('shard')} />
      ))}

      <Box x={COL.merge} title="Merge" sub="dedupe · top 6" lit={lit('merge')} done={done('merge')} />

      <Box x={COL.answer} title="Answer" sub="" lit={lit('answer')} done={done('answer')}>
        <g className="pipe-cites" data-on={step === 3 || step < 0 || undefined}>
          {[1, 2, 3].map((n, i) => (
            <g key={n} transform={`translate(${COL.answer + 14 + i * 28} ${MID + 4})`} style={{ transitionDelay: `${250 + i * 120}ms` }}>
              <rect width="22" height="18" rx="5" className="pipe-cite" />
              <text x="11" y="13" textAnchor="middle" className="pipe-cite-text">
                {n}
              </text>
            </g>
          ))}
        </g>
      </Box>

      {/* Packets for the running step; keyed by step so they restart. */}
      {animate &&
        step >= 0 &&
        STEP_EDGES[step].map((d, i) => (
          <Packet key={`${step}-${d}`} d={d} delay={step === 1 && i > 0 ? 450 : 80} duration={step === 1 && i === 0 ? 500 : 1000} />
        ))}
    </svg>
  );
}

// Where each step happens, as a fraction of the diagram's width, so a
// narrow screen can scroll the running step into view.
export const STEP_FOCUS = [0.165, 0.505, 0.675, 0.845];

export default PipelineDiagram;
