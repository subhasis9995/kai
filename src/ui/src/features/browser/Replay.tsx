import { useState } from 'react';
import { ApiError, errorMessage } from '@/api/client';
import { replayFrameUrl, useDeleteReplay, useReplay } from '@/api/browserHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ErrorState, Spinner } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

/** Replay of one browser run (X-B6): frame viewer, scrubber, and the step timeline with jump-to-step. The frame shown
 * for a step is the newest one recorded when that step finished (`step.frame`, a 1-based frame index). */
export function Replay({ runId, onDeleted }: { runId: string; onDeleted?: () => void }) {
  const q = useReplay(runId);
  const del = useDeleteReplay();
  const toast = useUi((s) => s.toast);
  const [pos, setPos] = useState(0);
  const [confirm, setConfirm] = useState(false);

  if (q.isLoading) return <Spinner />;
  if (q.error instanceof ApiError && q.error.status === 404) return <p className="text-sm text-muted">No replay recorded for this run.</p>;
  if (q.error || !q.data) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const { frames, timeline, recording } = q.data;
  const at = Math.min(pos, Math.max(0, frames.length - 1));
  const frame = frames[at];
  const jump = (stepFrame: number) => {
    const idx = frames.findIndex((f) => f.i >= stepFrame);
    setPos(idx === -1 ? frames.length - 1 : Math.max(0, idx));
  };
  const activeStep = frame ? [...timeline].reverse().find((s) => s.frame <= frame.i)?.step ?? null : null;

  return (
    <div className="space-y-3">
      {recording && <Badge tone="accent">recording…</Badge>}
      {frame ? (
        <div className="space-y-2">
          <img alt={`Replay frame ${at + 1} of ${frames.length}`} src={replayFrameUrl(runId, frame.file)} className="w-full rounded-lg border border-line bg-bg" />
          <div className="truncate text-xs text-muted" title={frame.url}>{frame.url}</div>
          <input
            type="range"
            aria-label="Scrub through the replay"
            className="w-full"
            min={0}
            max={Math.max(0, frames.length - 1)}
            value={at}
            onChange={(e) => setPos(Number(e.target.value))}
          />
        </div>
      ) : (
        <p role="status" className="rounded-lg border border-warn/40 p-2 text-sm text-warn">No frames were recorded for this run (the steps below are still listed).</p>
      )}
      <ol className="max-h-56 space-y-1 overflow-y-auto text-sm">
        {timeline.map((s, n) => (
          <li key={n}>
            <button
              type="button"
              aria-label={`Step ${s.step ?? n + 1}`}
              aria-current={activeStep === s.step ? 'step' : undefined}
              onClick={() => jump(s.frame)}
              className={cn('flex w-full cursor-pointer items-center gap-2 rounded-lg border px-2 py-1 text-left hover:border-accent', activeStep === s.step ? 'border-accent' : 'border-line')}
            >
              <span className="w-5 shrink-0 text-xs text-muted">{s.step ?? n + 1}</span>
              <span className="min-w-0 flex-1 truncate">
                {s.tool.replace(/^browser_/, '')}
                {s.target ? ` ${s.target.role} "${s.target.name}"` : ''}
              </span>
              <Badge tone={s.status === 'ok' ? 'ok' : 'bad'}>{s.code ?? s.status}</Badge>
            </button>
          </li>
        ))}
      </ol>
      <div className="flex justify-end gap-2">
        {confirm ? (
          <>
            <Button size="sm" variant="outline" onClick={() => setConfirm(false)}>
              Keep
            </Button>
            <Button
              size="sm"
              variant="danger"
              disabled={del.isPending}
              onClick={() => del.mutate(runId, { onSuccess: () => onDeleted?.(), onError: (e) => toast({ title: 'Could not delete', body: errorMessage(e), kind: 'error' }) })}
            >
              Confirm delete
            </Button>
          </>
        ) : (
          <Button size="sm" variant="outline" disabled={recording} onClick={() => setConfirm(true)}>
            Delete replay
          </Button>
        )}
      </div>
    </div>
  );
}
