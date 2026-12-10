import { CheckCircle2, Circle, Loader2, MinusCircle, Pause, Play, Square, XCircle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { elapsedSeconds, formatSeconds, isActiveWork, useCancelWork, usePauseWork, useResumeWork, useWorkItem } from '@/api/workHooks';
import type { WorkItem, WorkStep } from '@/api/schema';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { TokenBadge, type JobTokens } from '@/components/TokenBadge';
import { cn } from '@/lib/cn';

const TONE: Record<WorkItem['status'], Tone> = { queued: 'neutral', running: 'accent', waiting: 'warn', done: 'ok', failed: 'bad', cancelled: 'neutral' };
const LABEL: Record<WorkItem['status'], string> = { queued: 'Queued', running: 'Running', waiting: 'Needs you', done: 'Done', failed: 'Failed', cancelled: 'Cancelled' };

/** Re-render once a second while `live`, so "1m 12s" keeps counting without a server call. */
export function useTick(live: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [live]);
  return now;
}

export interface ProgressViewProps {
  title: string;
  status: WorkItem['status'];
  step?: string;
  progress?: number | null;
  started?: string | null;
  finished?: string | null;
  steps?: WorkStep[];
  /** Ordered stage names when the job has known stages (stock review): shown as a checklist. */
  plan?: string[];
  /** Per-stage state when stages can finish out of order or run in parallel (chat sub-questions): label -> todo | running | expanding | done | empty | failed | skipped. */
  planStatus?: Record<string, string>;
  hint?: string;
  /** Local vs Claude tokens this job used so far. */
  tokens?: JobTokens | null;
  error?: string | null;
  onCancel?: () => void;
  cancelling?: boolean;
  /** Jobs that can stop after the current step and continue later (deep research). */
  onPause?: () => void;
  onResume?: () => void;
  resumeLabel?: string;
  busy?: boolean;
  testId?: string;
}

/** What a user needs from any long job: that it is alive, which step it is on, how long it has run, and a way to stop it. */
export function ProgressView({ title, status, step, progress, started, finished, steps = [], plan, planStatus, hint, tokens, error, onCancel, cancelling, onPause, onResume, resumeLabel, busy, testId }: ProgressViewProps) {
  const active = isActiveWork(status);
  const now = useTick(active);
  const secs = elapsedSeconds(started, finished, now);
  const at = (name: string) => steps.find((s) => s.step === name)?.at;
  // the stage it is on, or the last stage it reached when it ended (the final step text is then "Cancelled", "Done"...)
  const reached = plan ? (step && plan.includes(step) ? step : [...steps].reverse().find((x) => plan.includes(x.step))?.step) : undefined;
  const currentIdx = plan && reached ? plan.indexOf(reached) : -1;
  const pct = status === 'done' ? 100 : Math.round((progress ?? 0) * 100);
  return (
    <div className="mt-1 w-full min-w-[260px] max-w-xl rounded-xl border border-line bg-panel p-3 shadow-xs" data-testid={testId}>
      <div className="flex items-center gap-2">
        <span className={cn('h-2.5 w-2.5 shrink-0 rounded-full', status === 'running' ? 'animate-pulse bg-accent' : status === 'done' ? 'bg-ok' : status === 'failed' ? 'bg-bad' : status === 'waiting' ? 'bg-warn' : 'bg-muted')} aria-hidden />
        <span className="min-w-0 flex-1 truncate font-semibold">{title}</span>
        <Badge tone={TONE[status]}>{LABEL[status]}</Badge>
        {secs !== null && <span className="font-mono text-xs tabular-nums text-muted" aria-label="elapsed time">{formatSeconds(secs)}</span>}
      </div>
      {(active || status === 'done') && (
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-fg/10" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={pct}>
          <div className={cn('h-full rounded-full transition-[width] duration-700', status === 'done' ? 'bg-ok' : 'bg-accent', status === 'running' && pct < 100 && 'animate-pulse')} style={{ width: `${Math.max(pct, active ? 4 : 0)}%` }} />
        </div>
      )}
      {plan ? (
        <ol className="mt-2 space-y-1 text-sm">
          {plan.map((name, i) => {
            const st = planStatus?.[name];
            const byState = st !== undefined;
            const isDone = byState ? st === 'done' : status === 'done' || currentIdx > i;
            const isNow = byState ? st === 'running' || st === 'expanding' : active && i === currentIdx;   // expanding: still adding its sub-steps
            const isNone = byState && (st === 'empty' || st === 'skipped');
            const isBad = byState ? st === 'failed' : !active && i === currentIdx;
            return (
              <li key={name} className={cn('flex items-center gap-2', isNow ? 'font-medium text-fg' : isDone ? 'text-muted' : 'text-muted/60')} data-state={st}>
                {isDone ? <CheckCircle2 size={14} className="shrink-0 text-ok" /> : isNow ? <Loader2 size={14} className="shrink-0 animate-spin text-accent" /> : isBad ? <XCircle size={14} className="shrink-0 text-bad" /> : isNone ? <MinusCircle size={14} className="shrink-0 text-muted" /> : <Circle size={14} className="shrink-0" />}
                <span className="min-w-0">{name}</span>
                {isNone && <span className="shrink-0 text-xs text-muted">{st === 'skipped' ? 'not run' : 'nothing found'}</span>}
                {st === 'expanding' && <span className="shrink-0 text-xs text-muted">adding sub-steps</span>}
                {at(name) && <span className="ml-auto font-mono text-xs tabular-nums text-muted">{formatSeconds(elapsedSeconds(started, at(name)))}</span>}
              </li>
            );
          })}
        </ol>
      ) : (
        step && <div className="mt-1 text-xs text-muted">{step}</div>
      )}
      {active && hint && <div className="mt-2 text-xs text-muted">{hint}</div>}
      {tokens && <div className="mt-2"><TokenBadge tokens={tokens} /></div>}
      {error && <div className="mt-2 rounded-lg bg-bad/10 p-2 text-xs text-bad">{error}</div>}
      {(onPause || onResume || (active && onCancel)) && (
        <div className="mt-2 flex flex-wrap gap-2">
          {onPause && status === 'running' && (
            <Button size="sm" disabled={busy} onClick={onPause}>
              <Pause size={14} /> Pause
            </Button>
          )}
          {onResume && (status === 'waiting' || status === 'failed') && (
            <Button size="sm" variant="primary" disabled={busy} onClick={onResume}>
              <Play size={14} /> {resumeLabel || 'Resume'}
            </Button>
          )}
          {active && onCancel && (
            <Button size="sm" variant="danger" disabled={cancelling} onClick={onCancel}>
              <Square size={14} /> Cancel
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

/** Generic chat card for any job on the work board (message meta `work: {source, id}`). */
export function WorkCard({ source, id }: { source: string; id: string }) {
  const q = useWorkItem(source, id);
  const cancel = useCancelWork();
  const pause = usePauseWork();
  const resume = useResumeWork();
  const w = q.data;
  if (!w) return <div className="mt-1 text-xs text-muted">{q.isError ? 'This job finished a while ago. See the Activity page for the result.' : 'Loading…'}</div>;
  return (
    <ProgressView
      testId={`work-card-${source}-${id}`}
      title={w.title}
      status={w.status}
      step={w.step}
      progress={w.progress}
      started={w.started}
      finished={w.finished}
      steps={w.steps}
      tokens={w.tokens as JobTokens | undefined}
      {...(w.plan?.length ? { plan: w.plan, planStatus: w.plan_status ?? {} } : {})}
      error={cancel.isError ? errorMessage(cancel.error) : pause.isError ? errorMessage(pause.error) : resume.isError ? errorMessage(resume.error) : typeof w.error === 'string' ? w.error : null}
      onCancel={w.cancel ? () => cancel.mutate({ source, id }) : undefined}
      cancelling={cancel.isPending}
      onPause={w.pause ? () => pause.mutate({ source, id }) : undefined}
      onResume={w.resume ? () => resume.mutate({ source, id }) : undefined}
      resumeLabel={typeof w.resume_label === 'string' ? w.resume_label : undefined}
      busy={pause.isPending || resume.isPending}
    />
  );
}
