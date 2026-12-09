import { LogoMark } from './Brand';

// The gateway does not stream progress, so this shows that the request is in
// flight without pretending to know which stage it has reached.
function LoadingIndicator({ message = 'Searching the charge book and drafting an answer…' }) {
  return (
    <div className="flex gap-3 animate-fade-in" role="status" aria-live="polite" aria-label="Loading">
      <LogoMark className="mt-0.5 h-7 w-7 rounded-lg" />
      <div className="flex items-center gap-3 pt-1.5">
        <span className="flex gap-1" aria-hidden="true">
          {[0, 1, 2].map((i) => (
            <span
              key={i}
              className="h-1.5 w-1.5 rounded-full bg-amber-500 animate-bounce-dot"
              style={{ animationDelay: `${i * 0.15}s` }}
            />
          ))}
        </span>
        <span className="text-sm text-zinc-500 dark:text-zinc-400">{message}</span>
      </div>
    </div>
  );
}

export default LoadingIndicator;
