import { API_URL, API_KEY, apiClient } from './axios_client';

/**
 * Parses a text/event-stream body incrementally. Feed it decoded text as it
 * arrives (chunks may split events anywhere); it calls onEvent(event, data)
 * for every complete event.
 */
export function createSseParser(onEvent) {
  let buffer = '';
  return (text) => {
    buffer += text.replace(/\r\n/g, '\n');
    let end;
    while ((end = buffer.indexOf('\n\n')) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = 'message';
      const data = [];
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) event = line.slice(6).trim();
        else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
      }
      if (data.length) {
        try {
          onEvent(event, JSON.parse(data.join('\n')));
        } catch {
          // Malformed event: skip it rather than abort the answer.
        }
      }
    }
  };
}

// An error shaped like an axios error, so describeError() handles both paths.
function httpError(status, data) {
  const err = new Error(data?.detail || `Request failed with status ${status}`);
  err.response = { status, data };
  return err;
}

/**
 * POST /api/ask/stream and report its events:
 *   status {stage, passages?, partial?}, sources {citations}, delta {text},
 *   done {...AskResponse}, error {status, detail, retry_after}.
 *
 * Falls back to the non-streaming /api/ask (reported as `status: writing`
 * then `done`) when the gateway has no streaming endpoint, so a newer
 * frontend still works against an older backend.
 */
export async function streamAsk(body, { onEvent, signal } = {}) {
  const headers = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'X-Request-ID': crypto.randomUUID?.() || Math.random().toString(36).slice(2),
  };
  if (API_KEY) headers['X-API-Key'] = API_KEY;

  const response = await fetch(`${API_URL.replace(/\/$/, '')}/api/ask/stream`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
    signal,
  });

  if (response.status === 404 || response.status === 405) {
    onEvent('status', { stage: 'writing' });
    const { data } = await apiClient.post('/api/ask', body, { signal });
    onEvent('done', data);
    return;
  }
  if (!response.ok) {
    let data = {};
    try {
      data = await response.json();
    } catch {
      // Non-JSON error page.
    }
    const retryAfter = response.headers?.get?.('Retry-After');
    throw httpError(response.status, retryAfter ? { ...data, retry_after: Number(retryAfter) } : data);
  }

  const feed = createSseParser(onEvent);
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    feed(decoder.decode(value, { stream: true }));
  }
  feed(decoder.decode() + '\n\n');
}

export { httpError };
