import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import App from '../src/App';
import LandingPage, { HERO_PHRASES, HERO_PREFIX, HERO_TEXT, caretIndex } from '../src/pages/LandingPage';
import MessageBubble, { formatWait } from '../src/components/MessageBubble';
import { apiClient } from '../src/api/axios_client';
import { THEME_STORAGE_KEY, getInitialTheme } from '../src/lib/theme';

function setReducedMotion(reduce) {
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: reduce && query.includes('prefers-reduced-motion'),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.documentElement.classList.remove('dark');
  window.history.pushState({}, '', '/');
  // Never resolves: these tests are about rendering, not the health check.
  apiClient.get = vi.fn().mockReturnValue(new Promise(() => {}));
  setReducedMotion(false);
});

afterEach(() => {
  vi.useRealTimers();
});

describe('theme', () => {
  it('defaults to dark when nothing is saved', () => {
    expect(getInitialTheme()).toBe('dark');
    render(<App />);
    expect(document.documentElement.classList.contains('dark')).toBe(true);
  });

  it('toggles to light, persists the choice, and toggles back', () => {
    render(<App />);
    fireEvent.click(screen.getByLabelText('Switch to light mode'));
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('light');

    fireEvent.click(screen.getByLabelText('Switch to dark mode'));
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe('dark');
  });

  it('respects a saved light preference', () => {
    localStorage.setItem(THEME_STORAGE_KEY, 'light');
    expect(getInitialTheme()).toBe('light');
  });
});

describe('landing page', () => {
  it('shows the Juris Core brand and the full hero line to assistive tech', () => {
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    expect(screen.getAllByText(/Juris/).length).toBeGreaterThan(0);
    expect(screen.getByRole('heading', { level: 1, name: HERO_TEXT })).toBeInTheDocument();
  });

  // Advance fake time in small steps until the typed text matches, recording
  // every intermediate text so the test can check what happened on the way.
  function advanceUntil(el, predicate, seen, limitMs = 20000) {
    for (let t = 0; t < limitMs; t += 20) {
      act(() => vi.advanceTimersByTime(20));
      seen.push(el.dataset.typed);
      if (predicate(el.dataset.typed)) return true;
    }
    return false;
  }

  it('types a tagline, deletes it back to the prefix, then types the next one', () => {
    vi.useFakeTimers();
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const typed = screen.getByTestId('hero-typed');
    expect(typed.dataset.typed).toBe('');

    const seen = [];
    // Types the first full line, one character at a time.
    expect(advanceUntil(typed, (t) => t === HERO_PREFIX + HERO_PHRASES[0], seen)).toBe(true);
    expect(seen.some((t) => t.length > 0 && t.length < HERO_TEXT.length)).toBe(true);

    // Deletes back to the prefix, never past it.
    expect(advanceUntil(typed, (t) => t === HERO_PREFIX, seen)).toBe(true);
    expect(seen.every((t) => t.length <= HERO_PREFIX.length || t.startsWith(HERO_PREFIX.trim()))).toBe(true);

    // Then types the second tagline.
    expect(advanceUntil(typed, (t) => t === HERO_PREFIX + HERO_PHRASES[1], seen)).toBe(true);
  });

  it('cycles back to the first tagline after the last', () => {
    vi.useFakeTimers();
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const typed = screen.getByTestId('hero-typed');
    const seen = [];
    const last = HERO_PREFIX + HERO_PHRASES[HERO_PHRASES.length - 1];
    expect(advanceUntil(typed, (t) => t === last, seen, 120000)).toBe(true);
    expect(advanceUntil(typed, (t) => t === HERO_TEXT, seen, 20000)).toBe(true);
  });

  it('shows the first full line without animating when reduced motion is on', () => {
    setReducedMotion(true);
    vi.useFakeTimers();
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const typed = screen.getByTestId('hero-typed');
    expect(typed.dataset.typed).toBe(HERO_TEXT);
    act(() => vi.advanceTimersByTime(30000));
    expect(typed.dataset.typed).toBe(HERO_TEXT);
  });

  it('places the caret right after the last non-space character', () => {
    const line = HERO_PREFIX + HERO_PHRASES[0];
    expect(caretIndex(line, 0)).toBe(0);
    expect(caretIndex(line, 5)).toBe(5); // "Legal|"
    expect(caretIndex(line, 6)).toBe(5); // "Legal |" -> caret stays after "l"
    expect(caretIndex(line, HERO_PREFIX.length)).toBe(HERO_PREFIX.length - 1); // after the comma
    expect(caretIndex(line, line.length)).toBe(line.length);
  });

  it('never shows the caret after a space during a full type/delete cycle', () => {
    vi.useFakeTimers();
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const typed = screen.getByTestId('hero-typed');
    const target = HERO_PREFIX + HERO_PHRASES[1];
    for (let t = 0; t < 20000 && typed.dataset.typed !== target; t += 20) {
      act(() => vi.advanceTimersByTime(20));
      const caret = screen.getByTestId('hero-caret');
      const at = Number(caret.dataset.at);
      // The caret follows the last visible character, never a space.
      expect(at).toBeLessThanOrEqual(typed.dataset.typed.length);
      const lineNow = typed.textContent;
      if (at > 0) expect(lineNow[at - 1]).not.toMatch(/\s/);
    }
    expect(typed.dataset.typed).toBe(target);
  });

  it('reserves room for the longest tagline so the page does not jump', () => {
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const heading = screen.getByRole('heading', { level: 1 });
    for (const phrase of HERO_PHRASES) {
      expect(heading.textContent).toContain(phrase);
    }
  });

  it('"Start researching" navigates to the chat', () => {
    const navigate = vi.fn();
    render(<LandingPage navigate={navigate} theme="dark" onToggleTheme={() => {}} />);
    fireEvent.click(screen.getByText('Start researching'));
    expect(navigate).toHaveBeenCalledWith('/chat');
  });

  it('documentation links open the repository docs in a new tab', () => {
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const link = screen.getByRole('link', { name: 'Benchmarks' });
    expect(link).toHaveAttribute('href', expect.stringContaining('docs/BENCHMARKS.md'));
    expect(link).toHaveAttribute('target', '_blank');
  });
});

describe('routing', () => {
  it('opens the chat from the landing page and keeps the URL in sync', () => {
    render(<App />);
    fireEvent.click(screen.getByText('Start researching'));
    expect(window.location.pathname).toBe('/chat');
    expect(screen.getByLabelText('Legal question input')).toBeInTheDocument();
  });

  it('renders the chat directly on /chat; documentation links are in the book menu', () => {
    window.history.pushState({}, '', '/chat');
    render(<App />);
    expect(screen.getByText('Ask a legal question')).toBeInTheDocument();
    // Not in the sidebar any more...
    expect(screen.queryByRole('link', { name: /About Juris Core/ })).not.toBeInTheDocument();
    // ...but one click away, next to the connection status. (This test runs at
    // phone width, where the sidebar starts closed and is hidden until opened.)
    expect(screen.queryByRole('button', { name: 'Documentation and resources' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Open sidebar' }));
    fireEvent.click(screen.getByRole('button', { name: 'Documentation and resources' }));
    expect(screen.getByRole('menuitem', { name: /About Juris Core/ })).toHaveAttribute(
      'href',
      expect.stringContaining('README.md')
    );
    expect(screen.getByRole('menuitem', { name: /Retrieval quality/ })).toHaveAttribute(
      'href',
      expect.stringContaining('docs/RETRIEVAL_EXPERIMENTS.md')
    );
  });
});

describe('assistant message', () => {
  const message = {
    role: 'assistant',
    content: 'The prosecution must prove dishonesty [1] and intent [2].',
    citations: [
      { index: 1, source_id: 'a', text: 'first excerpt', score: 0.9, metadata: { title: 'Theft' } },
      { index: 2, source_id: 'b', text: 'second excerpt', score: 0.8, metadata: {} },
    ],
    totalLatencyMs: 120,
    model: 'gpt-4o-mini',
  };

  it('turns [n] markers into buttons that open that source', () => {
    render(<MessageBubble message={message} index={0} />);
    fireEvent.click(screen.getByLabelText('Show source 2'));
    expect(screen.getByText('second excerpt')).toBeInTheDocument();
    expect(screen.queryByText('first excerpt')).not.toBeInTheDocument();
  });

  it('warns when the answer may be incomplete', () => {
    render(<MessageBubble message={{ ...message, partial: true }} index={0} />);
    expect(screen.getByText(/shards were unavailable/)).toBeInTheDocument();
  });

  it('marks a general answer as outside the Charge Book, at the end of the answer', () => {
    render(<MessageBubble message={{ ...message, citations: [], grounded: false }} index={0} />);
    const notice = screen.getByTestId('general-answer-notice');
    expect(notice).toHaveTextContent('Outside the Charge Book');
    expect(notice).toHaveTextContent(/general answer from the language model/);
    // After the answer text, not before it.
    const answer = screen.getByText(/The prosecution must prove/);
    expect(answer.compareDocumentPosition(notice) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('formats waits in readable units, up to two of them', () => {
    expect(formatWait(5)).toBe('5 sec');
    expect(formatWait(59)).toBe('59 sec');
    expect(formatWait(90)).toBe('1 min 30 sec');
    expect(formatWait(600)).toBe('10 min');
    expect(formatWait(3599)).toBe('60 min');
    expect(formatWait(3600)).toBe('1 h');
    expect(formatWait(4800)).toBe('1 h 20 min');
    expect(formatWait(86400)).toBe('1 day');
    expect(formatWait(2 * 86400 + 5 * 3600)).toBe('2 days 5 h');
  });

  it('says when an answer was cut short at the length limit', () => {
    render(<MessageBubble message={{ ...message, truncated: true }} index={0} />);
    expect(screen.getByTestId('truncated-notice')).toHaveTextContent('Answer cut short');
  });

  it('shows no cut-short notice for a complete answer', () => {
    render(<MessageBubble message={message} index={0} />);
    expect(screen.queryByTestId('truncated-notice')).not.toBeInTheDocument();
  });

  it('shows no notice for a grounded answer, or one from an older server without the flag', () => {
    render(<MessageBubble message={message} index={0} />);
    expect(screen.queryByTestId('general-answer-notice')).not.toBeInTheDocument();
  });
});
