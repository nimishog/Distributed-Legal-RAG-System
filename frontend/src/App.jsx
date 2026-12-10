import { useState, useCallback, useEffect } from 'react';
import LandingPage from './pages/LandingPage';
import ChatPage from './pages/ChatPage';
import { checkHealth } from './api/axios_client';
import { usePath } from './lib/router';
import { useTheme } from './lib/theme';
import { useConversations } from './lib/useConversations';

function App() {
  const [path, navigate] = usePath();
  const { theme, toggleTheme } = useTheme();
  // 'checking' | 'online' | 'offline'.
  const [backendStatus, setBackendStatus] = useState('checking');
  const markOnline = useCallback(() => setBackendStatus('online'), []);
  // Conversations live above the routes, so they survive a trip to the
  // landing page and back (and are saved in the browser).
  const chat = useConversations(markOnline);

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
