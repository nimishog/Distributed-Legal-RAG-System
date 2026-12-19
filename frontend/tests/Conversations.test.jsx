import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within, act } from '@testing-library/react';
import App from '../src/App';
import { apiClient } from '../src/api/axios_client';
import {
  ACTIVE_KEY,
  INDEX_KEY,
  LEGACY_SESSION_KEY,
  chatKey,
  groupByDate,
  listChats,
  loadChat,
  migrateLegacySessionChat,
  titleFrom,
  writeChat,
  writeIndex,
} from '../src/lib/chatStore';

const sse = (event, data) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`;
const done = (answer) =>
  sse('done', { answer, citations: [], model: 'gemma-4-26b-a4b-it', search_latency_ms: 1, llm_latency_ms: 1, total_latency_ms: 2, partial: false, cached: false });

function streamOf(text, gate) {
  const encoder = new TextEncoder();
  let sent = false;
  return {
    ok: true,
    status: 200,
    body: {
      getReader: () => ({
        read: async () => {
          if (gate) await gate;
          if (sent) return { done: true, value: undefined };
          sent = true;
          return { done: false, value: encoder.encode(text) };
        },
      }),
    },
  };
}
const answering = (answer) => streamOf(sse('status', { stage: 'writing' }) + done(answer));

function ask(question) {
  fireEvent.change(screen.getByLabelText('Legal question input'), { target: { value: question } });
  fireEvent.click(screen.getByLabelText('Send question'));
}
const sidebar = () => within(screen.getByRole('navigation', { name: 'Conversations' }));
const chatLog = () => within(screen.getByRole('log'));
const sentBody = (n) => JSON.parse(global.fetch.mock.calls[n][1].body);

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  window.history.pushState({}, '', '/chat');
  apiClient.get = vi.fn().mockReturnValue(new Promise(() => {}));
  window.matchMedia = vi.fn().mockImplementation((q) => ({
    // Desktop layout (sidebar open) and reduced motion (instant text).
    matches: q.includes('reduce') || q.includes('min-width'),
    addEventListener() {},
    removeEventListener() {},
  }));
});

afterEach(() => {
  vi.restoreAllMocks();
  delete global.fetch;
});

describe('chat store', () => {
  it('titles a chat from its first question', () => {
    expect(titleFrom('  What is   theft? ')).toBe('What is theft?');
    expect(titleFrom('x'.repeat(100))).toHaveLength(58);
    expect(titleFrom('')).toBe('New chat');
  });

  it('lists chats newest first and survives corrupt data', () => {
    writeIndex([
      { id: 'a', title: 'Old', createdAt: 1, updatedAt: 1 },
      { id: 'b', title: 'New', createdAt: 2, updatedAt: 5 },
    ]);
    expect(listChats().map((c) => c.id)).toEqual(['b', 'a']);
    localStorage.setItem(INDEX_KEY, '{broken');
    expect(listChats()).toEqual([]);
    localStorage.setItem(chatKey('x'), 'nope');
    expect(loadChat('x')).toEqual([]);
  });

  it('saves an unfinished answer as interrupted so it can be retried', () => {
    writeChat('c', [
      { id: 'u', role: 'user', content: 'Q' },
      { id: 'a', role: 'assistant', question: 'Q', content: 'half', streaming: true, candidates: [{}] },
    ]);
    expect(loadChat('c')[1]).toMatchObject({ isError: true, question: 'Q', content: expect.stringContaining('interrupted') });
  });

  it('groups chats by when they were last used', () => {
    const now = new Date(2026, 11, 10, 15, 0);
    const day = 864e5;
    const groups = groupByDate(
      [
        { id: '1', updatedAt: now.getTime() - 1000 },
        { id: '2', updatedAt: now.getTime() - day },
        { id: '3', updatedAt: now.getTime() - 3 * day },
        { id: '4', updatedAt: now.getTime() - 20 * day },
        { id: '5', updatedAt: now.getTime() - 90 * day },
      ],
      now
    );
    expect(groups.map((g) => g.label)).toEqual(['Today', 'Yesterday', 'Previous 7 days', 'Previous 30 days', 'Older']);
  });

  it('imports the chat the previous version kept for the session', () => {
    sessionStorage.setItem(
      LEGACY_SESSION_KEY,
      JSON.stringify([
        { id: 'u', role: 'user', content: 'Old session question?' },
        { id: 'a', role: 'assistant', question: 'Old session question?', content: 'Old answer.' },
      ])
    );
    const meta = migrateLegacySessionChat();
    expect(meta.title).toBe('Old session question?');
    expect(listChats()[0].id).toBe(meta.id);
    expect(loadChat(meta.id)).toHaveLength(2);
    expect(sessionStorage.getItem(LEGACY_SESSION_KEY)).toBeNull();
  });
});

describe('conversations in the sidebar', () => {
  it('saves a new chat, lists it, and reopens it after a reload', async () => {
    global.fetch = vi.fn().mockResolvedValueOnce(answering('Theft needs intent.'));
    const { unmount } = render(<App />);
    expect(sidebar().getByText(/conversations will appear here/)).toBeInTheDocument();

    ask('What is theft?');
    await waitFor(() => expect(chatLog().getByText('Theft needs intent.')).toBeInTheDocument());
    expect(sidebar().getByRole('button', { name: 'What is theft?' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('banner')).toHaveTextContent('What is theft?');

    const [meta] = listChats();
    expect(meta.title).toBe('What is theft?');
    expect(loadChat(meta.id).map((m) => m.content)).toEqual(['What is theft?', 'Theft needs intent.']);
    expect(localStorage.getItem(ACTIVE_KEY)).toBe(meta.id);

    unmount();
    render(<App />); // a reload
    expect(chatLog().getByText('Theft needs intent.')).toBeInTheDocument();
    expect(sidebar().getByText('Today')).toBeInTheDocument();
  });

  it('switches between chats; a follow-up uses only its own chat history', async () => {
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(answering('Answer about theft.'))
      .mockResolvedValueOnce(answering('Answer about assault.'))
      .mockResolvedValueOnce(answering('Theft follow-up answer.'));
    render(<App />);

    ask('Theft question?');
    await waitFor(() => expect(chatLog().getByText('Answer about theft.')).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole('button', { name: 'New chat' })[0]);
    expect(screen.getByText('Ask a legal question')).toBeInTheDocument();
    ask('Assault question?');
    await waitFor(() => expect(chatLog().getByText('Answer about assault.')).toBeInTheDocument());
    expect(sentBody(1).history).toEqual([]); // a new chat starts with no history

    fireEvent.click(sidebar().getByRole('button', { name: 'Theft question?' }));
    expect(chatLog().getByText('Answer about theft.')).toBeInTheDocument();
    expect(chatLog().queryByText('Answer about assault.')).not.toBeInTheDocument();

    ask('And the second element?');
    await waitFor(() => expect(chatLog().getByText('Theft follow-up answer.')).toBeInTheDocument());
    expect(sentBody(2).history).toEqual([{ question: 'Theft question?', answer: 'Answer about theft.' }]);
    // The chat just used moves to the top.
    expect(sidebar().getAllByTestId('conversation')[0]).toHaveTextContent('Theft question?');
  });

  it('renames a chat from its menu', async () => {
    global.fetch = vi.fn().mockResolvedValueOnce(answering('A.'));
    render(<App />);
    ask('Original title?');
    await waitFor(() => expect(chatLog().getByText('A.')).toBeInTheDocument());

    fireEvent.click(sidebar().getByRole('button', { name: 'Options for Original title?' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));
    const input = screen.getByLabelText('Chat name');
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: '  Theft research  ' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    expect(sidebar().getByRole('button', { name: 'Theft research' })).toBeInTheDocument();
    expect(screen.getByRole('banner')).toHaveTextContent('Theft research');
    expect(listChats()[0].title).toBe('Theft research');
  });

  it('cancels a rename with Escape', async () => {
    global.fetch = vi.fn().mockResolvedValueOnce(answering('A.'));
    render(<App />);
    ask('Keep me?');
    await waitFor(() => expect(chatLog().getByText('A.')).toBeInTheDocument());
    fireEvent.click(sidebar().getByRole('button', { name: 'Options for Keep me?' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));
    fireEvent.change(screen.getByLabelText('Chat name'), { target: { value: 'Changed' } });
    fireEvent.keyDown(screen.getByLabelText('Chat name'), { key: 'Escape' });
    expect(sidebar().getByRole('button', { name: 'Keep me?' })).toBeInTheDocument();
  });

  it('deletes a chat after confirmation, and keeps it when cancelled', async () => {
    global.fetch = vi.fn().mockResolvedValueOnce(answering('A.'));
    render(<App />);
    ask('Delete me?');
    await waitFor(() => expect(chatLog().getByText('A.')).toBeInTheDocument());
    const id = listChats()[0].id;

    fireEvent.click(sidebar().getByRole('button', { name: 'Options for Delete me?' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' }));
    expect(sidebar().getByRole('button', { name: 'Delete me?' })).toBeInTheDocument();

    fireEvent.click(sidebar().getByRole('button', { name: 'Options for Delete me?' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));
    expect(screen.getByRole('alertdialog')).toHaveAccessibleName('Delete "Delete me?"?');
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete' }));

    expect(sidebar().queryByRole('button', { name: 'Delete me?' })).not.toBeInTheDocument();
    expect(screen.getByText('Ask a legal question')).toBeInTheDocument(); // it was open
    expect(listChats()).toEqual([]);
    expect(localStorage.getItem(chatKey(id))).toBeNull();
  });

  it('keeps streaming an answer into its own chat after switching away', async () => {
    let release;
    const gate = new Promise((r) => (release = r));
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(answering('First chat answer.'))
      .mockResolvedValueOnce(streamOf(sse('status', { stage: 'writing' }) + done('Late answer.'), gate));
    render(<App />);
    ask('First?');
    await waitFor(() => expect(chatLog().getByText('First chat answer.')).toBeInTheDocument());

    fireEvent.click(screen.getAllByRole('button', { name: 'New chat' })[0]);
    ask('Slow one?');
    await waitFor(() => expect(sidebar().getByRole('img', { name: 'Answering' })).toBeInTheDocument());

    // Switch back while the second chat is still answering.
    fireEvent.click(sidebar().getByRole('button', { name: 'First?' }));
    expect(screen.getByLabelText('Legal question input')).toHaveAttribute(
      'placeholder',
      'Waiting for the answer in your other chat…'
    );

    await act(async () => release());
    await waitFor(() => expect(sidebar().queryByRole('img', { name: 'Answering' })).not.toBeInTheDocument());
    expect(chatLog().queryByText('Late answer.')).not.toBeInTheDocument(); // not in this chat
    fireEvent.click(sidebar().getByRole('button', { name: 'Slow one?' }));
    expect(chatLog().getByText('Late answer.')).toBeInTheDocument();
    const slow = listChats().find((c) => c.title === 'Slow one?');
    expect(loadChat(slow.id).map((m) => m.content)).toContain('Late answer.');
  });

  it('drops the oldest chats when browser storage is full', async () => {
    writeIndex([{ id: 'old', title: 'Old chat', createdAt: 1, updatedAt: 1 }]);
    writeChat('old', [{ id: 'u', role: 'user', content: 'old' }]);
    const realSetItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (key, value) {
      const chats = Object.keys(localStorage).filter((k) => k.startsWith('juris-chat:'));
      if (key.startsWith('juris-chat:') && !chats.includes(key) && chats.length >= 1) {
        throw new DOMException('full', 'QuotaExceededError');
      }
      return realSetItem.call(this, key, value);
    });
    global.fetch = vi.fn().mockResolvedValueOnce(answering('New answer.'));
    render(<App />);
    ask('New chat?');
    await waitFor(() => expect(chatLog().getByText('New answer.')).toBeInTheDocument());
    await waitFor(() => expect(sidebar().queryByRole('button', { name: 'Old chat' })).not.toBeInTheDocument());
    expect(listChats().map((c) => c.title)).toEqual(['New chat?']);
    expect(loadChat(listChats()[0].id)).toHaveLength(2);
  });
});

describe('documentation menu', () => {
  it('opens from the book icon next to the status and closes with Escape', () => {
    render(<App />);
    const button = screen.getByRole('button', { name: 'Documentation and resources' });
    expect(button).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(button);
    expect(button).toHaveAttribute('aria-expanded', 'true');
    const menu = screen.getByRole('menu', { name: 'Documentation and resources' });
    expect(within(menu).getByText('Engineering')).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: /Benchmarks/ })).toHaveAttribute('target', '_blank');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('menu', { name: 'Documentation and resources' })).not.toBeInTheDocument();
  });
});

describe('pinning', () => {
  it('pins and unpins from the menu; pinned chats come first and stay pinned', async () => {
    global.fetch = vi
      .fn()
      .mockResolvedValueOnce(answering('Old answer.'))
      .mockResolvedValueOnce(answering('New answer.'));
    const { unmount } = render(<App />);
    ask('Older chat?');
    await waitFor(() => expect(chatLog().getByText('Old answer.')).toBeInTheDocument());
    fireEvent.click(screen.getAllByRole('button', { name: 'New chat' })[0]);
    ask('Newer chat?');
    await waitFor(() => expect(chatLog().getByText('New answer.')).toBeInTheDocument());
    expect(sidebar().getAllByTestId('conversation')[0]).toHaveTextContent('Newer chat?');

    fireEvent.click(sidebar().getByRole('button', { name: 'Options for Older chat?' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Pin' }));

    const pinnedSection = within(sidebar().getByRole('region', { name: 'Pinned' }));
    expect(pinnedSection.getByText('Older chat?')).toBeInTheDocument();
    expect(sidebar().getAllByTestId('conversation')[0]).toHaveTextContent('Older chat?');
    expect(listChats().find((c) => c.title === 'Older chat?').pinned).toBe(true);

    unmount();
    render(<App />); // still pinned after a reload
    expect(within(sidebar().getByRole('region', { name: 'Pinned' })).getByText('Older chat?')).toBeInTheDocument();

    fireEvent.click(sidebar().getByRole('button', { name: 'Options for Older chat?' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Unpin' }));
    expect(sidebar().queryByRole('region', { name: 'Pinned' })).not.toBeInTheDocument();
  });

  it('pins the open chat from the header button', async () => {
    global.fetch = vi.fn().mockResolvedValueOnce(answering('A.'));
    render(<App />);
    expect(screen.queryByRole('button', { name: 'Pin chat' })).not.toBeInTheDocument(); // nothing to pin yet
    ask('Header pin?');
    await waitFor(() => expect(chatLog().getByText('A.')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Pin chat' }));
    expect(screen.getByRole('button', { name: 'Unpin chat' })).toHaveAttribute('aria-pressed', 'true');
    expect(within(sidebar().getByRole('region', { name: 'Pinned' })).getByText('Header pin?')).toBeInTheDocument();
  });
});

describe('copy buttons', () => {
  it('copies the question and the answer', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    global.fetch = vi.fn().mockResolvedValueOnce(answering('Theft needs **intent**.'));
    render(<App />);
    ask('What is theft?');
    await waitFor(() => expect(chatLog().getByText('intent')).toBeInTheDocument());

    fireEvent.click(chatLog().getByRole('button', { name: 'Copy question' }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith('What is theft?'));
    await waitFor(() => expect(chatLog().getByRole('button', { name: 'Copied' })).toBeInTheDocument());

    fireEvent.click(chatLog().getByRole('button', { name: 'Copy answer' }));
    await waitFor(() => expect(writeText).toHaveBeenLastCalledWith('Theft needs **intent**.'));
  });

  it('falls back when the Clipboard API is unavailable', async () => {
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
    document.execCommand = vi.fn().mockReturnValue(true);
    const { copyText } = await import('../src/components/CopyButton');
    expect(await copyText('hello')).toBe(true);
    expect(document.execCommand).toHaveBeenCalledWith('copy');
  });
});

describe('sidebar open and close', () => {
  it('animates by width and is hidden from keyboard and screen readers when closed', () => {
    render(<App />);
    const aside = screen.getByLabelText('Sidebar');
    expect(aside).toHaveAttribute('data-state', 'open');
    expect(aside.className).toContain('transition-[transform,width]');
    expect(aside).not.toHaveAttribute('inert');

    fireEvent.click(screen.getByRole('button', { name: 'Close sidebar' }));
    expect(aside).toHaveAttribute('data-state', 'closed');
    expect(aside).toHaveAttribute('inert');
    expect(aside).toHaveAttribute('aria-hidden', 'true');
    expect(aside.className).toContain('md:w-0');

    fireEvent.click(screen.getByRole('button', { name: 'Open sidebar' }));
    expect(aside).toHaveAttribute('data-state', 'open');
    expect(aside.className).toContain('md:w-72');
  });
});

describe('out-of-context answers', () => {
  it('flags a general answer at its end and keeps the flag when the chat is reloaded', async () => {
    const general = sse('status', { stage: 'writing' }) + sse('done', {
      answer: 'Paris is the capital of France.', citations: [], model: 'gemma-4-26b-a4b-it',
      search_latency_ms: 1, llm_latency_ms: 1, total_latency_ms: 2, partial: false, cached: false, grounded: false,
    });
    global.fetch = vi.fn().mockResolvedValueOnce(streamOf(general));
    const { unmount } = render(<App />);
    ask('What is the capital of France?');
    expect(await chatLog().findByTestId('general-answer-notice')).toHaveTextContent('Outside the Charge Book');
    unmount();

    render(<App />);
    expect(await chatLog().findByText('Paris is the capital of France.')).toBeInTheDocument();
    expect(chatLog().getByTestId('general-answer-notice')).toBeInTheDocument();
  });

  it('does not flag a grounded answer', async () => {
    global.fetch = vi.fn().mockResolvedValueOnce(answering('Theft requires appropriation.'));
    render(<App />);
    ask('What is theft?');
    expect(await chatLog().findByText('Theft requires appropriation.')).toBeInTheDocument();
    expect(chatLog().queryByTestId('general-answer-notice')).not.toBeInTheDocument();
  });
});
