import { useState } from 'react';
import { LogoMark } from './Brand';
import { AlertIcon, CheckIcon, ChevronDownIcon, CopyIcon } from './icons';

const CITATION_MARK = /(\[\d+\])/g;

function citationTitle(citation) {
  const m = citation.metadata || {};
  return m.title || m.source || `Passage ${citation.index}`;
}

// Turns "[2]" markers in the answer into buttons that open that source.
function AnswerText({ text, citations, onCite }) {
  const known = new Set(citations.map((c) => c.index));
  return text.split(CITATION_MARK).map((part, i) => {
    const match = /^\[(\d+)\]$/.exec(part);
    const n = match ? Number(match[1]) : null;
    if (n !== null && known.has(n)) {
      return (
        <button
          key={i}
          type="button"
          onClick={() => onCite(n)}
          className="focus-ring mx-0.5 inline-block rounded bg-amber-500/15 px-1.5 py-[3px] align-[0.1em] font-mono text-[10.5px] font-medium leading-none text-amber-800 transition hover:bg-amber-500/30 dark:text-amber-300"
          aria-label={`Show source ${n}`}
        >
          {n}
        </button>
      );
    }
    return <span key={i}>{part}</span>;
  });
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
          className="rounded-md bg-zinc-100 px-1.5 py-0.5 font-mono text-[10.5px] text-zinc-500 dark:bg-zinc-800/80 dark:text-zinc-400"
        >
          {c}
        </span>
      ))}
    </div>
  );
}

function CopyButton({ text }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard unavailable (insecure context): nothing to do.
    }
  };
  return (
    <button type="button" onClick={copy} className="icon-btn h-7 w-7" aria-label={copied ? 'Copied' : 'Copy answer'}>
      {copied ? <CheckIcon className="h-3.5 w-3.5" /> : <CopyIcon className="h-3.5 w-3.5" />}
    </button>
  );
}

function Sources({ citations, expanded, setExpanded }) {
  const allOpen = expanded === 'all';
  return (
    <div className="mt-4 overflow-hidden rounded-2xl border border-zinc-200 dark:border-zinc-800">
      <div className="flex items-center justify-between gap-3 border-b border-zinc-200 bg-zinc-50 px-4 py-2.5 dark:border-zinc-800 dark:bg-zinc-900/60">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
          Sources ({citations.length})
        </span>
        <button
          type="button"
          onClick={() => setExpanded(allOpen ? null : 'all')}
          className="focus-ring rounded text-xs font-medium text-zinc-600 hover:text-zinc-900 dark:text-zinc-400 dark:hover:text-white"
        >
          {allOpen ? 'Collapse sources' : 'Expand all sources'}
        </button>
      </div>
      <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
        {citations.map((citation, idx) => {
          const open = allOpen || expanded === idx;
          return (
            <li key={citation.source_id || idx} id={`source-${citation.source_id || idx}`} className="px-4 py-3">
              <div className="flex items-start gap-3">
                <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-amber-500 font-mono text-[11px] font-semibold text-zinc-950">
                  {citation.index}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="truncate text-sm font-medium text-zinc-800 dark:text-zinc-200">
                      {citationTitle(citation)}
                    </span>
                    {citation.score ? (
                      <span className="shrink-0 font-mono text-[11px] text-zinc-400" title="Similarity score">
                        {(citation.score * 100).toFixed(1)}%
                      </span>
                    ) : null}
                  </div>
                  {citation.text && !open && (
                    <button
                      type="button"
                      onClick={() => setExpanded(idx)}
                      className="focus-ring mt-1 inline-flex items-center gap-1 rounded text-xs text-amber-700 hover:underline dark:text-amber-400"
                    >
                      Show excerpt
                      <ChevronDownIcon className="h-3 w-3" />
                    </button>
                  )}
                  {citation.text && open && (
                    <div className="scrollbar-thin mt-2 max-h-48 overflow-y-auto whitespace-pre-wrap rounded-lg bg-zinc-50 p-3 text-[13px] leading-relaxed text-zinc-600 dark:bg-zinc-900 dark:text-zinc-300">
                      {citation.text}
                    </div>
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

function MessageBubble({ message }) {
  // null = collapsed, 'all' = every excerpt, a number = that single excerpt.
  const [expanded, setExpanded] = useState(null);
  const citations = message.citations || [];

  if (message.role === 'user') {
    return (
      <div className="flex justify-end animate-fade-in-up">
        <div className="max-w-[85%] whitespace-pre-wrap break-words rounded-3xl rounded-br-lg bg-zinc-100 px-4 py-2.5 text-[0.95rem] leading-relaxed text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100">
          {message.content}
        </div>
      </div>
    );
  }

  if (message.isError) {
    return (
      <div className="flex gap-3 animate-fade-in-up">
        <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-red-500/10 text-red-500">
          <AlertIcon className="h-4 w-4" />
        </span>
        <div className="rounded-2xl border border-red-500/30 bg-red-500/5 px-4 py-2.5 text-sm text-red-700 dark:text-red-300">
          {message.content}
        </div>
      </div>
    );
  }

  const openCitation = (n) => {
    const idx = citations.findIndex((c) => c.index === n);
    if (idx >= 0 && expanded !== 'all') setExpanded(idx);
  };

  return (
    <div className="group flex gap-3 animate-fade-in-up">
      <LogoMark className="mt-0.5 h-7 w-7 rounded-lg" />
      <div className="min-w-0 flex-1">
        {message.partial && (
          <div className="mb-3 flex items-start gap-2 rounded-xl border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs text-amber-800 dark:text-amber-300">
            <AlertIcon className="mt-px h-3.5 w-3.5 shrink-0" />
            Some search shards were unavailable, so relevant passages may be missing from this answer.
          </div>
        )}
        <div className="whitespace-pre-wrap break-words text-[0.95rem] leading-7 text-zinc-800 dark:text-zinc-200">
          <AnswerText text={message.content || ''} citations={citations} onCite={openCitation} />
        </div>

        {citations.length > 0 && <Sources citations={citations} expanded={expanded} setExpanded={setExpanded} />}

        <div className="mt-3 flex items-center gap-2">
          <CopyButton text={message.content || ''} />
          <MetaChips message={message} />
        </div>
      </div>
    </div>
  );
}

export default MessageBubble;
