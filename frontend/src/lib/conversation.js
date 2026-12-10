// Conversation memory: the earlier turns sent with each question, so
// follow-ups make sense. (Saving chats in the browser: chatStore.js.)

// Turns sent with a question. The gateway uses the last 4; a couple more is
// harmless and keeps the client independent of that setting.
export const MAX_HISTORY_TURNS = 6;
// The gateway accepts answers up to 8,000 characters and trims them further.
const MAX_ANSWER_CHARS = 4000;

/**
 * The completed question/answer pairs before the assistant message `beforeId`
 * (or before the end), oldest first. Failed or unfinished answers are left
 * out: they are not part of what the user and assistant actually said.
 */
export function historyBefore(messages, beforeId = null) {
  const end = beforeId ? messages.findIndex((m) => m.id === beforeId) : messages.length;
  const upto = messages.slice(0, end === -1 ? messages.length : end);
  const turns = [];
  for (let i = 0; i < upto.length; i++) {
    const m = upto[i];
    if (m.role !== 'assistant' || m.isError || m.pending || m.streaming || !m.content) continue;
    const question = m.question || (upto[i - 1]?.role === 'user' ? upto[i - 1].content : null);
    if (!question) continue;
    turns.push({ question, answer: m.content.slice(0, MAX_ANSWER_CHARS) });
  }
  return turns.slice(-MAX_HISTORY_TURNS);
}
