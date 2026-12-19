import { useEffect, useState } from 'react';
import { LogoMark } from './Brand';
import { AlertIcon, ChevronDownIcon, InfoIcon, RetryIcon, SearchIcon } from './icons';
import CopyButton from './CopyButton';
import RichText, { tidyPartial } from './RichText';
import StatusIndicator from './StatusIndicator';
import { useSmoothReveal } from '../lib/useSmoothReveal';

function citationTitle(citation) {
  const m = citation.metadata || {};
  return m.title || m.source || `Passage ${citation.index}`;
}

function MetaChips({ message }) {
  const chips = [];
  if (message.cached) chips.push('cached');
  else {
    if (message.searchLatencyMs != null) chips.push(`search ${message.searchLatencyMs.toFixed(0)} ms`);
    if (message.llmLatencyMs != null) chips.push(`llm ${message.llmLatencyMs.toFixed(0)} ms`);
  }
  if (message.totalLatencyMs != null) chips.push(`total ${message.totalLatencyMs.toFixed(0)} ms`);
  if (message.model) chips.push(message.model);
  if (!chips.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5" data-testid="message-meta">
      {chips.map((c) => (
        <span
          key={c}
          className="rounded-md bg-ink-100 px-1.5 py-0.5 font-mono text-[10.5px] text-ink-500 dark:bg-ink-800/80 dark:text-ink-400"
        >
          {c}
        </span>
      ))}
    </div>
  );
}

// How long an excerpt takes to fold away (matches excerptOut in globals.css).
const EXCERPT_CLOSE_MS = 220;

/**
 * A source's excerpt: unfolds when opened and folds away when closed (it
 * stays mounted for that exit, then leaves the DOM).
 */
function Excerpt({ id, open, text }) {
  const [shown, setShown] = useState(open);
  useEffect(() => {
    if (open) {
      setShown(true);
      return undefined;
    }
    const t = setTimeout(() => setShown(false), EXCERPT_CLOSE_MS);
    return () => clearTimeout(t);
  }, [open]);
  if (!shown && !open) return null;
  return (
    <div
      id={id}
      className={`excerpt scrollbar-thin overflow-y-auto whitespace-pre-wrap rounded-lg bg-ink-50 px-3 text-[13px] leading-relaxed text-ink-600 dark:bg-ink-900 dark:text-ink-300 ${
        open ? 'excerpt-in' : 'excerpt-out'
      }`}
    >
      {text}
    </div>
  );
}

function Sources({ citations, open, setOpen }) {
  const withText = citations.map((c, i) => (c.text ? i : -1)).filter((i) => i >= 0);
  const allOpen = withText.length > 0 && withText.every((i) => open.has(i));
  const toggle = (idx) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(idx)) next.delete(idx);
      else next.add(idx);
      return next;
    });
  return (
    <div className="mt-4 overflow-hidden rounded-2xl border border-ink-200 dark:border-ink-800">
      <div className="flex items-center justify-between gap-3 border-b border-ink-200 bg-ink-50 px-4 py-2.5 dark:border-ink-800 dark:bg-ink-900/60">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-ink-500">
          Sources ({citations.length})
        </span>
        <button
          type="button"
          onClick={() => setOpen(allOpen ? new Set() : new Set(withText))}
          className="focus-ring rounded text-xs font-medium text-ink-600 hover:text-ink-900 dark:text-ink-400 dark:hover:text-white"
        >
          {allOpen ? 'Collapse sources' : 'Expand all sources'}
        </button>
      </div>
      <ul className="divide-y divide-ink-200 dark:divide-ink-800">
        {citations.map((citation, idx) => {
          const isOpen = open.has(idx);
          const excerptId = `excerpt-${citation.source_id || idx}-${idx}`;
          return (
            <li key={citation.source_id || idx} className="px-4 py-3">
              <div className="flex items-start gap-3">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-azure-500 font-mono text-[11px] font-semibold text-ink-950">
                  {citation.index}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="truncate text-sm font-medium text-ink-800 dark:text-ink-200">
                      {citationTitle(citation)}
                    </span>
                    {citation.score ? (
                      <span className="shrink-0 font-mono text-[11px] text-ink-400" title="Similarity score">
                        {(citation.score * 100).toFixed(1)}%
                      </span>
                    ) : null}
                  </div>
                  {citation.text && (
                    <>
                      <button
                        type="button"
                        onClick={() => toggle(idx)}
                        aria-expanded={isOpen}
                        aria-controls={excerptId}
                        className="focus-ring mt-1 inline-flex items-center gap-1 rounded text-xs text-azure-700 hover:underline dark:text-azure-300"
                      >
                        {isOpen ? 'Hide excerpt' : 'Show excerpt'}
                        <ChevronDownIcon
                          className={`h-3 w-3 transition-transform duration-200 ease-out ${isOpen ? 'rotate-180' : ''}`}
                        />
                      </button>
                      <Excerpt id={excerptId} open={isOpen} text={citation.text} />
                    </>
                  )}
                </div>
              </div>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// Soft caret at the end of text that is still arriving.
const StreamingCaret = (
  <span
    className="ml-0.5 inline-block h-[1.05em] w-[2px] translate-y-[0.2em] rounded-full bg-azure-500 animate-pulse"
    aria-hidden="true"
    data-testid="streaming-caret"
  />
);

// The model stopped at the output-length limit, so the answer ends mid-way
// (typically a request for long code, which this app is not built for).
function TruncatedNotice() {
  return (
    <div
      role="note"
      className="mt-4 flex items-start gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/5 px-3.5 py-3 text-sm leading-6 text-amber-900 dark:border-amber-400/25 dark:bg-amber-400/5 dark:text-amber-200"
      data-testid="truncated-notice"
    >
      <AlertIcon className="mt-1 h-4 w-4 shrink-0 text-amber-500 dark:text-amber-400" />
      <div>
        <p className="font-semibold">Answer cut short</p>
        <p className="text-amber-800/90 dark:text-amber-200/80">
          This answer reached the length limit and stops mid-way. Ask a narrower question for a complete answer.
        </p>
      </div>
    </div>
  );
}

// Shown at the end of an answer that no retrieved passage supports: the
// model answered from general knowledge, so it carries no citations and has
// not been checked against the Charge Book.
function GeneralAnswerNotice() {
  return (
    <div
      role="note"
      className="mt-4 flex items-start gap-2.5 rounded-xl border border-violet-500/30 bg-violet-500/5 px-3.5 py-3 text-sm leading-6 text-violet-900 dark:border-violet-400/25 dark:bg-violet-400/5 dark:text-violet-200"
      data-testid="general-answer-notice"
    >
      <InfoIcon className="mt-1 h-4 w-4 shrink-0 text-violet-500 dark:text-violet-400" />
      <div>
        <p className="font-semibold">Outside the Charge Book</p>
        <p className="text-violet-800/90 dark:text-violet-200/80">
          No passage of the Victorian Criminal Charge Book answers this question, so this is a general answer from
          the language model. It has no citations and may be inaccurate: check it against an authoritative source.
        </p>
      </div>
    </div>
  );
}

function AssistantMessage({ message }) {
  // Which sources have their excerpt open (indexes into the citations).
  const [openSources, setOpenSources] = useState(() => new Set());
  const content = message.content || '';
  const finished = !message.pending && !message.streaming;
  // Final citations once the answer is complete; while streaming, every
  // retrieved passage, so [n] markers become buttons as soon as they appear.
  const citations = finished ? message.citations || [] : message.candidates || [];

  const { count, caughtUp } = useSmoothReveal(content, {
    streaming: !finished,
    enabled: Boolean(message.animate),
  });
  const settled = finished && caughtUp;
  const shown = settled ? content : tidyPartial(content.slice(0, count));

  const openCitation = (n) => {
    const idx = (message.citations || []).findIndex((c) => c.index === n);
    if (idx >= 0) setOpenSources((prev) => (prev.has(idx) ? prev : new Set(prev).add(idx)));
  };

  if (message.pending && !content) {
    return (
      <StatusIndicator
        stage={message.stage}
        passages={message.passages}
        startedAt={message.startedAt}
        followUp={Boolean(message.followUp)}
      />
    );
  }

  return (
    <div className="group flex gap-3 animate-fade-in" data-testid="assistant-message" aria-busy={!settled}>
      <LogoMark className="mt-0.5 h-7 w-7 text-ink-950 dark:text-white" />
      <div className="min-w-0 flex-1">
        {message.partial && (
          <div className="mb-3 flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
            <AlertIcon className="mt-px h-3.5 w-3.5 shrink-0" />
            Some search shards were unavailable, so relevant passages may be missing from this answer.
          </div>
        )}
        <div className="break-words text-[0.95rem] leading-7 text-ink-800 dark:text-ink-200">
          <RichText text={shown} citations={citations} onCite={openCitation} tail={settled ? null : StreamingCaret} />
        </div>

        {settled && message.truncated && <TruncatedNotice />}
        {settled && message.grounded === false && <GeneralAnswerNotice />}

        {settled && (
          <div className="animate-fade-in">
            {message.standaloneQuestion && (
              <p
                className="mt-3 flex items-start gap-1.5 text-xs text-ink-400 dark:text-ink-400"
                data-testid="standalone-question"
              >
                <SearchIcon className="mt-px h-3.5 w-3.5 shrink-0" />
                <span>
                  Searched for: <span className="italic">{message.standaloneQuestion}</span>
                </span>
              </p>
            )}
            {citations.length > 0 && (
              <Sources citations={citations} open={openSources} setOpen={setOpenSources} />
            )}
            <div className="mt-3 flex items-center gap-2">
              <CopyButton text={content} label="Copy answer" showLabel />
              <MetaChips message={message} />
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// Seconds left before a retry is worth trying (the server's Retry-After),
// counting down live; 0 when it can be retried now.
function useRetryCountdown(retryAfter, failedAt) {
  const remaining = () =>
    retryAfter && failedAt ? Math.max(0, Math.ceil(retryAfter - (Date.now() - failedAt) / 1000)) : 0;
  const [left, setLeft] = useState(remaining);
  useEffect(() => {
    setLeft(remaining());
    if (!retryAfter || !failedAt) return undefined;
    const id = setInterval(() => {
      const r = remaining();
      setLeft(r);
      if (r === 0) clearInterval(id);
    }, 250);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [retryAfter, failedAt]);
  return left;
}

// A wait in readable units, up to two of them: "45 sec", "12 min",
// "1 h 20 min", "2 days 5 h". Usage limits can reset hours or days away.
export function formatWait(seconds) {
  const s = Math.max(0, Math.ceil(seconds));
  const plural = (n, unit) => `${n} ${unit}${n === 1 ? '' : 's'}`;
  if (s < 60) return `${s} sec`;
  if (s < 3600) {
    const m = Math.floor(s / 60);
    const rest = s % 60;
    return m < 5 && rest ? `${m} min ${rest} sec` : `${Math.ceil(s / 60)} min`;
  }
  if (s < 86400) {
    const h = Math.floor(s / 3600);
    const m = Math.ceil((s % 3600) / 60);
    if (m === 60) return `${h + 1} h`;
    return m ? `${h} h ${m} min` : `${h} h`;
  }
  const d = Math.floor(s / 86400);
  const h = Math.ceil((s % 86400) / 3600);
  if (h === 24) return plural(d + 1, 'day');
  return h ? `${plural(d, 'day')} ${h} h` : plural(d, 'day');
}

function RetryButton({ message, onRetry, disabled }) {
  const left = useRetryCountdown(message.retryAfter, message.failedAt);
  const waiting = left > 0;
  return (
    <button
      type="button"
      onClick={() => onRetry(message.id)}
      disabled={disabled || waiting}
      className="focus-ring inline-flex items-center gap-1.5 rounded-full border border-red-500/30 bg-white px-3 py-1.5 text-xs font-medium text-red-700 transition hover:border-red-500/60 hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50 dark:bg-transparent dark:text-red-300 dark:hover:bg-red-500/10"
      aria-label={
        waiting ? `Retry in ${formatWait(left)}` : 'Retry this question'
      }
    >
      <RetryIcon className={`h-3.5 w-3.5 ${waiting ? '' : 'transition-transform group-hover:-rotate-45'}`} />
      {waiting ? `Retry in ${formatWait(left)}` : 'Retry'}
    </button>
  );
}

function MessageBubble({ message, onRetry, retryDisabled = false }) {
  if (message.role === 'user') {
    return (
      <div className="group flex flex-col items-end animate-fade-in-up">
        <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-3xl rounded-br-lg bg-ink-100 px-4 py-2.5 text-[0.95rem] leading-relaxed text-ink-900 dark:bg-ink-800 dark:text-ink-100">
          {message.content}
        </div>
        {/* Appears on hover or keyboard focus; always shown on touch screens. */}
        <CopyButton
          text={message.content}
          label="Copy question"
          className="mt-1 opacity-0 focus:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100"
        />
      </div>
    );
  }

  if (message.isError) {
    return (
      <div className="flex gap-3 animate-fade-in-up">
        <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-red-500/10 text-red-500">
          <AlertIcon className="h-4 w-4" />
        </span>
        <div className="min-w-0">
          <div className="rounded-2xl border border-red-500/30 bg-red-500/5 px-4 py-2.5 text-sm text-red-700 dark:text-red-300">
            {message.content}
          </div>
          {onRetry && message.question && (
            <div className="group mt-2">
              <RetryButton message={message} onRetry={onRetry} disabled={retryDisabled} />
            </div>
          )}
        </div>
      </div>
    );
  }

  return <AssistantMessage message={message} />;
}

export default MessageBubble;
