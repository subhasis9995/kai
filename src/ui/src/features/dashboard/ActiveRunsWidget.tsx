import { useNavigate } from '@tanstack/react-router';
import { Activity, X } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { isActiveWork, useCancelWork, useWork } from '@/api/workHooks';
import { formatElapsed } from '@/features/companion/RunTheatre';
import { useUi } from '@/store/ui';

/** Thin "what's running right now" strip for Today (C-U7, PC-42): one chip per active job (kind, title, step,
 * elapsed). Clicking a chip opens the Run Theatre (agent runs) or the job's own page; the X cancels it through the
 * work board. Renders nothing when idle, so it never takes space on a quiet day. */
export function ActiveRunsWidget() {
  const work = useWork();
  const cancel = useCancelWork();
  const navigate = useNavigate();
  const openCompanion = useUi((s) => s.openCompanion);
  const toast = useUi((s) => s.toast);
  const active = (work.data?.work ?? []).filter((w) => isActiveWork(w.status));   // every job source, not only agent runs

  if (work.isLoading || active.length === 0) return null;

  return (
    <section aria-label="Active runs" className="mb-3 flex items-center gap-2 overflow-x-auto rounded-lg border border-accent/40 bg-panel px-3 py-2 shadow-[3px_3px_0_0_var(--color-edge)] [scrollbar-width:thin]">
      <span className="flex shrink-0 items-center gap-1.5 text-xs font-semibold text-accent">
        <Activity size={13} className="animate-pulse" /> {active.length} {active.length === 1 ? 'run' : 'runs'}
      </span>
      <ul className="flex min-w-0 gap-1.5">
        {active.map((r) => (
          <li key={r.key} className="flex max-w-[22rem] shrink-0 items-center rounded-lg border border-line text-xs hover:border-accent">
            <button
              type="button"
              title={[r.title, r.step].filter(Boolean).join(' - ')}
              onClick={() => (r.source === 'runs' ? openCompanion({ kind: 'run', id: String(r.id), title: r.title }) : void navigate({ to: r.link ?? '/activity' }))}
              className="flex min-w-0 cursor-pointer items-center gap-1.5 py-1 pl-2 pr-1 text-left"
            >
              <span className={r.status === 'waiting' ? 'h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500' : 'h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-accent'} aria-hidden />
              <span className="shrink-0 text-muted">{r.status === 'waiting' ? 'needs you' : r.kind}</span>
              <span className="min-w-0 truncate font-medium text-fg">{r.title}</span>
              <span className="shrink-0 font-mono text-xs tabular-nums text-muted">{formatElapsed(r.started ?? new Date().toISOString(), new Date().toISOString())}</span>
            </button>
            {r.cancel && (
              <button
                type="button"
                aria-label={`Cancel ${r.title}`}
                title="Cancel"
                disabled={cancel.isPending}
                onClick={() => cancel.mutate({ source: r.source, id: r.id }, { onError: (e) => toast({ title: 'Could not cancel', body: errorMessage(e), kind: 'error' }) })}
                className="grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded-md text-muted hover:bg-bad/10 hover:text-bad"
              >
                <X size={12} />
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
