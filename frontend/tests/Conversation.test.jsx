import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import App from '../src/App';
import { apiClient } from '../src/api/axios_client';
import { historyBefore } from '../src/lib/conversation';

const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;

function streamOf(events) {
  const encoder = new TextEncoder();
  let sent = false;
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () => {
          if (sent) return { done: true, value: undefined };
          sent = true;
          return { done: false, value: encoder.encode(events.join('')) };
        },
      }),
    },
  };
}

const answerStream = (answer, extra = {}) =>
  streamOf([
    sse('status', { stage: 'understanding', follow_up: Boolean(extra.standalone_question) }),
    sse('done', {
      answer,
      citations: [],
      model: 'gemma-4-26b-a4b-it',
      search_latency_ms: 1,
      llm_latency_ms: 1,
      total_latency_ms: 2,
      partial: false,
      cached: false,
      ...extra,
    }),
  ]);

function ask(question) {
  fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: question } });
  fireEvent.click(screen.getByLabelText('Send question'));
}

const sentBody = (call) => JSON.parse(global.fetch.mock.calls[call][1].body);

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.history.pushState({}, '', '/chat');
  apiClient.get = vi.fn().mockReturnValue(new Promise(() => {}));
  window.matchMedia = vi.fn().mockImplementation((q) => ({ matches: q.includes('reduce'), addEventListener() {}, removeEventListener() {} }));
});

afterEach(() => {
  vi.restoreAllMocks();
  delete global.fetch;
});

describe('historyBefore', () => {
  const msgs = [
    { id: 'u1', role: 'user', content: 'Q1' },
    { id: 'a1', role: 'assistant', question: 'Q1', content: 'A1 [1]' },
    { id: 'u2', role: 'user', content: 'Q2' },
    { id: 'a2', role: 'assistant', question: 'Q2', content: 'Error: busy', isError: true },
    { id: 'u3', role: 'user', content: 'Q3' },
    { id: 'a3', role: 'assistant', question: 'Q3', content: 'A3' },
    { id: 'u4', role: 'user', content: 'Q4' },
    { id: 'a4', role: 'assistant', question: 'Q4', content: '', pending: true },
  ];

  it('pairs completed answers with their questions, skipping failures and pending ones', () => {
    expect(historyBefore(msgs)).toEqual([
      { question: 'Q1', answer: 'A1 [1]' },
      { question: 'Q3', answer: 'A3' },
    ]);
  });

  it('only includes turns before the given answer', () => {
    expect(historyBefore(msgs, 'a3')).toEqual([{ question: 'Q1', answer: 'A1 [1]' }]);
    expect(historyBefore(msgs, 'a1')).toEqual([]);
  });

  it('keeps only the most recent turns', () => {
    const many = Array.from({ length: 10 }, (_, i) => [
      { id: `u${i}`, role: 'user', content: `Q${i}` },
      { id: `a${i}`, role: 'assistant', question: `Q${i}`, content: `A${i}` },
    ]).flat();
    const h = historyBefore(many);
    expect(h).toHaveLength(6);
    expect(h[0].question).toBe('Q4');
  });
});

describe('follow-up questions in the chat', () => {
  it('sends the earlier turns with a follow-up and shows how it was searched', async () => {
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(answerStream('Theft needs appropriation and intent.'))
      .mockResolvedValueOnce(
        answerStream('Intent means intending to permanently deprive.', {
          standalone_question: 'What does intention to permanently deprive mean for theft?',
        })
      );
    render(<App />);

    ask('What must the prosecution prove for theft?');
    await waitFor(() => expect(screen.getByText(/Theft needs appropriation/)).toBeInTheDocument());
    expect(sentBody(0).history).toEqual([]);

    ask('What about the second element?');
    await waitFor(() => expect(screen.getByText(/Intent means intending/)).toBeInTheDocument());
    expect(sentBody(1).history).toEqual([
      { question: 'What must the prosecution prove for theft?', answer: 'Theft needs appropriation and intent.' },
    ]);
    expect(screen.getByTestId('standalone-question')).toHaveTextContent(
      'Searched for: What does intention to permanently deprive mean for theft?'
    );
  });

  it('labels a follow-up while it is being understood', async () => {
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(answerStream('First.'))
      .mockResolvedValueOnce(streamOf([sse('status', { stage: 'understanding', follow_up: true })]))
      .mockReturnValue(new Promise(() => {}));
    render(<App />);
    ask('Q1');
    await waitFor(() => expect(screen.getByText('First.')).toBeInTheDocument());
    global.fetch.mockReset();
    // A stream that stays open after "understanding".
    global.fetch.mockResolvedValue({
      ok: true,
      status: 200,
      body: {
        getReader: () => {
          let sent = false;
          return {
            read: () =>
              sent
                ? new Promise(() => {})
                : ((sent = true), Promise.resolve({ done: false, value: new TextEncoder().encode(sse('status', { stage: 'understanding', follow_up: true })) })),
          };
        },
      },
    });
    ask('And then?');
    await waitFor(() => expect(screen.getByRole('status')).toHaveAccessibleName('Understanding your follow-up'));
  });

});
