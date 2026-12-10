import { ExternalLink, Pause, RotateCcw, Square, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Link } from '@tanstack/react-router';
import { errorMessage } from '@/api/client';
import { elapsedSeconds, formatSeconds, isActiveWork, useCancelWork, useClearWork, usePauseWork, useRemoveWork, useResumeWork, useWorkHistory } from '@/api/workHooks';
import type { WorkItem } from '@/api/schema';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { TokenBadge, type JobTokens } from '@/components/TokenBadge';
import { Dialog } from '@/components/ui/dialog';
import { Empty, ErrorState, Spinner } from '@/components/ui/states';
import { useUi } from '@/store/ui';
import { useTick } from './WorkCard';

const TONE: Record<WorkItem['status'], Tone> = { queued: 'neutral', running: 'accent', waiting: 'warn', done: 'ok', failed: 'bad', cancelled: 'neutral' };
const LABEL: Record<WorkItem['status'], string> = { queued: 'Queued', running: 'Running', waiting: 'Needs you', done: 'Done', failed: 'Failed', cancelled: 'Cancelled' };
type Filter = 'all' | 'active' | 'done' | 'failed';
const FILTERS: { id: Filter; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'active', label: 'Running' },
  { id: 'done', label: 'Finished' },
  { id: 'failed', label: 'Failed' },
];

function TaskRow({ w, now }: { w: WorkItem; now: number }) {
  const cancel = useCancelWork();
  const resume = useResumeWork();
  const pause = usePauseWork();
  const remove = useRemoveWork();
  const toast = useUi((s) => s.toast);
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  const active = isActiveWork(w.status);
  const secs = elapsedSeconds(w.started, w.finished, now);
  const cost = typeof w.cost === 'number' && w.cost > 0 ? `$${w.cost.toFixed(2)}` : '';
  const err = typeof w.error === 'string' ? w.error : '';
  const pct = Math.round((w.progress ?? 0) * 100);
  return (
    <Card className="space-y-1.5" aria-label={`Task ${w.title}`} data-testid={`task-${w.key}`}>
      <div className="flex items-center gap-2">
        <Badge tone={TONE[w.status]}>{LABEL[w.status]}</Badge>
        <span className="min-w-0 flex-1 truncate text-sm font-semibold">{w.title}</span>
        <span className="shrink-0 text-xs text-muted">{w.source}</span>
        {secs !== null && <span className="shrink-0 font-mono text-xs tabular-nums text-muted">{formatSeconds(secs)}</span>}
        {cost && <span className="shrink-0 text-xs text-muted">{cost}</span>}
        <TokenBadge tokens={w.tokens as JobTokens | undefined} className="shrink-0" />
      </div>
      {active && (
        <div className="h-1.5 overflow-hidden rounded-full bg-fg/10" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <div className="h-full rounded-full bg-accent transition-[width] duration-700" style={{ width: `${pct}%` }} />
        </div>
      )}
      {w.step ? <div className="text-xs text-muted">{w.step}</div> : null}
      {err ? <div className="rounded-lg bg-bad/10 p-2 text-xs text-bad">{err}</div> : null}
      <div className="flex flex-wrap items-center gap-2 pt-0.5">
        {w.link ? (
          <Link to={w.link} className="inline-flex items-center gap-1 text-xs text-accent no-underline hover:underline">
            <ExternalLink size={12} /> Open
          </Link>
        ) : null}
        <span className="ml-auto" />
        {w.pause ? (
          <Button size="sm" disabled={pause.isPending} onClick={() => pause.mutate({ source: w.source, id: w.id }, { onError: fail('Could not pause') })}>
            <Pause size={14} /> Pause
          </Button>
        ) : null}
        {w.resume ? (
          <Button size="sm" disabled={resume.isPending} onClick={() => resume.mutate({ source: w.source, id: w.id }, { onError: fail('Could not resume') })}>
            <RotateCcw size={14} /> {typeof w.resume_label === 'string' ? w.resume_label : 'Resume'}
          </Button>
        ) : null}
        {w.cancel ? (
          <Button size="sm" variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate({ source: w.source, id: w.id }, { onError: fail('Could not cancel') })}>
            <Square size={14} /> Cancel
          </Button>
        ) : null}
        {!active ? (
          <Button size="sm" variant="ghost" aria-label={`Remove ${w.title}`} disabled={remove.isPending} onClick={() => remove.mutate({ source: w.source, id: w.id }, { onError: fail('Could not remove') })}>
            <Trash2 size={14} /> Remove
          </Button>
        ) : null}
      </div>
    </Card>
  );
}

/** Activity > Tasks: every job from every source, at any time (not only the last minutes), with cancel, resume, remove and clear. */
export function TasksTab() {
  const [filter, setFilter] = useState<Filter>('all');
  const [confirm, setConfirm] = useState(false);
  const q = useWorkHistory();
  const clear = useClearWork();
  const toast = useUi((s) => s.toast);
  const rows = q.data?.work ?? [];
  const now = useTick(rows.some((w) => isActiveWork(w.status)));
  const shown = rows.filter((w) => (filter === 'all' ? true : filter === 'active' ? isActiveWork(w.status) : filter === 'done' ? w.status === 'done' : w.status === 'failed' || w.status === 'cancelled'));
  const finished = rows.filter((w) => !isActiveWork(w.status)).length;
  if (q.isLoading) return <Spinner />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  return (
    <section aria-label="Tasks" className="space-y-3">
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Task filter">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            type="button"
            aria-pressed={filter === f.id}
            onClick={() => setFilter(f.id)}
            className={`rounded-full border px-3 py-1 text-sm ${filter === f.id ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:text-fg'}`}
          >
            {f.label}
          </button>
        ))}
        <Button className="ml-auto" size="sm" variant="ghost" disabled={finished === 0 || clear.isPending} onClick={() => setConfirm(true)}>
          <Trash2 size={14} /> Clear finished ({finished})
        </Button>
      </div>
      {shown.length === 0 ? (
        <Empty title="No tasks here." hint="Long jobs (research, blogs, courses, browser runs) show up here while they run and stay until you remove them." />
      ) : (
        shown.map((w) => <TaskRow key={w.key} w={w} now={now} />)
      )}
      <Dialog open={confirm} onOpenChange={setConfirm} title="Clear finished tasks?" description="This removes finished jobs from this list only. Posts, courses and reports they made are kept.">
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setConfirm(false)}>
            Keep
          </Button>
          <Button
            variant="danger"
            onClick={() =>
              clear.mutate('', {
                onSuccess: (r) => {
                  setConfirm(false);
                  toast({ title: `Cleared ${(r as { cleared: number }).cleared} task(s)`, kind: 'success' });
                },
                onError: (e) => toast({ title: 'Could not clear', body: errorMessage(e), kind: 'error' }),
              })
            }
          >
            Clear
          </Button>
        </div>
      </Dialog>
    </section>
  );
}
