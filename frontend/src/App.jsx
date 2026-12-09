import { useState, useCallback, useEffect } from 'react';
import LandingPage from './pages/LandingPage';
import ChatPage from './pages/ChatPage';
import { apiClient, checkHealth, describeError } from './api/axios_client';
import { usePath } from './lib/router';
import { useTheme } from './lib/theme';

function generateId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}

// Chat state lives above the routes so a conversation survives a trip to
// the landing page and back.
function useChat(onReachedBackend) {
  const [messages, setMessages] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(null);

  const sendMessage = useCallback(
    async (question) => {
      setMessages((prev) => [...prev, { id: generateId(), role: 'user', content: question }]);
      setIsLoading(true);
      setError(null);

      try {
        const { data } = await apiClient.post('/api/ask', {
          question,
          top_k: 5,
          include_citations: true,
        });
        setMessages((prev) => [
          ...prev,
          {
            id: generateId(),
            role: 'assistant',
            content: data.answer,
            citations: data.citations,
            searchLatencyMs: data.search_latency_ms,
            llmLatencyMs: data.llm_latency_ms,
            totalLatencyMs: data.total_latency_ms,
            model: data.model,
            cached: data.cached,
            partial: data.partial,
          },
        ]);
        onReachedBackend();
      } catch (err) {
        const errorMessage = describeError(err);
        setError(errorMessage);
        setMessages((prev) => [
          ...prev,
          { id: generateId(), role: 'assistant', content: `Error: ${errorMessage}`, isError: true },
        ]);
      } finally {
        setIsLoading(false);
      }
    },
    [onReachedBackend]
  );

  const clearChat = useCallback(() => {
    setMessages([]);
    setError(null);
  }, []);

  const dismissError = useCallback(() => setError(null), []);

  return { messages, isLoading, error, sendMessage, clearChat, dismissError };
}

function App() {
  const [path, navigate] = usePath();
  const { theme, toggleTheme } = useTheme();
  // 'checking' | 'online' | 'offline'.
  const [backendStatus, setBackendStatus] = useState('checking');
  const markOnline = useCallback(() => setBackendStatus('online'), []);
  const chat = useChat(markOnline);

  // Runs on the landing page too: the backend scales to zero, so this also
  // wakes it while the visitor reads, and the first question is faster.
  useEffect(() => {
    let cancelled = false;
    checkHealth()
      .then((h) => !cancelled && setBackendStatus(h.healthy ? 'online' : 'offline'))
      .catch(() => !cancelled && setBackendStatus('offline'));
    return () => {
      cancelled = true;
    };
  }, []);

  if (path.replace(/\/+$/, '') === '/chat') {
    return (
      <ChatPage
        navigate={navigate}
        theme={theme}
        onToggleTheme={toggleTheme}
        backendStatus={backendStatus}
        chat={chat}
      />
    );
  }
  return <LandingPage navigate={navigate} theme={theme} onToggleTheme={toggleTheme} />;
}

export default App;
