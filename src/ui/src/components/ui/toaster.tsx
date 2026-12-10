import { X } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

export function Toaster() {
  const toasts = useUi((s) => s.toasts);
  const dismiss = useUi((s) => s.dismissToast);
  return (
    <div aria-live="polite" className="pointer-events-none fixed bottom-4 right-4 z-[200] flex w-[min(360px,92vw)] flex-col gap-2">
      {toasts.map((t) => (
        <div key={t.id} role={t.kind === 'error' ? 'alert' : 'status'} className={cn('pointer-events-auto flex items-start gap-2 rounded-xl border bg-surface-2 p-3 shadow-lg', t.kind === 'error' ? 'border-bad/50' : 'border-line')}>
          <div className="min-w-0 flex-1">
            <div className={cn('text-sm font-medium', t.kind === 'error' && 'text-bad-fg')}>{t.title}</div>
            {t.body && <div className="mt-0.5 line-clamp-3 text-xs text-muted">{t.body}</div>}
          </div>
          <button aria-label="Dismiss" className="grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded-md text-muted hover:bg-fg/[0.06] hover:text-fg" onClick={() => dismiss(t.id)}>
            <X size={14} />
          </button>
        </div>
      ))}
    </div>
  );
}
