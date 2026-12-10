import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act, waitFor, within } from '@testing-library/react';
import App from '../src/App';
import { apiClient } from '../src/api/axios_client';
import { createSseParser } from '../src/api/stream';
import RichText, { tidyPartial, toBlocks } from '../src/components/RichText';
import StatusIndicator, { stageLabel } from '../src/components/StatusIndicator';

const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

// A fetch Response whose body arrives in the given text chunks, each after
// the previous read (optionally waiting on a gate so a test can pause it).
function streamingResponse(chunks, { status = 200, gates = [] } = {}) {
  const encoder = new TextEncoder();
  let i = 0;
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => ({ detail: 'nope' }),
    body: {
      getReader: () => ({
        read: async () => {
          if (gates[i]) await gates[i];
          if (i >= chunks.length) return { done: true, value: undefined };
          return { done: false, value: encoder.encode(chunks[i++]) };
        },
      }),
    },
  };
}

function setMotion(reduce) {
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: reduce && query.includes('prefers-reduced-motion'),
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

const CITATIONS = [
  { index: 1, source_id: 'a', text: 'Theft passage', score: 0.9, metadata: { title: '7.5.1 Theft' } },
  { index: 2, source_id: 'b', text: 'Other passage', score: 0.8, metadata: { title: '7.5.2 Appropriation' } },
];

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.history.pushState({}, '', '/chat');
  apiClient.get = vi.fn().mockReturnValue(new Promise(() => {}));
  // Reduced motion: text is revealed at once, so assertions do not depend on frame timing.
  setMotion(true);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete global.fetch;
});

describe('SSE parser', () => {
  it('handles events split across network chunks', () => {
    const seen = [];
    const feed = createSseParser((e, d) => seen.push([e, d]));
    const body = sse('status', { stage: 'searching' }) + sse('delta', { text: 'Hello' });
    feed(body.slice(0, 7));
    feed(body.slice(7, 40));
    expect(seen).toEqual([]);
    feed(body.slice(40));
    expect(seen).toEqual([
      ['status', { stage: 'searching' }],
      ['delta', { text: 'Hello' }],
    ]);
  });

  it('skips a malformed event without stopping', () => {
    const seen = [];
    const feed = createSseParser((e, d) => seen.push([e, d]));
    feed('event: delta\ndata: {broken\n\n' + sse('delta', { text: 'ok' }));
    expect(seen).toEqual([['delta', { text: 'ok' }]]);
  });
});

describe('RichText', () => {
  it('renders lists, bold and citation buttons; leaves case citations as text', () => {
    const onCite = vi.fn();
    render(
      <div>
        <RichText
          text={'The elements are:\n* **Dishonesty** [1]\n* Appropriation [1][2]\n\nSee R v ZT [2025] HCA 9.'}
          citations={CITATIONS}
          onCite={onCite}
        />
      </div>
    );
    expect(screen.getAllByRole('listitem')).toHaveLength(2);
    expect(screen.getByText('Dishonesty').tagName).toBe('STRONG');
    expect(screen.getAllByLabelText('Show source 1')).toHaveLength(2);
    fireEvent.click(screen.getByLabelText('Show source 2'));
    expect(onCite).toHaveBeenCalledWith(2);
    expect(document.body.textContent).toContain('See R v ZT [2025] HCA 9.');
    expect(screen.queryByLabelText('Show source 2025')).not.toBeInTheDocument();
  });

  it('groups numbered items into an ordered list', () => {
    expect(toBlocks('1. One\n2. Two')).toEqual([
      { type: 'list', ordered: true, items: [{ text: 'One', level: 0 }, { text: 'Two', level: 0 }] },
    ]);
  });

  it('hides half-typed markup while streaming', () => {
    expect(tidyPartial('It is theft [1')).toBe('It is theft ');
    expect(tidyPartial('Elements:\n*')).toBe('Elements:\n');
    expect(tidyPartial('This is **impor')).toBe('This is **impor**');
    expect(tidyPartial('Done [1].')).toBe('Done [1].');
  });
});

describe('StatusIndicator', () => {
  it('labels each real stage', () => {
    expect(stageLabel('understanding')).toBe('Understanding your question');
    expect(stageLabel('searching')).toBe('Searching the charge book');
    expect(stageLabel('reading', 5)).toBe('Reading 5 passages');
    expect(stageLabel('reading', 1)).toBe('Reading 1 passage');
    expect(stageLabel('writing')).toBe('Writing the answer');
  });

  it('steps through fast stages in order, each shown for a moment', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'performance'] });
    // The backend reports "writing" almost at once; the display still walks through every stage.
    render(<StatusIndicator stage="writing" passages={5} />);
    const seen = [screen.getByRole('status').getAttribute('aria-label')];
    for (let i = 0; i < 4; i++) {
      act(() => vi.advanceTimersByTime(460));
      seen.push(screen.getByRole('status').getAttribute('aria-label'));
    }
    expect([...new Set(seen)]).toEqual([
      'Understanding your question',
      'Searching the charge book',
      'Reading 5 passages',
      'Writing the answer',
    ]);
    vi.useRealTimers();
  });

  it('crossfades to the new label when the stage changes', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'performance'] });
    const { rerender } = render(<StatusIndicator stage="understanding" />);
    rerender(<StatusIndicator stage="searching" />);
    act(() => vi.advanceTimersByTime(460));
    expect(screen.getByRole('status')).toHaveAccessibleName('Searching the charge book');
    rerender(<StatusIndicator stage="reading" passages={5} />);
    act(() => vi.advanceTimersByTime(460));
    expect(screen.getByRole('status')).toHaveAccessibleName('Reading 5 passages');
    // Outgoing label still present for its exit animation.
    expect(screen.getByText('Searching the charge book')).toHaveClass('animate-status-out');
    expect(screen.getByText('Reading 5 passages')).toHaveClass('status-label-in');
    vi.useRealTimers();
  });

  it('says so when the model is slow', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'performance'] });
    render(<StatusIndicator stage="writing" />);
    const note = screen.getByText(/model is busy/);
    expect(note).toHaveClass('opacity-0');
    for (let i = 0; i < 4; i++) act(() => vi.advanceTimersByTime(460)); // paced through to "writing"
    act(() => vi.advanceTimersByTime(8100));
    expect(note).toHaveClass('opacity-100');
    vi.useRealTimers();
  });
});

describe('streamed chat', () => {
  it('shows live stages, streams the text, then shows sources and timings', async () => {
    let release;
    const gate = new Promise((r) => (release = r));
    global.fetch = vi.fn().mockResolvedValue(
      streamingResponse(
        [
          sse('status', { stage: 'understanding' }) + sse('status', { stage: 'searching' }),
          sse('status', { stage: 'reading', passages: 2, partial: false }) + sse('sources', { citations: CITATIONS }) + sse('status', { stage: 'writing' }),
          sse('delta', { text: 'Theft needs ' }),
          sse('delta', { text: 'dishonesty [1].' }) +
            sse('done', {
              answer: 'Theft needs dishonesty [1].',
              citations: [CITATIONS[0]],
              search_latency_ms: 30,
              llm_latency_ms: 900,
              total_latency_ms: 950,
              model: 'gemma-4-26b-a4b-it',
              partial: false,
              cached: false,
              search_results_count: 2,
            }),
        ],
        { gates: [undefined, undefined, gate] }
      )
    );

    render(<App />);
    fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: 'What is theft?' } });
    fireEvent.click(screen.getByLabelText('Send question'));

    // The passage count from "reading" survives the later "writing" event.
    await waitFor(() => expect(screen.getByRole('status')).toHaveAccessibleName('Reading 2 passages'), { timeout: 3000 });
    // Paused before the first text: the live stage indicator is showing
    // (paced through the stages, so allow it time to reach "writing").
    await waitFor(() => expect(screen.getByRole('status')).toHaveAccessibleName('Writing the answer'), { timeout: 3000 });
    expect(global.fetch.mock.calls[0][0]).toMatch(/\/api\/ask\/stream$/);

    await act(async () => release());
    await waitFor(() => expect(screen.getByText('gemma-4-26b-a4b-it')).toBeInTheDocument());
    expect(screen.getByTestId('assistant-message')).toHaveTextContent('Theft needs dishonesty');
    expect(screen.getByText('Sources (1)')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
    expect(screen.queryByTestId('streaming-caret')).not.toBeInTheDocument();
  });

  it('turns an error event into an error message', async () => {
    global.fetch = vi.fn().mockResolvedValue(
      streamingResponse([sse('status', { stage: 'understanding' }) + sse('error', { status: 503, detail: 'LLM service unavailable', retry_after: null })])
    );
    render(<App />);
    fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: 'Q?' } });
    fireEvent.click(screen.getByLabelText('Send question'));
    await waitFor(() => expect(screen.getByText('Error: LLM service unavailable')).toBeInTheDocument());
    expect(screen.getByRole('alert')).toHaveTextContent('LLM service unavailable');
  });

  it('reports a stream that ends without an answer', async () => {
    global.fetch = vi.fn().mockResolvedValue(streamingResponse([sse('status', { stage: 'writing' })]));
    render(<App />);
    fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: 'Q?' } });
    fireEvent.click(screen.getByLabelText('Send question'));
    await waitFor(() => expect(screen.getByText('Error: The answer was interrupted. Please try again.')).toBeInTheDocument());
    expect(screen.getByRole('alert')).toHaveTextContent('answer was interrupted');
  });

  it('falls back to /api/ask when the gateway has no streaming endpoint', async () => {
    global.fetch = vi.fn().mockResolvedValue(streamingResponse([], { status: 404 }));
    apiClient.post = vi.fn().mockResolvedValue({
      data: { answer: 'Fallback answer [1].', citations: [CITATIONS[0]], model: 'gpt-4o-mini', search_latency_ms: 1, llm_latency_ms: 1, total_latency_ms: 2, partial: false, cached: false },
    });
    render(<App />);
    fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: 'Q?' } });
    fireEvent.click(screen.getByLabelText('Send question'));
    await waitFor(() => expect(screen.getByTestId('assistant-message')).toHaveTextContent('Fallback answer 1.'));
    await waitFor(() => expect(screen.getByText('gpt-4o-mini')).toBeInTheDocument());
    expect(apiClient.post).toHaveBeenCalledWith('/api/ask', expect.objectContaining({ question: 'Q?' }), expect.anything());
  });
});

describe('smooth reveal', () => {
  it('reveals streamed text gradually, then completely', async () => {
    setMotion(false);
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'performance', 'setTimeout', 'setInterval'] });
    const long = 'Theft requires the dishonest appropriation of property belonging to another person [1].';
    const { default: MessageBubble } = await import('../src/components/MessageBubble');
    const msg = { id: 'x', role: 'assistant', content: long, streaming: true, animate: true, candidates: CITATIONS };
    const { rerender } = render(<MessageBubble message={msg} />);
    const el = screen.getByTestId('assistant-message');

    act(() => vi.advanceTimersByTime(100));
    const partway = el.textContent.length;
    expect(partway).toBeGreaterThan(0);
    expect(partway).toBeLessThan(long.length);
    expect(screen.getByTestId('streaming-caret')).toBeInTheDocument();

    rerender(<MessageBubble message={{ ...msg, streaming: false, citations: [CITATIONS[0]] }} />);
    act(() => vi.advanceTimersByTime(1000));
    expect(el.textContent).toContain('another person');
    expect(screen.queryByTestId('streaming-caret')).not.toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe('retry after a failed answer', () => {
  const okStream = () =>
    streamingResponse([
      sse('status', { stage: 'writing' }) +
        sse('done', {
          answer: 'Recovered answer [1].',
          citations: [CITATIONS[0]],
          search_latency_ms: 1,
          llm_latency_ms: 1,
          total_latency_ms: 2,
          model: 'gemma-4-26b-a4b-it',
          partial: false,
          cached: false,
        }),
    ]);
  const failedStream = (retryAfter = null) =>
    streamingResponse([sse('error', { status: 503, detail: 'LLM service unavailable', retry_after: retryAfter })]);

  async function askAndFail(retryAfter) {
    global.fetch = vi.fn().mockResolvedValueOnce(failedStream(retryAfter)).mockResolvedValueOnce(okStream());
    render(<App />);
    fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: 'What is theft?' } });
    fireEvent.click(screen.getByLabelText('Send question'));
    await waitFor(() => expect(screen.getByText('Error: LLM service unavailable')).toBeInTheDocument());
  }

  it('re-asks the same question in place, without duplicating it', async () => {
    await askAndFail(null);
    const retryButton = screen.getByRole('button', { name: 'Retry this question' });
    expect(retryButton).toBeEnabled();

    fireEvent.click(retryButton);
    await waitFor(() => expect(screen.getByTestId('assistant-message')).toHaveTextContent('Recovered answer 1.'));

    expect(screen.queryByText('Error: LLM service unavailable')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retry this question' })).not.toBeInTheDocument();
    // One question bubble in the chat (the title also shows in the sidebar and header).
    expect(within(screen.getByRole('log')).getAllByText('What is theft?')).toHaveLength(1);
    expect(global.fetch).toHaveBeenCalledTimes(2);
    expect(JSON.parse(global.fetch.mock.calls[1][1].body).question).toBe('What is theft?');
    // The error banner is cleared too.
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('counts down when the server asks to wait (e.g. circuit open)', async () => {
    await askAndFail(1);
    const button = screen.getByRole('button', { name: 'Retry in 1 second' });
    expect(button).toBeDisabled();
    expect(button).toHaveTextContent('Retry in 1s');
    // Real time: enabled once the server's wait has passed.
    await waitFor(() => expect(screen.getByRole('button', { name: 'Retry this question' })).toBeEnabled(), {
      timeout: 2500,
    });
  });

  it('is disabled while another answer is in progress', async () => {
    await askAndFail(null);
    // A new question that never finishes.
    global.fetch = vi.fn().mockReturnValue(new Promise(() => {}));
    fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: 'Another?' } });
    fireEvent.click(screen.getByLabelText('Send question'));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Retry this question' })).toBeDisabled());
  });
});
