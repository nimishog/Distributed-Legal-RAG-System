import { useCallback, useEffect, useRef, useState } from 'react';
import { MoreIcon, PencilIcon, PinIcon, TrashIcon } from './icons';
import { groupByDate, MAX_TITLE_LENGTH } from '../lib/chatStore';
import { useDismiss } from '../lib/useDismiss';

function RenameField({ chat, onSave, onCancel }) {
  const [value, setValue] = useState(chat.title);
  const input = useRef(null);
  useEffect(() => {
    input.current?.focus();
    input.current?.select();
  }, []);
  const save = () => (value.trim() && value.trim() !== chat.title ? onSave(value) : onCancel());
  return (
    <input
      ref={input}
      value={value}
      maxLength={MAX_TITLE_LENGTH}
      onChange={(e) => setValue(e.target.value)}
      onKeyDown={(e) => {
        if (e.key === 'Enter') save();
        if (e.key === 'Escape') onCancel();
      }}
      onBlur={save}
      aria-label="Chat name"
      className="w-full rounded-lg border border-amber-500/60 bg-white px-2.5 py-[7px] text-sm text-zinc-900 outline-none ring-2 ring-amber-500/20 dark:bg-zinc-900 dark:text-zinc-100"
    />
  );
}

function ConfirmDelete({ chat, onConfirm, onCancel }) {
  const box = useRef(null);
  useDismiss(box, true, onCancel);
  const confirm = useRef(null);
  useEffect(() => confirm.current?.focus(), []);
  return (
    <div
      ref={box}
      role="alertdialog"
      aria-label={`Delete "${chat.title}"?`}
      className="rounded-lg border border-red-500/30 bg-red-50 px-2.5 py-2 animate-pop-in dark:bg-red-500/10"
    >
      <p className="truncate text-xs text-red-700 dark:text-red-300">
        Delete <span className="font-medium">“{chat.title}”</span>?
      </p>
      <div className="mt-2 flex gap-1.5">
        <button
          ref={confirm}
          type="button"
          onClick={onConfirm}
          className="focus-ring rounded-md bg-red-600 px-2.5 py-1 text-xs font-medium text-white transition hover:bg-red-700"
        >
          Delete
        </button>
        <button
          type="button"
          onClick={onCancel}
          className="focus-ring rounded-md px-2.5 py-1 text-xs font-medium text-zinc-600 transition hover:bg-zinc-200/70 dark:text-zinc-300 dark:hover:bg-zinc-800"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

function ChatMenu({ chat, onPin, onRename, onDelete, onClose }) {
  const menu = useRef(null);
  useDismiss(menu, true, onClose);
  useEffect(() => menu.current?.querySelector('button')?.focus(), []);
  const item =
    'focus-ring flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-sm transition hover:bg-zinc-100 dark:hover:bg-zinc-800';
  return (
    <div
      ref={menu}
      role="menu"
      aria-label={`Options for ${chat.title}`}
      className="absolute right-1 top-full z-20 mt-1 w-36 origin-top-right rounded-lg border border-zinc-200 bg-white p-1 shadow-lg shadow-zinc-900/10 animate-pop-in dark:border-zinc-700 dark:bg-zinc-900 dark:shadow-black/40"
    >
      <button type="button" role="menuitem" onClick={onPin} className={`${item} text-zinc-700 dark:text-zinc-200`}>
        <PinIcon className="h-3.5 w-3.5" /> {chat.pinned ? 'Unpin' : 'Pin'}
      </button>
      <button type="button" role="menuitem" onClick={onRename} className={`${item} text-zinc-700 dark:text-zinc-200`}>
        <PencilIcon className="h-3.5 w-3.5" /> Rename
      </button>
      <button type="button" role="menuitem" onClick={onDelete} className={`${item} text-red-600 dark:text-red-400`}>
        <TrashIcon className="h-3.5 w-3.5" /> Delete
      </button>
    </div>
  );
}

function ConversationItem({ chat, active, busy, onSelect, onPin, onRename, onDelete }) {
  // idle | menu | rename | confirm
  const [mode, setMode] = useState('idle');
  const close = useCallback(() => setMode('idle'), []);

  if (mode === 'rename') {
    return (
      <li className="px-1 py-0.5">
        <RenameField
          chat={chat}
          onSave={(title) => {
            onRename(chat.id, title);
            close();
          }}
          onCancel={close}
        />
      </li>
    );
  }
  if (mode === 'confirm') {
    return (
      <li className="px-1 py-0.5">
        <ConfirmDelete chat={chat} onConfirm={() => onDelete(chat.id)} onCancel={close} />
      </li>
    );
  }

  return (
    <li className="group relative" data-testid="conversation">
      <button
        type="button"
        onClick={() => onSelect(chat.id)}
        aria-current={active ? 'page' : undefined}
        title={chat.title}
        className={`focus-ring flex w-full items-center gap-2 rounded-lg py-2 pl-3 pr-9 text-left text-sm transition ${
          active
            ? 'bg-zinc-200/80 font-medium text-zinc-900 dark:bg-zinc-800 dark:text-white'
            : 'text-zinc-600 hover:bg-zinc-200/50 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800/60 dark:hover:text-zinc-100'
        }`}
      >
        <span className="min-w-0 flex-1 truncate">{chat.title}</span>
        {chat.pinned && !busy && (
          <PinIcon className="h-3 w-3 shrink-0 text-zinc-400 transition-opacity group-hover:opacity-0 dark:text-zinc-500" aria-label="Pinned" role="img" />
        )}
        {busy && (
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500 animate-pulse" aria-label="Answering" role="img" />
        )}
      </button>
      <button
        type="button"
        onClick={() => setMode(mode === 'menu' ? 'idle' : 'menu')}
        aria-label={`Options for ${chat.title}`}
        aria-haspopup="menu"
        aria-expanded={mode === 'menu'}
        className={`focus-ring absolute right-1 top-1/2 inline-flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-md text-zinc-500 transition hover:bg-zinc-300/60 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-700 dark:hover:text-white ${
          // Shown on hover or focus; always shown on touch screens, which have no hover.
          mode === 'menu' || active
            ? 'opacity-100'
            : 'opacity-0 focus:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100'
        }`}
      >
        <MoreIcon className="h-4 w-4" />
      </button>
      {mode === 'menu' && (
        <ChatMenu
          chat={chat}
          onPin={() => {
            onPin(chat.id);
            close();
          }}
          onRename={() => setMode('rename')}
          onDelete={() => setMode('confirm')}
          onClose={close}
        />
      )}
    </li>
  );
}

/** Saved conversations: pinned ones first, the rest grouped by when they were last used. */
function ConversationList({ chats, activeId, busyId, onSelect, onPin, onRename, onDelete }) {
  if (!chats.length) {
    return (
      <p className="px-3 py-6 text-center text-xs leading-relaxed text-zinc-400 dark:text-zinc-500">
        Your conversations will appear here. They are saved in this browser only.
      </p>
    );
  }
  const pinned = chats.filter((c) => c.pinned);
  const groups = [
    ...(pinned.length ? [{ label: 'Pinned', chats: pinned }] : []),
    ...groupByDate(chats.filter((c) => !c.pinned)),
  ];
  return groups.map((group) => (
    <section key={group.label} className="mb-4" aria-label={group.label}>
      <h2 className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-500">
        {group.label}
      </h2>
      <ul className="space-y-0.5">
        {group.chats.map((chat) => (
          <ConversationItem
            key={chat.id}
            chat={chat}
            active={chat.id === activeId}
            busy={chat.id === busyId}
            onSelect={onSelect}
            onPin={onPin}
            onRename={onRename}
            onDelete={onDelete}
          />
        ))}
      </ul>
    </section>
  ));
}

export default ConversationList;
