import { useState, useRef, useEffect, useCallback } from 'react';
import MessageBubble from './MessageBubble';
import ErrorMessage from './ErrorMessage';
import { LogoMark } from './Brand';
import { ArrowUpIcon } from './icons';

const SUGGESTIONS = [
  { title: 'Elements of theft', question: 'What must the prosecution prove for the offence of theft?' },
  { title: 'Self-defence', question: 'How should the jury be directed on self-defence?' },
  { title: 'Tendency evidence', question: 'When is a tendency evidence direction required?' },
  { title: 'Recklessness', question: 'How is recklessness defined for the offence of recklessly causing injury?' },
];

const MAX_INPUT_HEIGHT = 200;

function EmptyState({ onPick, disabled }) {
  return (
    // m-auto (not justify-center) so a tall empty state scrolls instead of clipping its top.
    <div className="flex min-h-full">
    <div className="m-auto flex w-full flex-col items-center px-4 py-10 text-center animate-fade-in">
      <LogoMark className="h-12 w-12 rounded-xl" />
      <h2 className="mt-6 text-2xl font-semibold tracking-tight text-zinc-900 dark:text-white sm:text-3xl">
        Ask a legal question
      </h2>
      <p className="mt-3 max-w-md text-sm leading-relaxed text-zinc-500 dark:text-zinc-400">
        Answers are grounded in the Victorian Criminal Charge Book (Australia) and cite the passages they rely on.
        Try offences, defences or jury directions.
      </p>
      <div className="mt-10 grid w-full max-w-2xl gap-3 sm:grid-cols-2">
        {SUGGESTIONS.map((s, i) => (
          <button
            key={s.question}
            type="button"
            onClick={() => onPick(s.question)}
            disabled={disabled}
            className={`focus-ring group rounded-2xl ${i >= 2 ? 'hidden sm:block' : ''} border border-zinc-200 bg-white px-4 py-3.5 text-left transition hover:border-zinc-300 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-800 dark:bg-zinc-900/40 dark:hover:border-zinc-700 dark:hover:bg-zinc-900`}
          >
            <span className="block text-sm font-medium text-zinc-900 dark:text-zinc-100">{s.title}</span>
            <span className="mt-0.5 block text-sm text-zinc-500 dark:text-zinc-400">{s.question}</span>
          </button>
        ))}
      </div>
    </div>
    </div>
  );
}

function ChatInterface({ messages, isLoading, waitingElsewhere = false, error, onSendMessage, onRetry, onDismissError }) {
  const scrollRef = useRef(null);
  const contentRef = useRef(null);
  // Follow the conversation while the reader is at the bottom; stop
  // following as soon as they scroll up to read something.
  const stickToBottom = useRef(true);
  const textareaRef = useRef(null);
  const [inputValue, setInputValue] = useState('');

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
        {messages.length === 0 ? (
          <EmptyState onPick={onSendMessage} disabled={isLoading} />
        ) : (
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
        )}
      </div>

      <div className="shrink-0 bg-gradient-to-t from-white via-white to-white/0 px-4 pb-4 pt-2 dark:from-zinc-950 dark:via-zinc-950 dark:to-zinc-950/0 sm:px-6">
        <div className="mx-auto w-full max-w-3xl">
          <ErrorMessage message={error} onDismiss={onDismissError} />
          <form onSubmit={handleSubmit}>
            <div className="flex items-end gap-2 rounded-3xl border border-zinc-200 bg-white p-2 pl-4 shadow-lg shadow-zinc-900/5 transition focus-within:border-zinc-400 dark:border-zinc-800 dark:bg-zinc-900 dark:shadow-black/30 dark:focus-within:border-zinc-600">
              <textarea
                ref={textareaRef}
                value={inputValue}
                onChange={(e) => setInputValue(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  waitingElsewhere
                    ? 'Waiting for the answer in your other chat…'
                    : 'Ask about an offence, defence or jury direction…'
                }
                disabled={isLoading}
                rows={1}
                aria-label="Legal question input"
                className="scrollbar-thin max-h-[200px] min-h-[40px] flex-1 resize-none bg-transparent py-2 text-[0.95rem] leading-6 text-zinc-900 placeholder:text-zinc-400 focus:outline-none disabled:opacity-60 dark:text-zinc-100 dark:placeholder:text-zinc-500"
              />
              <button
                type="submit"
                disabled={!canSend}
                aria-label="Send question"
                className="focus-ring inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-zinc-900 text-white transition hover:bg-zinc-700 disabled:cursor-not-allowed disabled:bg-zinc-200 disabled:text-zinc-400 dark:bg-white dark:text-zinc-900 dark:hover:bg-zinc-200 dark:disabled:bg-zinc-800 dark:disabled:text-zinc-500"
              >
                <ArrowUpIcon className="h-[18px] w-[18px]" strokeWidth={2.5} />
              </button>
            </div>
          </form>
          <p className="mt-2 text-center text-[11px] text-zinc-400 dark:text-zinc-500">
            Juris Core can make mistakes. Check the cited sources; this is not legal advice.
          </p>
        </div>
      </div>
    </div>
  );
}

export default ChatInterface;
