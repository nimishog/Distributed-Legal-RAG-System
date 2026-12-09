import { useEffect, useState } from 'react';
import ChatInterface from '../components/ChatInterface';
import { APP_NAME, StatusPill, ThemeToggle, Wordmark } from '../components/Brand';
import { ExternalLinkIcon, ICONS_BY_NAME, MenuIcon, NewChatIcon, PanelLeftIcon, XIcon } from '../components/icons';
import { DOC_SECTIONS } from '../config/links';
import { Link } from '../lib/router';

function Sidebar({ open, onClose, navigate, onNewChat, backendStatus }) {
  return (
    <>
      {/* Mobile backdrop */}
      <div
        className={`fixed inset-0 z-30 bg-zinc-950/50 backdrop-blur-sm transition-opacity md:hidden ${
          open ? 'opacity-100' : 'pointer-events-none opacity-0'
        }`}
        onClick={onClose}
        aria-hidden="true"
      />
      <aside
        className={`fixed inset-y-0 left-0 z-40 flex w-72 flex-col border-r border-zinc-200 bg-zinc-50 transition-transform duration-300 dark:border-zinc-800/80 dark:bg-zinc-900/95 md:static md:z-auto md:bg-zinc-50/80 md:dark:bg-zinc-900/40 ${
          open ? 'translate-x-0' : '-translate-x-full md:hidden'
        }`}
        aria-label="Sidebar"
      >
        <div className="flex h-14 items-center justify-between px-4">
          <Link to="/" navigate={navigate} className="focus-ring rounded-lg" aria-label={`${APP_NAME} home`}>
            <Wordmark />
          </Link>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="Close sidebar">
            <XIcon className="h-[18px] w-[18px] md:hidden" />
            <PanelLeftIcon className="hidden h-[18px] w-[18px] md:block" />
          </button>
        </div>

        <div className="px-3 pt-2">
          <button
            type="button"
            onClick={onNewChat}
            className="focus-ring flex w-full items-center gap-2.5 rounded-xl border border-zinc-200 bg-white px-3 py-2.5 text-sm font-medium text-zinc-800 shadow-sm transition hover:border-zinc-300 dark:border-zinc-700/80 dark:bg-zinc-800/60 dark:text-zinc-100 dark:hover:bg-zinc-800"
          >
            <NewChatIcon className="h-4 w-4" />
            New chat
          </button>
        </div>

        <nav className="scrollbar-thin mt-4 flex-1 overflow-y-auto px-3 pb-4" aria-label="Documentation">
          {DOC_SECTIONS.map((section) => (
            <div key={section.title} className="mb-5">
              <h2 className="px-3 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-500">
                {section.title}
              </h2>
              <ul>
                {section.items.map((item) => {
                  const Icon = ICONS_BY_NAME[item.icon];
                  return (
                    <li key={item.label}>
                      <a
                        href={item.href}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="focus-ring group flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-zinc-600 transition hover:bg-zinc-200/60 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800/70 dark:hover:text-zinc-100"
                      >
                        {Icon && <Icon className="h-4 w-4 shrink-0" />}
                        <span className="flex-1 truncate">{item.label}</span>
                        <ExternalLinkIcon className="h-3 w-3 opacity-0 transition group-hover:opacity-60" />
                      </a>
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </nav>

        <div className="border-t border-zinc-200 p-3 dark:border-zinc-800/80">
          <StatusPill status={backendStatus} />
          <p className="mt-3 px-1 text-[11px] leading-relaxed text-zinc-400 dark:text-zinc-500">
            Victorian Criminal Charge Book corpus. Research assistance only, not legal advice.
          </p>
        </div>
      </aside>
    </>
  );
}

function ChatPage({ navigate, theme, onToggleTheme, backendStatus, chat }) {
  // Open by default on desktop, closed on phones.
  const [sidebarOpen, setSidebarOpen] = useState(() => window.matchMedia?.('(min-width: 768px)')?.matches ?? true);

  useEffect(() => {
    document.title = `Chat · ${APP_NAME}`;
  }, []);

  const closeOnMobile = () => {
    if (!window.matchMedia?.('(min-width: 768px)')?.matches) setSidebarOpen(false);
  };

  const newChat = () => {
    chat.clearChat();
    closeOnMobile();
  };

  return (
    <div className="flex h-[100dvh] overflow-hidden bg-white dark:bg-zinc-950">
      <Sidebar
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        navigate={navigate}
        onNewChat={newChat}
        backendStatus={backendStatus}
      />

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-zinc-200/70 px-3 dark:border-zinc-800/60 sm:px-4">
          <div className="flex items-center gap-1">
            {!sidebarOpen && (
              <button type="button" className="icon-btn" onClick={() => setSidebarOpen(true)} aria-label="Open sidebar">
                <MenuIcon className="h-[18px] w-[18px] md:hidden" />
                <PanelLeftIcon className="hidden h-[18px] w-[18px] md:block" />
              </button>
            )}
            <span className="px-2 text-sm font-medium text-zinc-700 dark:text-zinc-300">
              {sidebarOpen ? 'Legal research' : APP_NAME}
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            {/* The open sidebar already shows the status. */}
            {!sidebarOpen && (
              <span className="hidden sm:inline-flex">
                <StatusPill status={backendStatus} />
              </span>
            )}
            {chat.messages.length > 0 && (
              <button type="button" className="icon-btn" onClick={newChat} aria-label="New chat" title="New chat">
                <NewChatIcon className="h-[18px] w-[18px]" />
              </button>
            )}
            <ThemeToggle theme={theme} onToggle={onToggleTheme} />
          </div>
        </header>

        <ChatInterface
          messages={chat.messages}
          isLoading={chat.isLoading}
          error={chat.error}
          onSendMessage={chat.sendMessage}
          onClearChat={chat.clearChat}
          onDismissError={chat.dismissError}
        />
      </div>
    </div>
  );
}

export default ChatPage;
