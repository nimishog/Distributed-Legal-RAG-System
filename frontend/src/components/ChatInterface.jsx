import { useState, useRef, useEffect, useCallback, useLayoutEffect } from 'react';
import MessageBubble from './MessageBubble';
import ErrorMessage from './ErrorMessage';
import IceBar, { IDLE_DELAY_MS, LOCKED_DELAY_MS } from './IceBar';
import { LogoMark } from './Brand';
import { ArrowUpIcon } from './icons';

const SUGGESTIONS = [
  { title: 'Elements of theft', question: 'What must the prosecution prove for the offence of theft?' },
  { title: 'Self-defence', question: 'How should the jury be directed on self-defence?' },
  { title: 'Tendency evidence', question: 'When is a tendency evidence direction required?' },
  { title: 'Recklessness', question: 'How is recklessness defined for the offence of recklessly causing injury?' },
];

const MAX_INPUT_HEIGHT = 200;

/**
 * True while the newest answer in this chat failed with a server-given wait
 * (e.g. a usage limit or a busy model) that has not run out yet.
 */
export function useRetryCooldown(messages) {
  const last = messages[messages.length - 1];
  const until = last?.isError && last.retryAfter && last.failedAt ? last.failedAt + last.retryAfter * 1000 : 0;
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!until) return undefined;
    setNow(Date.now());
    const left = until - Date.now();
    if (left <= 0) return undefined;
    const id = setTimeout(() => setNow(Date.now()), left + 50);
    return () => clearTimeout(id);
  }, [until]);
  return until > now;
}

function EmptyIntro() {
  return (
    <div className="flex flex-col items-center text-center animate-fade-in">
      <LogoMark className="h-14 w-14 text-ink-950 dark:text-white" />
      <h2 className="mt-6 text-3xl font-medium tracking-[-0.035em] text-ink-950 dark:text-white sm:text-[2.6rem] sm:leading-[1.1]">
        Ask a legal question
      </h2>
      <p className="mt-3 max-w-md text-sm leading-relaxed text-ink-500 dark:text-ink-400">
        Answers are grounded in the Victorian Criminal Charge Book (Australia) and cite the passages they rely on.
        Try offences, defences or jury directions.
      </p>
    </div>
  );
}

function Suggestions({ onPick, disabled }) {
  return (
    <div className="grid w-full gap-3 sm:grid-cols-2">
      {SUGGESTIONS.map((s, i) => (
        <button
          key={s.question}
          type="button"
          onClick={() => onPick(s.question)}
          disabled={disabled}
          className={`focus-ring group rounded-2xl ${i >= 2 ? 'hidden sm:block' : ''} border border-ink-200 bg-white px-4 py-3.5 text-left animate-fade-in-up transition-[border-color,background-color] hover:border-ink-300 hover:bg-ink-50 disabled:opacity-50 dark:border-ink-800 dark:bg-ink-900/40 dark:hover:border-ink-700 dark:hover:bg-ink-900`}
          style={{ animationDelay: `${150 + i * 60}ms` }}
        >
          <span className="block text-sm font-medium text-ink-900 dark:text-ink-100">{s.title}</span>
          <span className="mt-0.5 block text-sm text-ink-500 dark:text-ink-400">{s.question}</span>
        </button>
      ))}
    </div>
  );
}

function ChatInterface({
  messages,
  isLoading,
  waitingElsewhere = false,
  error,
  onSendMessage,
  onRetry,
  onDismissError,
}) {
  const scrollRef = useRef(null);
  const contentRef = useRef(null);
  // Follow the conversation while the reader is at the bottom; stop
  // following as soon as they scroll up to read something.
  const stickToBottom = useRef(true);
  const textareaRef = useRef(null);
  const [inputValue, setInputValue] = useState('');
  // Whether the reader is at the bar: pointer over it or the input focused.
  const [hovered, setHovered] = useState(false);
  const [focused, setFocused] = useState(false);

  // A new question always brings the view to the bottom, smoothly.
  const lastRole = messages[messages.length - 1]?.role;
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !messages.length) return;
    if (lastRole === 'user' || messages[messages.length - 2]?.role === 'user') {
      stickToBottom.current = true;
      if (el.scrollTo) el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
      else el.scrollTop = el.scrollHeight;
    }
  }, [messages.length, lastRole]);

  // While an answer streams in, keep the newest line in view. Instant
  // (not smooth) scrolling, so it never fights the text animation.
  useEffect(() => {
    const el = scrollRef.current;
    const content = contentRef.current;
    if (!el || !content || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(() => {
      if (stickToBottom.current) el.scrollTop = el.scrollHeight;
    });
    ro.observe(content);
    return () => ro.disconnect();
  }, [messages.length > 0]);

  const onScroll = () => {
    const el = scrollRef.current;
    if (el) stickToBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
  };

  const resizeInput = useCallback(() => {
    const textarea = textareaRef.current;
    if (textarea) {
      textarea.style.height = 'auto';
      textarea.style.height = `${Math.min(textarea.scrollHeight, MAX_INPUT_HEIGHT)}px`;
    }
  }, []);

  useEffect(resizeInput, [inputValue, resizeInput]);

  const submit = () => {
    const trimmed = inputValue.trim();
    if (!trimmed || isLoading) return;
    onSendMessage(trimmed);
    setInputValue('');
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    submit();
  };

  const handleKeyDown = (e) => {
    // Enter sends, Shift+Enter adds a line; ignore Enter while an IME is composing.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent?.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const canSend = !isLoading && inputValue.trim().length > 0;
  // The bar freezes over while it is locked (an answer in flight, a
  // server-given wait still running) and while it sits idle: empty and not
  // in use. Hovering, focusing or typing melts idle ice at once.
  const coolingDown = useRetryCooldown(messages);
  const locked = isLoading || coolingDown;
  const idle = !locked && !hovered && !focused && inputValue === '';
  const ambient = locked || idle;

  // A new chat starts with the question box in the middle of the page, as on
  // AI Studio's start screen. The first question sends it to the bottom: it
  // glides there (FLIP: measure where it was, where it lands, animate the
  // difference) while the hint row under the input folds away.
  const empty = messages.length === 0;
  const composerRef = useRef(null);
  const boxRef = useRef(null);
  const lastRect = useRef(null);
  const lastBoxHeight = useRef(0);
  const wasEmpty = useRef(empty);
  useLayoutEffect(() => {
    const el = composerRef.current;
    if (!el) return;
    if (wasEmpty.current && !empty && lastRect.current && typeof el.animate === 'function') {
      const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches;
      const dy = lastRect.current.top - el.getBoundingClientRect().top;
      if (!reduced && Math.abs(dy) > 1) {
        const motion = { duration: 700, easing: 'cubic-bezier(0.22, 1, 0.36, 1)' };
        el.animate([{ transform: `translateY(${dy}px)` }, { transform: 'translateY(0)' }], motion);
        // The box is a new element (new parent), so its size cannot
        // transition by CSS: shrink it from the start-screen height too.
        const box = boxRef.current;
        const to = box?.getBoundingClientRect().height;
        if (box && lastBoxHeight.current && to) {
          box.animate(
            [
              { height: `${lastBoxHeight.current}px`, overflow: 'hidden' },
              { height: `${to}px`, overflow: 'hidden' },
            ],
            motion
          );
        }
      }
    }
    wasEmpty.current = empty;
    if (empty) {
      lastRect.current = el.getBoundingClientRect();
      lastBoxHeight.current = boxRef.current?.getBoundingClientRect().height || 0;
    }
  });

  const composer = (
    <div ref={composerRef} className="mx-auto w-full max-w-3xl">
      <ErrorMessage message={error} onDismiss={onDismissError} />
      <form onSubmit={handleSubmit}>
        <div
          ref={boxRef}
          onPointerEnter={() => setHovered(true)}
          onPointerLeave={() => setHovered(false)}
          className={`relative rounded-[28px] border border-ink-200 bg-white shadow-lg shadow-ink-900/5 transition-[border-color,box-shadow] duration-300 focus-within:border-ink-400 dark:border-ink-800 dark:bg-ink-900 dark:shadow-black/40 dark:focus-within:border-ink-600 ${
            empty ? 'p-3 pl-6 shadow-xl' : 'p-2 pl-5'
          }`}
        >
          <IceBar active={ambient} delay={locked ? LOCKED_DELAY_MS : IDLE_DELAY_MS} />
          <textarea
            ref={textareaRef}
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleKeyDown}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            placeholder={
              waitingElsewhere
                ? 'Waiting for the answer in your other chat…'
                : 'Ask about an offence, defence or jury direction…'
            }
            disabled={isLoading}
            rows={1}
            aria-label="Legal question input"
            className={`scrollbar-thin block max-h-[200px] min-h-[40px] w-full resize-none bg-transparent py-2 pr-12 leading-6 text-ink-900 placeholder:text-ink-400 focus:outline-none disabled:opacity-60 dark:text-ink-100 dark:placeholder:text-ink-400 ${
              empty ? 'text-[1.05rem]' : 'text-[0.95rem]'
            }`}
          />
          {empty && (
            <p className="flex h-10 items-end pb-1 text-xs text-ink-400 dark:text-ink-500">
              Enter to send · Shift + Enter for a new line
            </p>
          )}
          <button
            type="submit"
            disabled={!canSend}
            aria-label="Send question"
            className={`focus-ring absolute inline-flex h-10 w-10 items-center justify-center rounded-full bg-ink-900 text-white transition-colors hover:bg-ink-700 disabled:cursor-not-allowed disabled:bg-ink-200 disabled:text-ink-400 dark:bg-white dark:text-ink-900 dark:hover:bg-ink-200 dark:disabled:bg-ink-800 dark:disabled:text-ink-500 ${
              empty ? 'bottom-3 right-3' : 'bottom-2 right-2'
            }`}
          >
            <ArrowUpIcon className="h-[18px] w-[18px]" strokeWidth={2.5} />
          </button>
        </div>
      </form>
      <p className="mt-2 text-center text-[11px] text-ink-400 dark:text-ink-400">
        Juris Core can make mistakes. Check the cited sources; this is not legal advice.
      </p>
    </div>
  );

  if (empty) {
    return (
      <div className="scrollbar-thin flex min-h-0 flex-1 flex-col overflow-y-auto">
        {/* m-auto (not justify-center) so a tall start screen scrolls instead of clipping its top. */}
        <div className="m-auto flex w-full max-w-3xl flex-col gap-8 px-4 py-10 sm:px-6">
          <EmptyIntro />
          {composer}
          <Suggestions onPick={onSendMessage} disabled={isLoading} />
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div
        ref={scrollRef}
        onScroll={onScroll}
        className="scrollbar-thin flex-1 overflow-y-auto"
        role="log"
        aria-live="polite"
        aria-label="Chat messages"
      >
        <div ref={contentRef} className="mx-auto w-full max-w-3xl space-y-8 px-4 py-8 sm:px-6">
          {messages.map((msg, idx) => (
            <MessageBubble
              key={msg.id || `${msg.role}-${idx}`}
              message={msg}
              index={idx}
              onRetry={onRetry}
              retryDisabled={isLoading}
            />
          ))}
        </div>
      </div>

      <div className="relative z-10 shrink-0 bg-gradient-to-t from-white via-white to-white/0 px-4 pb-4 pt-2 dark:from-ink-950 dark:via-ink-950 dark:to-ink-950/0 sm:px-6">
        {composer}
      </div>
    </div>
  );
}

export default ChatInterface;
