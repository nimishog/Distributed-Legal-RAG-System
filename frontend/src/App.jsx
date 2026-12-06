import { useState, useCallback, useEffect } from 'react';
import ChatInterface from './components/ChatInterface';
import { apiClient, checkHealth, describeError } from './api/axios_client';

function generateId() {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 11)}`;
}

function App() {
  const [messages, setMessages] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState(null);
  // 'checking' | 'online' | 'offline'. The backend scales to zero, so the
  // first check may take a few seconds (cold start).
  const [backendStatus, setBackendStatus] = useState('checking');

  useEffect(() => {
    let cancelled = false;
    checkHealth()
      .then((h) => !cancelled && setBackendStatus(h.healthy ? 'online' : 'offline'))
      .catch(() => !cancelled && setBackendStatus('offline'));
    return () => {
      cancelled = true;
    };
  }, []);

  const sendMessage = useCallback(async (question) => {
    const userMessage = { id: generateId(), role: 'user', content: question };
    setMessages((prev) => [...prev, userMessage]);
    setIsLoading(true);
    setError(null);

    try {
      const response = await apiClient.post('/api/ask', {
        question,
        top_k: 5,
        include_citations: true,
      });

      const assistantMessage = {
        id: generateId(),
        role: 'assistant',
        content: response.data.answer,
        citations: response.data.citations,
        searchLatencyMs: response.data.search_latency_ms,
        llmLatencyMs: response.data.llm_latency_ms,
        totalLatencyMs: response.data.total_latency_ms,
        model: response.data.model,
        cached: response.data.cached,
        partial: response.data.partial,
      };

      setMessages((prev) => [...prev, assistantMessage]);
      setBackendStatus('online');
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
  }, []);

  const clearChat = useCallback(() => {
    setMessages([]);
    setError(null);
  }, []);

  return (
    <div className="min-h-screen bg-legal-darker flex flex-col">
      <header className="bg-legal-dark border-b border-legal-accent px-6 py-4">
        <div className="max-w-4xl mx-auto flex items-center justify-between">
          <div className="flex items-center gap-3">
            <span className="text-2xl">⚖</span>
            <h1 className="text-xl font-bold text-white">Legal RAG</h1>
            <span className="px-2 py-0.5 text-xs font-medium bg-primary-600 text-white rounded-full">
              Distributed
            </span>
          </div>
          <div className="flex items-center gap-4 text-sm text-gray-400">
            <span className="flex items-center gap-1" data-testid="backend-status">
              <span
                className={`w-2 h-2 rounded-full ${
                  backendStatus === 'online'
                    ? 'bg-green-500'
                    : backendStatus === 'offline'
                    ? 'bg-red-500'
                    : 'bg-yellow-500 animate-pulse'
                }`}
              ></span>
              {backendStatus === 'online' ? 'Connected' : backendStatus === 'offline' ? 'Offline' : 'Waking up…'}
            </span>
          </div>
        </div>
      </header>

      <main className="flex-1 flex flex-col max-w-4xl mx-auto w-full p-6">
        <ChatInterface
          messages={messages}
          isLoading={isLoading}
          error={error}
          onSendMessage={sendMessage}
          onClearChat={clearChat}
          onDismissError={() => setError(null)}
        />
      </main>

      <footer className="bg-legal-dark border-t border-legal-accent px-6 py-3">
        <div className="max-w-4xl mx-auto text-center text-xs text-gray-500">
          Distributed Legal RAG • Victorian Criminal Charge Book corpus • sharded C++ vector search • not legal advice
        </div>
      </footer>
    </div>
  );
}

export default App;