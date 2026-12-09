import { useCallback, useEffect, useState } from 'react';

// Two routes do not justify a router dependency. Both hosts already serve
// index.html for every path (vercel.json rewrites, nginx try_files), so deep
// links such as /chat work on reload.

export function usePath() {
  const [path, setPath] = useState(() => window.location.pathname);

  useEffect(() => {
    const onPopState = () => setPath(window.location.pathname);
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, []);

  const navigate = useCallback((to) => {
    if (to !== window.location.pathname) {
      window.history.pushState({}, '', to);
    }
    setPath(to);
    window.scrollTo?.(0, 0);
  }, []);

  return [path, navigate];
}

// An <a> with a real href (open in new tab, copy link work) that navigates
// in-app on a plain left click.
export function Link({ to, navigate, onClick, children, ...rest }) {
  const handleClick = (e) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    navigate(to);
  };
  return (
    <a href={to} onClick={handleClick} {...rest}>
      {children}
    </a>
  );
}
