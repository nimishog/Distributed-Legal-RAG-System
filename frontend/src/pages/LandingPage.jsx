import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { APP_NAME, LogoMark, ThemeToggle, Wordmark } from '../components/Brand';
import {
  ArrowRightIcon,
  ChevronLeftIcon,
  ChevronRightIcon,
  PauseIcon,
  PlayIcon,
  CloudIcon,
  GaugeIcon,
  NetworkIcon,
  QuoteIcon,
  ShieldIcon,
  ZapIcon,
  ExternalLinkIcon,
} from '../components/icons';
import { DOC_SECTIONS, LINKS } from '../config/links';
import { Link } from '../lib/router';
import { useTypewriterLoop } from '../lib/useTypewriter';
import { useInView, usePrefersReducedMotion, useStages } from '../lib/useInView';
import PipelineDiagram, { STEP_FOCUS } from '../components/landing/PipelineDiagram';
import ShardRing from '../components/landing/ShardRing';

// The hero line: a fixed prefix, then taglines that are typed, deleted and
// replaced in turn. Each one names something the system actually does.
export const HERO_PREFIX = 'Legal research, ';
export const HERO_PHRASES = [
  'grounded in the source.',
  'with citations you can check.',
  'searched across sharded C++ nodes.',
  'still answering when a shard fails.',
  'scaled to zero when idle.',
];
// What screen readers announce (the animation itself is hidden from them).
export const HERO_TEXT = HERO_PREFIX + HERO_PHRASES[0];

const FEATURES = [
  {
    icon: QuoteIcon,
    title: 'Answers with citations',
    body: 'Answers cite numbered passages from the Victorian Criminal Charge Book; open any citation to read the source. Questions it does not cover still get an answer, clearly marked as general and uncited.',
  },
  {
    icon: NetworkIcon,
    title: 'Sharded vector search',
    body: 'C++ shard nodes are searched in parallel. A router merges their results and keeps the best matches.',
  },
  {
    icon: ShieldIcon,
    title: 'Keeps working when a shard fails',
    body: 'Consistent hashing stores every chunk on two shards, so losing one still covers the whole corpus. Incomplete results are flagged.',
  },
  {
    icon: CloudIcon,
    title: 'Scales to zero',
    body: 'In production every tier runs on AWS Lambda. When nobody is asking, compute costs nothing.',
  },
  {
    icon: ZapIcon,
    title: 'Answer cache',
    body: 'Repeated questions are answered from an in-memory and DynamoDB cache, skipping search and generation entirely.',
  },
  {
    icon: GaugeIcon,
    title: 'Measured, not guessed',
    body: 'Benchmarked on legal-rag-bench: the right passage is in the top 5 for 72% of questions, and search was load-tested at 2,000 req/s on AWS. Every experiment is written up in the docs.',
    href: LINKS.retrieval,
  },
];

const STEPS = [
  {
    title: 'Embed',
    body: 'The LLM drafts a passage that would answer your question; both become one 384-dimension vector (snowflake-arctic-embed-s, fine-tuned on the corpus).',
  },
  { title: 'Scatter', body: 'The router sends it to every shard at once.' },
  { title: 'Merge', body: 'Results are de-duplicated and ranked; the top passages are kept.' },
  {
    title: 'Answer',
    body: 'The LLM answers from those passages, citing each one it uses. If none answers the question, it says so and gives a general answer.',
  },
];

const STATS = [
  { value: '3', label: 'search shards' },
  { value: '2×', label: 'replication' },
  { value: '384-d', label: 'embeddings' },
  { value: '$0', label: 'compute when idle' },
];

function External({ href, children, className = '' }) {
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className}>
      {children}
    </a>
  );
}

// Where the caret goes: right after the last visible non-space character.
// After a typed space it would sit one space-width away, or at the start of
// the next line when that space ends a line.
export function caretIndex(line, count) {
  let i = Math.min(count, line.length);
  while (i > 0 && /\s/.test(line[i - 1])) i -= 1;
  return i;
}

/**
 * One line, one span per character. The DOM structure is identical on every
 * frame: typing or deleting only toggles one character's visibility. Widths,
 * line breaks and the gradient (which spans the whole tagline) therefore
 * cannot move while the text animates.
 */
const HeroChars = memo(function HeroChars({ line, count }) {
  const char = (i) => (
    <span key={i} data-i={i} className={i < count ? undefined : 'invisible'}>
      {line[i]}
    </span>
  );
  const split = HERO_PREFIX.length;
  const indices = [...line].map((_, i) => i);
  return (
    <>
      {indices.slice(0, split).map(char)}
      <span className="hero-accent">{indices.slice(split).map(char)}</span>
    </>
  );
});

/**
 * The caret is an overlay, not part of the text: it is moved (transform only)
 * to the right edge of the last visible character, so it always sits on that
 * character's line with no gap and can never affect wrapping. Solid while
 * typing or deleting, blinking only while a finished line is shown.
 */
function HeroCaret({ rootRef, line, count, blink }) {
  const caretRef = useRef(null);
  const at = caretIndex(line, count);

  const place = useCallback(() => {
    const root = rootRef.current;
    const caret = caretRef.current;
    if (!root || !caret) return;
    const anchor = root.querySelector(`[data-i="${Math.max(at - 1, 0)}"]`);
    if (!anchor) return;
    // Sub-pixel rects, not offsetLeft/offsetWidth: those round to whole
    // pixels, which made the caret wobble up to ±0.7 px against the text.
    const fontSize = parseFloat(getComputedStyle(root).fontSize) || 16;
    const rootBox = root.getBoundingClientRect();
    const box = anchor.getBoundingClientRect();
    const x = (at === 0 ? box.left : box.right) - rootBox.left;
    const y = box.top - rootBox.top + fontSize * 0.12;
    caret.style.transform = `translate3d(${x}px, ${y}px, 0)`;
  }, [rootRef, at]);

  // Before paint, so the caret never shows in a stale position.
  useLayoutEffect(place, [place, line]);

  // Re-place when the layout changes underneath: resize, or the web font
  // finishing loading (it changes every character's width).
  const placeRef = useRef(place);
  placeRef.current = place;
  useEffect(() => {
    const replace = () => placeRef.current();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(replace) : null;
    if (ro && rootRef.current) ro.observe(rootRef.current);
    document.fonts?.ready?.then(replace);
    window.addEventListener('resize', replace);
    return () => {
      ro?.disconnect();
      window.removeEventListener('resize', replace);
    };
  }, [rootRef]);

  return (
    <span
      ref={caretRef}
      data-testid="hero-caret"
      data-at={at}
      className={`pointer-events-none absolute left-0 top-0 h-[0.85em] w-[3px] rounded-sm bg-azure-500 will-change-transform ${
        blink ? 'animate-blink' : ''
      }`}
    />
  );
}

function TypewriterHeadline() {
  const { index, count, idle } = useTypewriterLoop(HERO_PREFIX, HERO_PHRASES);
  const line = HERO_PREFIX + HERO_PHRASES[index];
  const typedRef = useRef(null);

  return (
    <h1
      aria-label={HERO_TEXT}
      className="grid text-balance text-5xl font-medium leading-[1.04] tracking-[-0.035em] text-ink-950 dark:text-white sm:text-6xl lg:text-[4.25rem]"
    >
      {/* Every full line sits invisibly in the same grid cell, rendered the
          same way as the animated one, so the heading is always as tall as the
          longest tagline and nothing below jumps. */}
      {HERO_PHRASES.map((phrase) => (
        <span key={phrase} className="invisible col-start-1 row-start-1" aria-hidden="true">
          <HeroChars line={HERO_PREFIX + phrase} count={Infinity} />
        </span>
      ))}
      <span
        ref={typedRef}
        className="relative col-start-1 row-start-1"
        aria-hidden="true"
        data-testid="hero-typed"
        data-typed={line.slice(0, count)}
      >
        <HeroChars line={line} count={count} />
        <HeroCaret rootRef={typedRef} line={line} count={count} blink={idle} />
      </span>
    </h1>
  );
}

const PREVIEW_ANSWER = [
  'That the accused dishonestly appropriated property belonging to another, intending to permanently deprive the other of it',
  { cite: 1 },
  '. Each element must be proved beyond reasonable doubt',
  { cite: 2 },
];
const PREVIEW_SOURCES = ['Theft: elements of the offence', 'Directions on dishonesty'];

// Stages of the loop, and how long each lasts (ms): 0 empty, 1 question,
// 2 searching the shards, 3 answer streaming, 4 sources (held), 5 fading out.
const PREVIEW_MS = [450, 800, 1700, 1900, 4200, 500];
const FINAL = 4;

function Cite({ n, shown, delay }) {
  return (
    <span
      className={`inline-block rounded bg-azure-500/15 px-1.5 py-0.5 font-mono text-[11px] text-azure-700 transition-[opacity,transform] duration-300 ease-out dark:text-azure-200 ${
        shown ? 'scale-100 opacity-100' : 'scale-75 opacity-0'
      }`}
      style={{ transitionDelay: shown ? `${delay}ms` : '0ms' }}
    >
      {n}
    </span>
  );
}

/**
 * The hero's example chat, played as a loop while it is on screen: the
 * question arrives, the three shards are searched, the answer streams in
 * with its citations, then the sources. Off screen, with reduced motion, or
 * without IntersectionObserver it shows the finished exchange.
 */
function ProductPreview() {
  const [ref, inView] = useInView(0.3);
  const reduced = usePrefersReducedMotion();
  const playing = inView && !reduced;
  const [stage] = useStages(PREVIEW_MS, playing, 0);
  const at = playing ? stage : FINAL;
  const leaving = at === 5;
  const show = (from) => at >= from && !leaving;

  let wordIndex = 0;
  return (
    <div ref={ref} className="relative animate-fade-in-up [animation-delay:200ms]">
      <div className="absolute -inset-8 -z-10 rounded-[2.5rem] bg-[radial-gradient(60%_50%_at_30%_100%,rgb(46_150_255/0.22),transparent_70%),radial-gradient(50%_45%_at_85%_90%,rgb(139_92_246/0.16),transparent_70%)] blur-2xl" />
      <div className="overflow-hidden rounded-2xl border border-ink-200 bg-white shadow-2xl shadow-ink-900/10 dark:border-ink-800 dark:bg-ink-900 dark:shadow-black/50">
        <div className="flex items-center justify-between border-b border-ink-200 px-4 py-3 dark:border-ink-800">
          <div className="flex gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-ink-300 dark:bg-ink-700" />
            <span className="h-2.5 w-2.5 rounded-full bg-ink-300 dark:bg-ink-700" />
            <span className="h-2.5 w-2.5 rounded-full bg-ink-300 dark:bg-ink-700" />
          </div>
          <span className="text-[11px] font-medium uppercase tracking-wider text-ink-400">Illustrative example</span>
        </div>
        <div className="space-y-5 p-5 text-sm">
          <div
            className={`ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-ink-100 px-4 py-2.5 text-ink-800 transition-[opacity,transform] duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] dark:bg-ink-800 dark:text-ink-100 ${
              show(1) ? 'translate-y-0 opacity-100' : 'translate-y-2 opacity-0'
            }`}
          >
            What must the prosecution prove for theft?
          </div>
          <div className="flex gap-3">
            <LogoMark className="mt-0.5 h-7 w-7 text-ink-950 dark:text-white" />
            {/* The status and the answer share one slot, so nothing jumps. */}
            <div className="relative min-w-0 flex-1">
              <div
                className={`absolute inset-x-0 top-0 transition-opacity duration-300 ${at === 2 ? 'opacity-100' : 'opacity-0'}`}
                aria-hidden={at !== 2}
              >
                <p className="shimmer-text status-label-in w-fit font-medium leading-relaxed">Searching 3 shards in parallel</p>
                <div className="mt-2.5 flex gap-1.5">
                  {[0, 1, 2].map((i) => (
                    <span
                      key={i}
                      className={`rounded-md px-2 py-0.5 font-mono text-[10.5px] transition-colors duration-300 ${
                        at === 2 ? 'preview-shard bg-azure-500/15 text-azure-700 dark:text-azure-200' : 'bg-ink-100 text-ink-500 dark:bg-ink-800'
                      }`}
                      style={{ animationDelay: `${i * 160}ms` }}
                    >
                      shard {i}
                    </span>
                  ))}
                </div>
              </div>
              <p className="leading-relaxed text-ink-700 dark:text-ink-300">
                {PREVIEW_ANSWER.map((part) => {
                  if (typeof part !== 'string') {
                    const delay = wordIndex * 28;
                    return <Cite key={`c${part.cite}`} n={part.cite} shown={show(3)} delay={delay} />;
                  }
                  return part.split(/(\s+)/).map((w, i) => {
                    if (!w.trim()) return w;
                    const delay = wordIndex++ * 28;
                    return (
                      <span
                        key={`${wordIndex}-${i}`}
                        className={`transition-opacity duration-300 ${show(3) ? 'opacity-100' : 'opacity-0'}`}
                        style={{ transitionDelay: show(3) ? `${delay}ms` : '0ms' }}
                      >
                        {w}
                      </span>
                    );
                  });
                })}
              </p>
            </div>
          </div>
          <div
            className={`rounded-xl border border-ink-200 p-3 transition-[opacity,transform] duration-500 ease-[cubic-bezier(0.22,1,0.36,1)] dark:border-ink-800 ${
              show(4) ? 'translate-y-0 opacity-100' : 'translate-y-2 opacity-0'
            }`}
          >
            <div className="mb-2 text-[11px] font-medium uppercase tracking-wider text-ink-400">Sources</div>
            {PREVIEW_SOURCES.map((t, i) => (
              <div
                key={t}
                className={`flex items-center gap-2 py-1 text-xs text-ink-600 transition-[opacity,transform] duration-500 dark:text-ink-400 ${
                  show(4) ? 'translate-x-0 opacity-100' : '-translate-x-1 opacity-0'
                }`}
                style={{ transitionDelay: show(4) ? `${150 + i * 120}ms` : '0ms' }}
              >
                <span className="inline-flex h-4 w-4 items-center justify-center rounded bg-azure-500 font-mono text-[10px] font-semibold text-ink-950">
                  {i + 1}
                </span>
                {t}
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

const STEP_MS = [2600, 2600, 2600, 3200];

/**
 * "How it works": the animated pipeline and the four step cards, in step.
 * Plays while on screen; clicking a card jumps to that step.
 */
function HowItWorks() {
  const [ref, inView] = useInView(0.3);
  const reduced = usePrefersReducedMotion();
  // The reader can pause; arrows and cards pause too, so a chosen step stays.
  // With reduced motion it starts paused: playing is then the reader's choice.
  const [paused, setPaused] = useState(reduced);
  const playing = inView && !paused;
  const [step, setStep] = useStages(STEP_MS, playing, 0);
  const shown = inView || paused ? step : -1;

  const go = (next) => {
    setPaused(true);
    setStep((next + STEPS.length) % STEPS.length);
  };

  // On a narrow screen the diagram scrolls sideways: keep the running step
  // in view, gliding to it as the steps advance.
  const scrollerRef = useRef(null);
  useEffect(() => {
    const el = scrollerRef.current;
    if (!el || shown < 0 || el.scrollWidth <= el.clientWidth + 1) return;
    const target = STEP_FOCUS[shown] * el.scrollWidth - el.clientWidth / 2;
    el.scrollTo?.({ left: Math.max(0, target), behavior: 'smooth' });
  }, [shown]);

  const control =
    'focus-ring inline-flex h-10 w-10 items-center justify-center rounded-full text-ink-700 transition-[background-color,color,transform] duration-200 hover:bg-ink-200 hover:text-ink-950 active:scale-[0.94] dark:text-ink-300 dark:hover:bg-ink-800 dark:hover:text-white';

  return (
    <div ref={ref}>
      <div ref={scrollerRef} className="scrollbar-thin -mx-5 mt-12 overflow-x-auto px-5 sm:mx-0 sm:px-0">
        <div className="rounded-[1.75rem] bg-ink-50 p-4 sm:p-6 dark:bg-[#0e0f12]">
          <PipelineDiagram step={shown} animate={inView && !reduced} />
        </div>
      </div>

      <div className="mt-4 flex items-center justify-between gap-4">
        <p className="min-w-0 text-sm text-ink-600 dark:text-ink-300" aria-live="polite">
          <span className="font-mono text-ink-400 dark:text-ink-500">
            {String(step + 1).padStart(2, '0')} / {String(STEPS.length).padStart(2, '0')}
          </span>
          <span className="ml-3 font-medium text-ink-950 dark:text-white">{STEPS[step].title}</span>
        </p>
        <div
          className="flex shrink-0 items-center gap-1 rounded-full bg-ink-100 p-1 dark:bg-ink-900"
          role="group"
          aria-label="Animation controls"
        >
          <button type="button" className={control} onClick={() => go(step - 1)} aria-label="Previous step">
            <ChevronLeftIcon className="h-[18px] w-[18px]" />
          </button>
          <button
            type="button"
            className={`${control} bg-white text-ink-950 shadow-sm hover:bg-white dark:bg-white dark:text-ink-950 dark:hover:bg-ink-200 dark:hover:text-ink-950`}
            onClick={() => setPaused((p) => !p)}
            aria-label={paused ? 'Play animation' : 'Pause animation'}
            aria-pressed={paused}
          >
            {!paused ? (
              <PauseIcon className="h-4 w-4" fill="currentColor" strokeWidth={0} />
            ) : (
              <PlayIcon className="ml-0.5 h-4 w-4" fill="currentColor" strokeWidth={0} />
            )}
          </button>
          <button type="button" className={control} onClick={() => go(step + 1)} aria-label="Next step">
            <ChevronRightIcon className="h-[18px] w-[18px]" />
          </button>
        </div>
      </div>

      <ol className="mt-4 grid gap-4 md:grid-cols-4">
        {STEPS.map((s, i) => {
          const active = shown === i;
          return (
            <li key={s.title}>
              <button
                type="button"
                onClick={() => go(i)}
                aria-current={active ? 'step' : undefined}
                className={`focus-ring relative flex h-full w-full flex-col items-start justify-start overflow-hidden rounded-2xl border p-6 text-left transition-[border-color,background-color] duration-500 ${
                  active
                    ? 'border-azure-500/50 bg-azure-500/[0.06]'
                    : 'border-ink-200 hover:border-ink-300 dark:border-ink-800 dark:hover:border-ink-700'
                }`}
              >
                <span className={`font-mono text-xs transition-colors duration-500 ${active ? 'text-azure-600 dark:text-azure-300' : 'text-ink-400'}`}>
                  0{i + 1}
                </span>
                <h3 className="mt-3 font-medium text-ink-950 dark:text-white">{s.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-ink-600 dark:text-ink-400">{s.body}</p>
                {/* Time left on this step. */}
                {active && playing && (
                  <span
                    key={`${i}-${step}`}
                    className="step-progress absolute inset-x-0 bottom-0 h-0.5 origin-left bg-azure-500"
                    style={{ animationDuration: `${STEP_MS[i]}ms` }}
                  />
                )}
              </button>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function LandingPage({ navigate, theme, onToggleTheme }) {
  useEffect(() => {
    document.title = `${APP_NAME}: grounded legal research`;
  }, []);

  return (
    <div className="min-h-screen bg-white dark:bg-ink-950">
      <header className="sticky top-0 z-30 border-b border-ink-200/70 bg-white/75 backdrop-blur-xl dark:border-ink-800/70 dark:bg-ink-950/75">
        <nav className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5 sm:px-8" aria-label="Main">
          <Link to="/" navigate={navigate} className="focus-ring rounded-lg">
            <Wordmark />
          </Link>
          <div className="hidden items-center gap-8 text-sm text-ink-600 dark:text-ink-400 md:flex">
            <a href="#features" className="transition hover:text-ink-900 dark:hover:text-white">Features</a>
            <a href="#how-it-works" className="transition hover:text-ink-900 dark:hover:text-white">How it works</a>
            <External href={LINKS.about} className="transition hover:text-ink-900 dark:hover:text-white">Docs</External>
            <External href={LINKS.repo} className="transition hover:text-ink-900 dark:hover:text-white">GitHub</External>
          </div>
          <div className="flex items-center gap-2">
            <ThemeToggle theme={theme} onToggle={onToggleTheme} />
            <Link to="/chat" navigate={navigate} className="btn-primary px-4 py-2">
              Launch app
            </Link>
          </div>
        </nav>
      </header>

      <main>
        <section className="relative overflow-hidden">
          <div
            className="pointer-events-none absolute inset-x-0 bottom-0 h-[420px] bg-[radial-gradient(45%_60%_at_25%_100%,rgb(46_150_255/0.10),transparent_75%),radial-gradient(40%_55%_at_80%_100%,rgb(139_92_246/0.08),transparent_75%)] dark:bg-[radial-gradient(45%_60%_at_25%_100%,rgb(46_150_255/0.16),transparent_75%),radial-gradient(40%_55%_at_80%_100%,rgb(139_92_246/0.12),transparent_75%)]"
            aria-hidden="true"
          />
          <div className="relative mx-auto grid max-w-6xl items-center gap-14 px-5 pb-24 pt-16 sm:px-8 sm:pt-24 lg:grid-cols-[1.15fr_1fr] lg:gap-16">
            <div>
              <TypewriterHeadline />
              <p className="mt-6 max-w-xl text-lg leading-relaxed text-ink-600 dark:text-ink-300">
                Ask questions about Victorian criminal law in plain English. {APP_NAME} finds the relevant passages
                across a sharded vector index and answers with citations you can check.
              </p>
              <div className="mt-9 flex flex-wrap items-center gap-3">
                <Link to="/chat" navigate={navigate} className="btn-primary group px-6 py-3 text-[0.95rem]">
                  Start researching
                  <ArrowRightIcon className="h-4 w-4 transition group-hover:translate-x-0.5" />
                </Link>
                <External href={LINKS.about} className="btn-secondary px-6 py-3 text-[0.95rem]">
                  Read the docs
                </External>
              </div>
              <p className="mt-6 text-xs text-ink-500">Research assistance only, not legal advice.</p>
            </div>
            <ProductPreview />
          </div>
        </section>

        <section className="border-y border-ink-200 bg-ink-50/60 dark:border-ink-800/80 dark:bg-ink-900/30">
          <dl className="mx-auto grid max-w-6xl grid-cols-2 gap-y-8 px-5 py-10 sm:px-8 md:grid-cols-4">
            {STATS.map((s) => (
              <div key={s.label} className="text-center">
                <dt className="sr-only">{s.label}</dt>
                <dd className="text-3xl font-medium tracking-[-0.03em] text-ink-900 dark:text-white">{s.value}</dd>
                <dd className="mt-1 text-sm text-ink-500">{s.label}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section id="features" className="mx-auto max-w-6xl scroll-mt-20 px-5 py-24 sm:px-8">
          <div className="max-w-2xl">
            <h2 className="text-3xl font-medium tracking-[-0.03em] text-ink-950 dark:text-white sm:text-4xl">
              Built like a search engine, answers like a researcher
            </h2>
            <p className="mt-4 text-ink-600 dark:text-ink-400">
              A distributed retrieval tier finds the evidence; the language model is only allowed to answer from it.
            </p>
          </div>
          <div className="mt-14 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map(({ icon: Icon, title, body, href }) => (
              <div
                key={title}
                className="group relative rounded-2xl border border-ink-200 bg-white p-6 transition hover:border-ink-300 hover:shadow-lg hover:shadow-ink-900/5 dark:border-ink-800 dark:bg-ink-900 dark:hover:border-ink-700 dark:hover:bg-ink-850"
              >
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-ink-100 text-ink-950 dark:bg-ink-850 dark:text-white">
                  <Icon className="h-5 w-5" />
                </span>
                <h3 className="mt-5 font-medium text-ink-950 dark:text-white">{title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-ink-600 dark:text-ink-400">{body}</p>
                {href && (
                  <External
                    href={href}
                    className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-azure-700 underline-offset-4 hover:underline dark:text-azure-300"
                  >
                    See the results <ExternalLinkIcon className="h-3.5 w-3.5" />
                  </External>
                )}
              </div>
            ))}
          </div>
        </section>

        <section id="how-it-works" className="scroll-mt-20 border-t border-ink-200 dark:border-ink-800/80">
          <div className="mx-auto max-w-6xl px-5 py-24 sm:px-8">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-medium tracking-[-0.03em] text-ink-950 dark:text-white sm:text-4xl">
                From question to cited answer
              </h2>
            </div>
            <HowItWorks />
            <p className="mt-8 text-sm text-ink-500">
              Want the details?{' '}
              <External href={LINKS.architecture} className="font-medium text-ink-900 underline-offset-4 hover:underline dark:text-white">
                Read the architecture overview
              </External>
              .
            </p>
          </div>
        </section>

        <section id="fault-tolerance" className="scroll-mt-20 border-t border-ink-200 dark:border-ink-800/80">
          <div className="mx-auto max-w-6xl px-5 py-24 sm:px-8">
            <div className="max-w-2xl">
              <h2 className="text-3xl font-medium tracking-[-0.03em] text-ink-950 dark:text-white sm:text-4xl">
                Lose a shard, keep every passage
              </h2>
              <p className="mt-4 text-ink-600 dark:text-ink-400">
                Consistent hashing places each passage on two of the three shards. Search asks every shard and merges
                what comes back, so one failure costs nothing.
              </p>
            </div>
            <div className="mt-14">
              <ShardRing />
            </div>
          </div>
        </section>

        <section className="px-5 pb-24 sm:px-8">
          <div className="relative mx-auto max-w-6xl overflow-hidden rounded-[2.25rem] bg-ink-50 px-8 py-20 text-center dark:bg-[#0e0f12]">
            <div className="pointer-events-none absolute inset-x-0 bottom-0 h-56 bg-[radial-gradient(50%_80%_at_35%_100%,rgb(46_150_255/0.18),transparent_75%),radial-gradient(45%_70%_at_70%_100%,rgb(139_92_246/0.14),transparent_75%)]" aria-hidden="true" />
            <h2 className="relative text-3xl font-medium tracking-[-0.03em] text-ink-950 dark:text-white sm:text-4xl">
              Ready to ask your first question?
            </h2>
            <p className="relative mx-auto mt-4 max-w-lg text-ink-600 dark:text-ink-400">
              No sign-up. The backend may take a few seconds to wake up on the first request.
            </p>
            <Link to="/chat" navigate={navigate} className="btn-primary group relative mt-8 px-6 py-3 text-[0.95rem]">
              Open {APP_NAME}
              <ArrowRightIcon className="h-4 w-4 transition group-hover:translate-x-0.5" />
            </Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-ink-200 dark:border-ink-800/80">
        <div className="mx-auto grid max-w-6xl gap-10 px-5 py-14 sm:px-8 md:grid-cols-[1.4fr_repeat(3,1fr)]">
          <div>
            <Wordmark />
            <p className="mt-4 max-w-xs text-sm leading-relaxed text-ink-500">
              Grounded legal research over the Victorian Criminal Charge Book. Research assistance only, not legal advice.
            </p>
          </div>
          {DOC_SECTIONS.map((section) => (
            <div key={section.title}>
              <h3 className="text-sm font-medium text-ink-950 dark:text-white">{section.title}</h3>
              <ul className="mt-4 space-y-2.5">
                {section.items.map((item) => (
                  <li key={item.label}>
                    <External href={item.href} className="text-sm text-ink-500 transition hover:text-ink-900 dark:hover:text-white">
                      {item.label}
                    </External>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </footer>
    </div>
  );
}

export default LandingPage;
