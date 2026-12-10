import { FeedbackButtons } from '@/features/feedback/FeedbackButtons';
import { CheckCircle2, Clock, HelpCircle, ShieldAlert, Sparkles, Wrench, XCircle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { isTerminal, usePlanDecision, useRun, type RunPlan, type RunTraceEntry } from '@/api/runsHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Empty, ErrorState, Spinner } from '@/components/ui/states';
import { cn } from '@/lib/cn';

function runStatusTone(status: string): Tone {
  if (status === 'done') return 'ok';
  if (status === 'error' || status === 'cancelled') return 'bad';
  if (['awaiting_review', 'needs_user', 'paused', 'stalled', 'max_steps'].includes(status)) return 'warn';
  return 'accent'; // running
}

/** Human duration between two ISO timestamps, e.g. "8s" / "2m 13s" / "1h 4m". Exported for tests. */
export function formatElapsed(startIso: string, endIso: string): string {
  const start = Date.parse(startIso);
  const end = Date.parse(endIso);
  if (Number.isNaN(start) || Number.isNaN(end)) return '';
  const totalSec = Math.max(0, Math.floor((end - start) / 1000));
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s}s`;
  return `${s}s`;
}

function stringify(v: unknown): string {
  if (v === undefined || v === null) return '';
  if (typeof v === 'string') return v;
  try {
    return JSON.stringify(v);
  } catch {
    return String(v);
  }
}

function hasArgs(args?: Record<string, unknown>): boolean {
  return !!args && Object.keys(args).length > 0;
}

/** One step of the trace. See RunTraceEntry (api/runsHooks.ts) for why the shape varies by adapter:
 * a `type`-tagged entry (desktop: tool_call/tool_result/review/needs_user/error/escalated) is
 * rendered by `type`; a flat `{tool,status,args,target}` row with no `type` (browser) is rendered as
 * one combined call+result step; anything else falls back to raw JSON so it still shows something
 * rather than silently vanishing. */
function TraceStep({ entry }: { entry: RunTraceEntry }) {
  const base = 'flex items-start gap-2 rounded-lg border p-2 text-xs';

  if (entry.type === 'tool_call') {
    return (
      <div className={cn(base, 'border-line')}>
        <Wrench size={14} className="mt-0.5 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <div className="font-medium">Called {entry.tool}</div>
          {hasArgs(entry.args) && <div className="mt-0.5 break-all text-muted">{stringify(entry.args)}</div>}
        </div>
      </div>
    );
  }
  if (entry.type === 'tool_result') {
    return (
      <div className={cn(base, 'border-line')}>
        <CheckCircle2 size={14} className="mt-0.5 shrink-0 text-ok" />
        <div className="min-w-0 flex-1">
          <div className="font-medium">Result from {entry.tool}</div>
          <div className="mt-0.5 break-all text-muted">{stringify(entry.response)}</div>
        </div>
      </div>
    );
  }
  if (entry.type === 'review') {
    return (
      <div role="status" className={cn(base, 'border-warn/40 bg-warn/5')}>
        <ShieldAlert size={14} className="mt-0.5 shrink-0 text-warn" />
        <div className="min-w-0 flex-1">
          <div className="font-medium">Waiting for your approval</div>
          {entry.reason && <div className="mt-0.5 text-muted">{entry.reason}</div>}
        </div>
      </div>
    );
  }
  if (entry.type === 'needs_user') {
    return (
      <div role="status" className={cn(base, 'border-warn/40 bg-warn/5')}>
        <HelpCircle size={14} className="mt-0.5 shrink-0 text-warn" />
        <div className="min-w-0 flex-1">
          <div className="font-medium">Needs you</div>
          {entry.reason && <div className="mt-0.5 text-muted">{entry.reason}</div>}
        </div>
      </div>
    );
  }
  if (entry.type === 'error') {
    return (
      <div className={cn(base, 'border-bad/40')}>
        <XCircle size={14} className="mt-0.5 shrink-0 text-bad" />
        <div className="min-w-0 flex-1">
          <div className="font-medium">Error</div>
          {entry.error && <div className="mt-0.5 text-muted">{entry.error}</div>}
        </div>
      </div>
    );
  }
  if (entry.type === 'escalated') {
    return (
      <div className={cn(base, 'border-accent/40')}>
        <Sparkles size={14} className="mt-0.5 shrink-0 text-accent" />
        <Badge tone="accent">Escalated to {entry.to}</Badge>
      </div>
    );
  }
  if (!entry.type && typeof entry.tool === 'string' && typeof entry.status === 'string') {
    // browser's flat per-step row (no `type`): one entry already combines call + result.
    return (
      <div className={cn(base, 'border-line')}>
        <Wrench size={14} className="mt-0.5 shrink-0 text-accent" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 font-medium">
            {entry.tool}
            <Badge tone={entry.status === 'ok' ? 'ok' : 'bad'}>{entry.status}</Badge>
          </div>
          {hasArgs(entry.args) && <div className="mt-0.5 break-all text-muted">{stringify(entry.args)}</div>}
        </div>
      </div>
    );
  }
  // unrecognized shape: still show something instead of crashing or vanishing.
  return (
    <div className={cn(base, 'border-line text-muted')}>
      <Clock size={14} className="mt-0.5 shrink-0" />
      <pre className="min-w-0 flex-1 overflow-x-auto whitespace-pre-wrap break-all font-mono">{stringify(entry)}</pre>
    </div>
  );
}

/** Re-renders once a second while `active`, purely so the header's elapsed-time clock ticks between
 * polls (the trace list itself only changes when `useRun` refetches). */
function useTick(active: boolean) {
  const [, setN] = useState(0);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setN((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, [active]);
}

/** The plan H1 wrote for a long-horizon goal (PD-60): nothing runs until the user approves it. */
function PlanBlock({ id, plan, awaiting }: { id: string; plan: RunPlan; awaiting: boolean }) {
  const decide = usePlanDecision(id);
  return (
    <div className="rounded-lg border border-line p-2.5 text-sm">
      <div className="mb-1 flex items-center gap-2 text-xs uppercase tracking-wide text-muted">
        Plan
        {plan.revised && <Badge tone="neutral" title={plan.issues.join('; ')}>revised once after review</Badge>}
        {plan.status !== 'proposed' && <Badge tone={plan.status === 'approved' ? 'accent' : 'neutral'}>{plan.status}</Badge>}
      </div>
      <ol className="list-decimal space-y-0.5 pl-5">
        {plan.steps.map((s, i) => (
          <li key={i}>{s.title}</li>
        ))}
      </ol>
      {awaiting && (
        <div className="mt-2 flex gap-2">
          <button className="cursor-pointer rounded-md bg-accent px-2.5 py-1 text-xs text-accent-fg disabled:opacity-50" disabled={decide.isPending} onClick={() => decide.mutate('approve')}>
            Approve plan
          </button>
          <button className="cursor-pointer rounded-md border border-line px-2.5 py-1 text-xs disabled:opacity-50" disabled={decide.isPending} onClick={() => decide.mutate('reject')}>
            Reject
          </button>
        </div>
      )}
    </div>
  );
}

/** The live thought -> action -> observation trace for one durable run (browser/desktop/routine/chat -
 * "code" runs don't exist as a `RunStore` kind yet), shared by every `CompanionPanel` kind: 'run' target.
 * "The tier that answered" is only knowable from an `escalated` trace entry (nothing records it for a
 * run that stayed on the local tier the whole time), so a tier badge only appears once one exists. */
export function RunTheatre({ id }: { id: string }) {
  const run = useRun(id);
  const active = !isTerminal(run.data?.status);
  useTick(active);

  if (run.isLoading) return <Spinner />;
  if (run.error) return <ErrorState error={run.error} retry={() => void run.refetch()} />;
  const r = run.data;
  if (!r) return <Empty title="Run not found" />;

  const elapsedEnd = active ? new Date().toISOString() : r.updated;
  const escalations = r.trace.filter((e) => e.type === 'escalated');
  const tier = escalations.length ? escalations[escalations.length - 1]?.to : null;
  const terminal = isTerminal(r.status);

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2 text-xs">
        <Badge tone="neutral">{r.kind}</Badge>
        <Badge tone={runStatusTone(r.status)}>{r.status}</Badge>
        {tier && <Badge tone="accent">answered by {tier}</Badge>}
        <span className="ml-auto inline-flex items-center gap-1 text-muted">
          <Clock size={12} /> {formatElapsed(r.created, elapsedEnd)}
        </span>
      </div>
      <div className="min-h-0 flex-1 space-y-2 overflow-auto p-3">
        <div className="text-sm font-medium">{r.goal}</div>
        {r.plan && <PlanBlock id={r.id} plan={r.plan} awaiting={r.status === 'awaiting_plan'} />}
        {r.trace.length === 0 && <div className="text-xs text-muted">No steps yet.</div>}
        {r.trace.map((entry, i) => (
          <TraceStep key={i} entry={entry} />
        ))}
        {terminal && (
          <div className={cn('rounded-lg border p-2.5 text-sm', r.status === 'error' ? 'border-bad/40' : 'border-line')}>
            <div className="mb-1 text-xs uppercase tracking-wide text-muted">{r.status === 'error' ? 'Error' : r.status === 'cancelled' ? 'Cancelled' : 'Result'}</div>
            {r.final || <span className="text-muted">No final text.</span>}
            <div className="mt-2"><FeedbackButtons target="run" id={r.id} runId={r.id} {...(tier ? { tier } : {})} /></div>
          </div>
        )}
      </div>
    </div>
  );
}
