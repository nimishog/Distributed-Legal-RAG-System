import { useCallback, useRef, useState } from 'react';
import { BookIcon, ExternalLinkIcon, ICONS_BY_NAME } from './icons';
import { DOC_SECTIONS } from '../config/links';
import { useDismiss } from '../lib/useDismiss';

/**
 * A book icon that opens the documentation, engineering and resource links
 * in a small menu above it (they used to fill the sidebar).
 */
function DocsMenu() {
  const [open, setOpen] = useState(false);
  const root = useRef(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(root, open, close);

  return (
    <div ref={root} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-label="Documentation and resources"
        aria-haspopup="menu"
        aria-expanded={open}
        title="Documentation and resources"
        className={`icon-btn ${open ? 'bg-zinc-200/80 text-zinc-900 dark:bg-zinc-800 dark:text-white' : ''}`}
      >
        <BookIcon className="h-[18px] w-[18px]" />
      </button>

      {open && (
        <div
          role="menu"
          aria-label="Documentation and resources"
          className="absolute bottom-full right-0 z-30 mb-2 w-64 origin-bottom-right rounded-xl border border-zinc-200 bg-white p-1.5 shadow-xl shadow-zinc-900/10 animate-pop-in dark:border-zinc-700 dark:bg-zinc-900 dark:shadow-black/50"
        >
          {DOC_SECTIONS.map((section) => (
            <div key={section.title} className="py-1">
              <p className="px-2.5 pb-1 pt-1 text-[10.5px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-500">
                {section.title}
              </p>
              {section.items.map((item) => {
                const Icon = ICONS_BY_NAME[item.icon];
                return (
                  <a
                    key={item.label}
                    role="menuitem"
                    href={item.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    onClick={close}
                    className="focus-ring group flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm text-zinc-600 transition hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800 dark:hover:text-white"
                  >
                    {Icon && <Icon className="h-4 w-4 shrink-0" />}
                    <span className="flex-1 truncate">{item.label}</span>
                    <ExternalLinkIcon className="h-3 w-3 opacity-0 transition group-hover:opacity-60" />
                  </a>
                );
              })}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default DocsMenu;
