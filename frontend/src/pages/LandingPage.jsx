import { memo, useCallback, useEffect, useLayoutEffect, useRef } from 'react';
import { APP_NAME, ThemeToggle, Wordmark } from '../components/Brand';
import {
  ArrowRightIcon,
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
      <span className="text-gradient">{indices.slice(split).map(char)}</span>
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
      className={`pointer-events-none absolute left-0 top-0 h-[0.85em] w-[3px] rounded-sm bg-amber-500 will-change-transform ${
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
      className="grid text-balance text-5xl font-semibold leading-[1.05] tracking-tight text-zinc-900 dark:text-white sm:text-6xl lg:text-[4.25rem]"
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

function ProductPreview() {
  return (
    <div className="relative animate-fade-in-up [animation-delay:200ms]">
      <div className="absolute -inset-6 -z-10 rounded-[2rem] bg-gradient-to-tr from-amber-500/20 via-orange-500/10 to-transparent blur-2xl" />
      <div className="overflow-hidden rounded-2xl border border-zinc-200 bg-white shadow-2xl shadow-zinc-900/10 dark:border-zinc-800 dark:bg-zinc-900 dark:shadow-black/40">
        <div className="flex items-center justify-between border-b border-zinc-200 px-4 py-3 dark:border-zinc-800">
          <div className="flex gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full bg-zinc-300 dark:bg-zinc-700" />
            <span className="h-2.5 w-2.5 rounded-full bg-zinc-300 dark:bg-zinc-700" />
            <span className="h-2.5 w-2.5 rounded-full bg-zinc-300 dark:bg-zinc-700" />
          </div>
          <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">Illustrative example</span>
        </div>
        <div className="space-y-5 p-5 text-sm">
          <div className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-zinc-100 px-4 py-2.5 text-zinc-800 dark:bg-zinc-800 dark:text-zinc-100">
            What must the prosecution prove for theft?
          </div>
          <div className="flex gap-3">
            <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-gradient-to-br from-amber-300 via-amber-500 to-orange-600 text-[11px] font-bold text-zinc-950">
              JC
            </span>
            <p className="leading-relaxed text-zinc-700 dark:text-zinc-300">
              That the accused dishonestly appropriated property belonging to another, intending to permanently
              deprive the other of it{' '}
              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[11px] text-amber-700 dark:text-amber-300">1</span>.
              Each element must be proved beyond reasonable doubt{' '}
              <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-mono text-[11px] text-amber-700 dark:text-amber-300">2</span>
            </p>
          </div>
          <div className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
            <div className="mb-2 text-[11px] font-medium uppercase tracking-wider text-zinc-400">Sources</div>
            {['Theft: elements of the offence', 'Directions on dishonesty'].map((t, i) => (
              <div key={t} className="flex items-center gap-2 py-1 text-xs text-zinc-600 dark:text-zinc-400">
                <span className="inline-flex h-4 w-4 items-center justify-center rounded bg-amber-500 font-mono text-[10px] font-semibold text-zinc-950">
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

function LandingPage({ navigate, theme, onToggleTheme }) {
  useEffect(() => {
    document.title = `${APP_NAME}: grounded legal research`;
  }, []);

  return (
    <div className="min-h-screen bg-white dark:bg-zinc-950">
      <header className="sticky top-0 z-30 border-b border-zinc-200/70 bg-white/75 backdrop-blur-xl dark:border-zinc-800/70 dark:bg-zinc-950/75">
        <nav className="mx-auto flex h-16 max-w-6xl items-center justify-between px-5 sm:px-8" aria-label="Main">
          <Link to="/" navigate={navigate} className="focus-ring rounded-lg">
            <Wordmark />
          </Link>
          <div className="hidden items-center gap-8 text-sm text-zinc-600 dark:text-zinc-400 md:flex">
            <a href="#features" className="transition hover:text-zinc-900 dark:hover:text-white">Features</a>
            <a href="#how-it-works" className="transition hover:text-zinc-900 dark:hover:text-white">How it works</a>
            <External href={LINKS.about} className="transition hover:text-zinc-900 dark:hover:text-white">Docs</External>
            <External href={LINKS.repo} className="transition hover:text-zinc-900 dark:hover:text-white">GitHub</External>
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
          <div className="bg-grid pointer-events-none absolute inset-0" aria-hidden="true" />
          <div className="pointer-events-none absolute left-1/2 top-0 h-[420px] w-[820px] -translate-x-1/2 rounded-full bg-amber-500/10 blur-3xl dark:bg-amber-500/[0.07]" aria-hidden="true" />
          <div className="relative mx-auto grid max-w-6xl items-center gap-14 px-5 pb-24 pt-16 sm:px-8 sm:pt-24 lg:grid-cols-[1.15fr_1fr] lg:gap-16">
            <div>
              <span className="mb-6 inline-flex items-center gap-2 rounded-full border border-zinc-200 bg-white/60 px-3 py-1 text-xs font-medium text-zinc-600 backdrop-blur dark:border-zinc-800 dark:bg-zinc-900/60 dark:text-zinc-400">
                <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
                Distributed retrieval-augmented generation
              </span>
              <TypewriterHeadline />
              <p className="mt-6 max-w-xl text-lg leading-relaxed text-zinc-600 dark:text-zinc-400">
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
              <p className="mt-6 text-xs text-zinc-500">Research assistance only, not legal advice.</p>
            </div>
            <ProductPreview />
          </div>
        </section>

        <section className="border-y border-zinc-200 bg-zinc-50/60 dark:border-zinc-800/80 dark:bg-zinc-900/30">
          <dl className="mx-auto grid max-w-6xl grid-cols-2 gap-y-8 px-5 py-10 sm:px-8 md:grid-cols-4">
            {STATS.map((s) => (
              <div key={s.label} className="text-center">
                <dt className="sr-only">{s.label}</dt>
                <dd className="text-3xl font-semibold tracking-tight text-zinc-900 dark:text-white">{s.value}</dd>
                <dd className="mt-1 text-sm text-zinc-500">{s.label}</dd>
              </div>
            ))}
          </dl>
        </section>

        <section id="features" className="mx-auto max-w-6xl scroll-mt-20 px-5 py-24 sm:px-8">
          <div className="max-w-2xl">
            <p className="text-sm font-medium text-amber-600 dark:text-amber-400">Features</p>
            <h2 className="mt-2 text-3xl font-semibold tracking-tight text-zinc-900 dark:text-white sm:text-4xl">
              Built like a search engine, answers like a researcher
            </h2>
            <p className="mt-4 text-zinc-600 dark:text-zinc-400">
              A distributed retrieval tier finds the evidence; the language model is only allowed to answer from it.
            </p>
          </div>
          <div className="mt-14 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {FEATURES.map(({ icon: Icon, title, body, href }) => (
              <div
                key={title}
                className="group relative rounded-2xl border border-zinc-200 bg-white p-6 transition hover:border-zinc-300 hover:shadow-lg hover:shadow-zinc-900/5 dark:border-zinc-800 dark:bg-zinc-900/40 dark:hover:border-zinc-700 dark:hover:bg-zinc-900/70"
              >
                <span className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-amber-500/10 text-amber-600 ring-1 ring-inset ring-amber-500/20 dark:text-amber-400">
                  <Icon className="h-5 w-5" />
                </span>
                <h3 className="mt-5 font-semibold text-zinc-900 dark:text-white">{title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">{body}</p>
                {href && (
                  <External
                    href={href}
                    className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-amber-700 hover:underline dark:text-amber-400"
                  >
                    See the results <ExternalLinkIcon className="h-3.5 w-3.5" />
                  </External>
                )}
              </div>
            ))}
          </div>
        </section>

        <section id="how-it-works" className="scroll-mt-20 border-t border-zinc-200 dark:border-zinc-800/80">
          <div className="mx-auto max-w-6xl px-5 py-24 sm:px-8">
            <div className="max-w-2xl">
              <p className="text-sm font-medium text-amber-600 dark:text-amber-400">How it works</p>
              <h2 className="mt-2 text-3xl font-semibold tracking-tight text-zinc-900 dark:text-white sm:text-4xl">
                From question to cited answer
              </h2>
            </div>
            <ol className="mt-14 grid gap-4 md:grid-cols-4">
              {STEPS.map((step, i) => (
                <li key={step.title} className="relative rounded-2xl border border-zinc-200 p-6 dark:border-zinc-800">
                  <span className="font-mono text-xs text-zinc-400">0{i + 1}</span>
                  <h3 className="mt-3 font-semibold text-zinc-900 dark:text-white">{step.title}</h3>
                  <p className="mt-2 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">{step.body}</p>
                </li>
              ))}
            </ol>
            <p className="mt-8 text-sm text-zinc-500">
              Want the details?{' '}
              <External href={LINKS.architecture} className="font-medium text-zinc-900 underline-offset-4 hover:underline dark:text-white">
                Read the architecture overview
              </External>
              .
            </p>
          </div>
        </section>

        <section className="px-5 pb-24 sm:px-8">
          <div className="relative mx-auto max-w-6xl overflow-hidden rounded-3xl border border-zinc-200 bg-zinc-50 px-8 py-16 text-center dark:border-zinc-800 dark:bg-zinc-900/60">
            <div className="pointer-events-none absolute inset-x-0 -top-24 mx-auto h-48 w-2/3 rounded-full bg-amber-500/20 blur-3xl" aria-hidden="true" />
            <h2 className="relative text-3xl font-semibold tracking-tight text-zinc-900 dark:text-white sm:text-4xl">
              Ready to ask your first question?
            </h2>
            <p className="relative mx-auto mt-4 max-w-lg text-zinc-600 dark:text-zinc-400">
              No sign-up. The backend may take a few seconds to wake up on the first request.
            </p>
            <Link to="/chat" navigate={navigate} className="btn-primary group relative mt-8 px-6 py-3 text-[0.95rem]">
              Open {APP_NAME}
              <ArrowRightIcon className="h-4 w-4 transition group-hover:translate-x-0.5" />
            </Link>
          </div>
        </section>
      </main>

      <footer className="border-t border-zinc-200 dark:border-zinc-800/80">
        <div className="mx-auto grid max-w-6xl gap-10 px-5 py-14 sm:px-8 md:grid-cols-[1.4fr_repeat(3,1fr)]">
          <div>
            <Wordmark />
            <p className="mt-4 max-w-xs text-sm leading-relaxed text-zinc-500">
              Grounded legal research over the Victorian Criminal Charge Book. Research assistance only, not legal advice.
            </p>
          </div>
          {DOC_SECTIONS.map((section) => (
            <div key={section.title}>
              <h3 className="text-sm font-semibold text-zinc-900 dark:text-white">{section.title}</h3>
              <ul className="mt-4 space-y-2.5">
                {section.items.map((item) => (
                  <li key={item.label}>
                    <External href={item.href} className="text-sm text-zinc-500 transition hover:text-zinc-900 dark:hover:text-white">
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
