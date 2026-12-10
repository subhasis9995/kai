import { Square } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { isActive, useCancelDelegate, useDelegateJob } from '@/api/delegateHooks';
import { formatElapsed } from '@/features/companion/RunTheatre';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';

const TONE: Record<string, Tone> = { done: 'ok', failed: 'bad', budget_exceeded: 'bad', cancelled: 'neutral', interrupted: 'warn' };

/** Claude Code delegate job in chat (X-D5): status, elapsed, cost so far, live output, Cancel. */
export function DelegateJobCard({ jobId }: { jobId: string }) {
  const q = useDelegateJob(jobId);
  const cancel = useCancelDelegate(jobId);
  const j = q.data;
  if (!j) return <div className="mt-1 text-xs text-muted">{q.isError ? errorMessage(q.error) : 'Loading delegate job…'}</div>;
  const active = isActive(j.status);
  const elapsed = j.started_at ? formatElapsed(j.started_at, j.finished_at ?? new Date().toISOString()) : '';
  const body = j.result ?? j.error ?? j.transcript ?? '';
  return (
    <div className="mt-1 min-w-[260px] rounded-xl border border-line bg-panel p-3" data-testid={`delegate-card-${j.id}`}>
      <div className="flex items-center gap-2">
        <span className="font-semibold">Claude Code</span>
        <Badge tone={TONE[j.status] ?? 'accent'}>{j.status}</Badge>
        <Badge>{j.mode}</Badge>
        <span className="ml-auto text-xs text-muted">
          {elapsed && `${elapsed} · `}${j.cost_usd.toFixed(4)}
        </span>
      </div>
      <div className="mt-1 truncate text-xs text-muted" title={j.cwd}>{j.cwd}</div>
      {body && <pre className="mt-2 max-h-44 overflow-auto whitespace-pre-wrap rounded-lg bg-fg/5 p-2 text-xs">{body}</pre>}
      {active && (
        <Button size="sm" variant="danger" className="mt-2" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
          <Square size={14} /> Cancel
        </Button>
      )}
    </div>
  );
}
