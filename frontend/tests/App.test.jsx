import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import App from '../src/App';
import LandingPage, { HERO_PHRASES, HERO_PREFIX, HERO_TEXT } from '../src/pages/LandingPage';
import MessageBubble from '../src/components/MessageBubble';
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
      seen.push(el.textContent);
      if (predicate(el.textContent)) return true;
    }
    return false;
  }

  it('types a tagline, deletes it back to the prefix, then types the next one', () => {
    vi.useFakeTimers();
    render(<LandingPage navigate={() => {}} theme="dark" onToggleTheme={() => {}} />);
    const typed = screen.getByTestId('hero-typed');
    expect(typed.textContent).toBe('');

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
    expect(typed.textContent).toBe(HERO_TEXT);
    act(() => vi.advanceTimersByTime(30000));
    expect(typed.textContent).toBe(HERO_TEXT);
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

  it('renders the chat directly on /chat with sidebar documentation links', () => {
    window.history.pushState({}, '', '/chat');
    render(<App />);
    expect(screen.getByText('Ask a legal question')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /About Juris Core/ })).toHaveAttribute(
      'href',
      expect.stringContaining('README.md')
    );
    expect(screen.getByRole('link', { name: /Retrieval quality/ })).toHaveAttribute(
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
});
