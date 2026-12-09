import { AlertIcon, XIcon } from './icons';

function ErrorMessage({ message, onDismiss }) {
  if (!message) return null;

  return (
    <div
      role="alert"
      className="mb-3 flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-50 px-4 py-3 text-red-700 animate-fade-in-up dark:bg-red-500/10 dark:text-red-300"
    >
      <AlertIcon className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="min-w-0 flex-1">
        <div className="text-sm font-semibold">Request failed</div>
        <div className="mt-0.5 break-words text-[13px] leading-relaxed opacity-90">{message}</div>
      </div>
      <button
        type="button"
        onClick={onDismiss}
        aria-label="Dismiss error"
        className="focus-ring shrink-0 rounded p-0.5 opacity-70 transition hover:opacity-100"
      >
        <XIcon className="h-4 w-4" />
      </button>
    </div>
  );
}

export default ErrorMessage;
