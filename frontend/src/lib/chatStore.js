// Conversations saved in the browser (localStorage), so users can return to
// past chats after closing the tab.
//
// Layout: a small index of all chats (id, title, dates) under INDEX_KEY, and
// each chat's messages under its own key, so listing chats never parses
// every message, and saving one chat rewrites only that chat.

export const INDEX_KEY = 'juris-chats';
export const ACTIVE_KEY = 'juris-active-chat';
export const chatKey = (id) => `juris-chat:${id}`;
// Where the previous version kept the single current chat (sessionStorage).
export const LEGACY_SESSION_KEY = 'juris-chat';

export const MAX_CHATS = 100;
export const MAX_TITLE_LENGTH = 80;

const store = () => window.localStorage;

/** A chat's default title: its first question, shortened. */
export function titleFrom(question) {
  const t = (question || '').replace(/\s+/g, ' ').trim();
  if (!t) return 'New chat';
  return t.length > 60 ? `${t.slice(0, 57).trimEnd()}…` : t;
}

export function cleanTitle(title) {
  return (title || '').replace(/\s+/g, ' ').trim().slice(0, MAX_TITLE_LENGTH);
}

// Fields worth keeping (no timers, live-stream state or animation flags).
const KEEP = [
  'id', 'role', 'content', 'question', 'citations', 'model', 'cached', 'partial', 'isError',
  'searchLatencyMs', 'llmLatencyMs', 'totalLatencyMs', 'standaloneQuestion', 'grounded', 'truncated',
];

/** Messages as stored. An answer still in progress is saved as interrupted,
 *  so after a reload it shows a Retry button instead of spinning forever. */
export function slimMessages(messages) {
  return messages.map((m) => {
    if (m.role === 'assistant' && (m.pending || m.streaming)) {
      return {
        id: m.id,
        role: 'assistant',
        question: m.question,
        isError: true,
        content: 'Error: The answer was interrupted. Please try again.',
      };
    }
    return Object.fromEntries(KEEP.filter((k) => m[k] !== undefined).map((k) => [k, m[k]]));
  });
}

function readJson(key, fallback) {
  try {
    const value = JSON.parse(store().getItem(key));
    return value ?? fallback;
  } catch {
    return fallback;
  }
}

/** All chats, most recently used first. */
export function listChats() {
  const chats = readJson(INDEX_KEY, []);
  if (!Array.isArray(chats)) return [];
  return chats
    .filter((c) => c && typeof c.id === 'string')
    .map((c) => ({
      id: c.id,
      title: cleanTitle(c.title) || 'New chat',
      createdAt: c.createdAt || 0,
      updatedAt: c.updatedAt || c.createdAt || 0,
      pinned: Boolean(c.pinned),
    }))
    .sort((a, b) => b.updatedAt - a.updatedAt);
}

export function writeIndex(chats) {
  try {
    store().setItem(INDEX_KEY, JSON.stringify(chats.slice(0, MAX_CHATS)));
    return true;
  } catch {
    return false;
  }
}

export function loadChat(id) {
  const messages = readJson(chatKey(id), []);
  return Array.isArray(messages) ? messages.filter((m) => m && m.id && m.role) : [];
}

/** Saves one chat's messages. Returns false when storage is full. */
export function writeChat(id, messages) {
  try {
    store().setItem(chatKey(id), JSON.stringify(slimMessages(messages)));
    return true;
  } catch {
    return false;
  }
}

export function removeChat(id) {
  try {
    store().removeItem(chatKey(id));
  } catch {
    // Storage unavailable: nothing to remove.
  }
}

export function getActiveChatId() {
  try {
    return store().getItem(ACTIVE_KEY);
  } catch {
    return null;
  }
}

export function setActiveChatId(id) {
  try {
    if (id) store().setItem(ACTIVE_KEY, id);
    else store().removeItem(ACTIVE_KEY);
  } catch {
    // Not remembered across reloads; harmless.
  }
}

/**
 * One-time import of the chat the previous version kept in sessionStorage,
 * so an open conversation is not lost on upgrade. Returns the new chat's
 * metadata, or null.
 */
export function migrateLegacySessionChat(now = Date.now()) {
  try {
    const raw = window.sessionStorage.getItem(LEGACY_SESSION_KEY);
    if (!raw) return null;
    window.sessionStorage.removeItem(LEGACY_SESSION_KEY);
    const messages = JSON.parse(raw);
    if (!Array.isArray(messages) || !messages.length) return null;
    const firstQuestion = messages.find((m) => m.role === 'user')?.content;
    const meta = { id: `${now}-imported`, title: titleFrom(firstQuestion), createdAt: now, updatedAt: now };
    if (!writeChat(meta.id, messages)) return null;
    writeIndex([meta, ...listChats()]);
    return meta;
  } catch {
    return null;
  }
}

/** Groups chats for the sidebar: Today, Yesterday, Previous 7 days, ... */
export function groupByDate(chats, now = new Date()) {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const day = 24 * 60 * 60 * 1000;
  const bucket = (t) => {
    if (t >= startOfToday) return 'Today';
    if (t >= startOfToday - day) return 'Yesterday';
    if (t >= startOfToday - 7 * day) return 'Previous 7 days';
    if (t >= startOfToday - 30 * day) return 'Previous 30 days';
    return 'Older';
  };
  const groups = [];
  for (const chat of chats) {
    const label = bucket(chat.updatedAt);
    const group = groups.find((g) => g.label === label);
    if (group) group.chats.push(chat);
    else groups.push({ label, chats: [chat] });
  }
  return groups;
}
