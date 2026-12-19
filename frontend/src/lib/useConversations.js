import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { describeError } from '../api/axios_client';
import { httpError, streamAsk } from '../api/stream';
import { historyBefore } from './conversation';
import {
  cleanTitle,
  getActiveChatId,
  listChats,
  loadChat,
  migrateLegacySessionChat,
  removeChat,
  setActiveChatId,
  slimMessages,
  titleFrom,
  writeChat,
  writeIndex,
} from './chatStore';

export function generateId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}

// A fresh assistant message waiting for its answer. It keeps the question so
// a failed answer can be retried.
function pendingAnswer(id, question) {
  return {
    id,
    role: 'assistant',
    question,
    content: '',
    pending: true,
    animate: true,
    stage: 'understanding',
    startedAt: performance.now(),
  };
}

// Seconds the server asked us to wait before retrying, if it said.
function retryAfterSeconds(err) {
  const fromBody = err?.response?.data?.retry_after;
  const fromHeader = err?.response?.headers?.['retry-after'];
  const seconds = Number(fromBody ?? fromHeader);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : null;
}

const inProgress = (messages) => messages.some((m) => m.pending || m.streaming);

/**
 * All conversations, saved in the browser.
 *
 * - `chats`: metadata for the sidebar, most recently used first.
 * - The active chat's messages (`messages`); other chats are loaded from
 *   storage when opened.
 * - Questions carry their chat's earlier turns, so follow-ups work in any
 *   conversation, including ones reopened days later.
 * - Answers stream as before (POST /api/ask/stream). One answer runs at a
 *   time; switching chats does not cancel it: it finishes, and is saved, in
 *   the chat it belongs to (`busyId`).
 * - A new chat only appears in the list once its first question is sent.
 */
export function useConversations(onReachedBackend) {
  const [initial] = useState(() => {
    migrateLegacySessionChat();
    const chats = listChats();
    const remembered = getActiveChatId();
    const activeId = chats.some((c) => c.id === remembered) ? remembered : null;
    return { chats, activeId, threads: activeId ? { [activeId]: loadChat(activeId) } : {} };
  });
  const [chats, setChats] = useState(initial.chats);
  const [activeId, setActiveId] = useState(initial.activeId);
  const [threads, setThreads] = useState(initial.threads);
  const [busyId, setBusyId] = useState(null);
  const [error, setError] = useState(null);

  const inFlight = useRef(null); // { controller, chatId }
  const threadsRef = useRef(threads);
  threadsRef.current = threads;
  const chatsRef = useRef(chats);
  chatsRef.current = chats;
  const activeRef = useRef(activeId);
  activeRef.current = activeId;
  const saved = useRef({}); // chatId -> messages array last written

  useEffect(() => () => inFlight.current?.controller.abort(), []);
  useEffect(() => setActiveChatId(activeId), [activeId]);
  useEffect(() => {
    writeIndex(chats);
  }, [chats]);

  // Save chats whose messages changed, once their answer has finished (not on
  // every streamed chunk). If storage is full, drop the oldest other chats.
  useEffect(() => {
    for (const [id, messages] of Object.entries(threads)) {
      if (saved.current[id] === messages || inProgress(messages)) continue;
      if (!chatsRef.current.some((c) => c.id === id)) continue; // deleted meanwhile
      let ok = writeChat(id, messages);
      while (!ok) {
        const oldest = [...chatsRef.current].reverse().find((c) => c.id !== id);
        if (!oldest) break;
        removeChat(oldest.id);
        chatsRef.current = chatsRef.current.filter((c) => c.id !== oldest.id);
        setChats(chatsRef.current);
        ok = writeChat(id, messages);
      }
      saved.current[id] = messages;
    }
  }, [threads]);

  // Closing or reloading mid-answer: keep it as an interrupted, retryable answer.
  useEffect(() => {
    const onUnload = () => {
      for (const [id, messages] of Object.entries(threadsRef.current)) {
        if (inProgress(messages)) writeChat(id, slimMessages(messages));
      }
    };
    window.addEventListener('beforeunload', onUnload);
    return () => window.removeEventListener('beforeunload', onUnload);
  }, []);

  const updateThread = useCallback((chatId, fn) => {
    setThreads((prev) => ({ ...prev, [chatId]: fn(prev[chatId] || []) }));
  }, []);

  const touch = useCallback((chatId) => {
    const now = Date.now();
    setChats((prev) => {
      const chat = prev.find((c) => c.id === chatId);
      if (!chat) return prev;
      return [{ ...chat, updatedAt: now }, ...prev.filter((c) => c.id !== chatId)];
    });
  }, []);

  // Streams the answer to `question` into message `msgId` of chat `chatId`.
  const answer = useCallback(
    async (chatId, msgId, question, history) => {
      const update = (patch) =>
        updateThread(chatId, (msgs) =>
          msgs.map((m) => (m.id === msgId ? { ...m, ...(typeof patch === 'function' ? patch(m) : patch) } : m))
        );

      setBusyId(chatId);
      setError(null);
      const controller = new AbortController();
      inFlight.current = { controller, chatId };
      let failed = null;
      let finished = false;

      try {
        await streamAsk(
          { question, top_k: 6, include_citations: true, history },
          {
            signal: controller.signal,
            onEvent: (event, data) => {
              if (event === 'status') {
                // Only some status events carry these fields; later ones must not erase them.
                update((m) => ({
                  stage: data.stage,
                  passages: data.passages ?? m.passages,
                  partial: data.partial ?? m.partial,
                  followUp: data.follow_up ?? m.followUp,
                }));
              } else if (event === 'sources') {
                update({ candidates: data.citations || [] });
              } else if (event === 'delta') {
                update((m) => ({ content: m.content + data.text, streaming: true, pending: false }));
              } else if (event === 'done') {
                finished = true;
                update({
                  content: data.answer,
                  citations: data.citations,
                  searchLatencyMs: data.search_latency_ms,
                  llmLatencyMs: data.llm_latency_ms,
                  totalLatencyMs: data.total_latency_ms,
                  model: data.model,
                  cached: data.cached,
                  partial: data.partial,
                  standaloneQuestion: data.standalone_question || null,
                  // false = not answered by the Charge Book: a general answer
                  // from the model. Absent (older servers) counts as grounded.
                  grounded: data.grounded !== false,
                  // The model stopped at the output-length limit mid-answer.
                  truncated: data.truncated === true,
                  pending: false,
                  streaming: false,
                });
              } else if (event === 'error') {
                failed = httpError(data.status, { detail: data.detail, retry_after: data.retry_after });
              }
            },
          }
        );
        if (failed) throw failed;
        // The connection closed without a final event (network drop, proxy timeout).
        if (!finished) throw new Error('The answer was interrupted. Please try again.');
        touch(chatId);
        onReachedBackend();
      } catch (err) {
        if (controller.signal.aborted) return; // the chat was deleted
        const errorMessage = describeError(err);
        // The banner belongs to the chat on screen; the error bubble stays in its own chat.
        if (activeRef.current === chatId) setError(errorMessage);
        update({
          content: `Error: ${errorMessage}`,
          isError: true,
          pending: false,
          streaming: false,
          // When the server says how long to wait (e.g. 5 s while the LLM
          // circuit is open), the Retry button counts down until then.
          retryAfter: retryAfterSeconds(err),
          failedAt: Date.now(),
        });
      } finally {
        if (inFlight.current?.controller === controller) {
          inFlight.current = null;
          setBusyId(null);
        }
      }
    },
    [onReachedBackend, touch, updateThread]
  );

  const sendMessage = useCallback(
    (question) => {
      if (inFlight.current) return undefined;
      let chatId = activeRef.current;
      const now = Date.now();
      if (!chatId) {
        // First question of a new chat: it now becomes a saved conversation.
        chatId = generateId();
        const meta = { id: chatId, title: titleFrom(question), createdAt: now, updatedAt: now };
        setChats((prev) => [meta, ...prev]);
        activeRef.current = chatId;
        setActiveId(chatId);
      } else {
        touch(chatId);
      }
      const history = historyBefore(threadsRef.current[chatId] || []);
      const msgId = generateId();
      updateThread(chatId, (msgs) => [
        ...msgs,
        { id: generateId(), role: 'user', content: question },
        pendingAnswer(msgId, question),
      ]);
      return answer(chatId, msgId, question, history);
    },
    [answer, touch, updateThread]
  );

  // Ask a failed question again, in place, with the conversation as it was
  // before that question.
  const retry = useCallback(
    (msgId) => {
      const chatId = activeRef.current;
      if (inFlight.current || !chatId) return undefined;
      const thread = threadsRef.current[chatId] || [];
      const failedMessage = thread.find((m) => m.id === msgId);
      if (!failedMessage?.isError || !failedMessage.question) return undefined;
      const history = historyBefore(thread, msgId);
      updateThread(chatId, (msgs) => msgs.map((m) => (m.id === msgId ? pendingAnswer(msgId, failedMessage.question) : m)));
      return answer(chatId, msgId, failedMessage.question, history);
    },
    [answer, updateThread]
  );

  const newChat = useCallback(() => {
    activeRef.current = null;
    setActiveId(null);
    setError(null);
  }, []);

  const selectChat = useCallback((id) => {
    if (!chatsRef.current.some((c) => c.id === id)) return;
    if (!threadsRef.current[id]) {
      const messages = loadChat(id);
      saved.current[id] = messages;
      setThreads((prev) => ({ ...prev, [id]: messages }));
    }
    activeRef.current = id;
    setActiveId(id);
    setError(null);
  }, []);

  const deleteChat = useCallback((id) => {
    if (inFlight.current?.chatId === id) {
      inFlight.current.controller.abort();
      inFlight.current = null;
      setBusyId(null);
    }
    removeChat(id);
    delete saved.current[id];
    setChats((prev) => prev.filter((c) => c.id !== id));
    setThreads((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    if (activeRef.current === id) {
      activeRef.current = null;
      setActiveId(null);
      setError(null);
    }
  }, []);

  const renameChat = useCallback((id, title) => {
    const clean = cleanTitle(title);
    if (!clean) return false;
    setChats((prev) => prev.map((c) => (c.id === id ? { ...c, title: clean } : c)));
    return true;
  }, []);

  // Pinned chats are listed first, in their own section.
  const togglePin = useCallback((id) => {
    setChats((prev) => prev.map((c) => (c.id === id ? { ...c, pinned: !c.pinned } : c)));
  }, []);

  const dismissError = useCallback(() => setError(null), []);

  const messages = useMemo(() => (activeId ? threads[activeId] || [] : []), [activeId, threads]);
  const activeChat = useMemo(() => chats.find((c) => c.id === activeId) || null, [chats, activeId]);

  return {
    chats,
    activeId,
    activeChat,
    messages,
    busyId,
    // An answer is streaming somewhere: one at a time, so sending waits.
    isLoading: busyId !== null,
    error,
    sendMessage,
    retry,
    newChat,
    selectChat,
    deleteChat,
    renameChat,
    togglePin,
    dismissError,
    // Kept for components that still call it.
    clearChat: newChat,
  };
}
