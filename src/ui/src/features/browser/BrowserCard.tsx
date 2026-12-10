import { Globe } from 'lucide-react';
import { ApiError, errorMessage } from '@/api/client';
import { useEffect, useState } from 'react';
import { describeRun, isActive, lastUrl, parseParams, STATUS_LABEL, useBrowserRun, useCancelRun, useResumeRun, useSaveRecipe, type RunStatus } from '@/api/browserHooks';
import { useReview } from '@/api/agentHooks';
import { ReviewCard } from '@/features/reviews/ReviewCard';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Collapsible } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { useUi } from '@/store/ui';

export const runTone = (s: RunStatus): Tone => (s === 'done' ? 'ok' : s === 'error' || s === 'cancelled' ? 'bad' : s === 'running' ? 'accent' : 'warn');

/** Inline chat card for a browser run: status, what is needed from you, and links to watch / take control. */
const autoOpened = new Set<string>();   // runs whose live view was already opened once: closing the panel must not reopen it

export function BrowserCard({ runId, autoOpen = false }: { runId: string; autoOpen?: boolean }) {
  const { data: run, error } = useBrowserRun(runId);
  const resume = useResumeRun();
  const cancel = useCancelRun();
  const save = useSaveRecipe();
  const review = useReview(run?.status === 'awaiting_review' ? run.review_id : null);
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState('');
  const [params, setParams] = useState('');
  const toast = useUi((s) => s.toast);
  const openCompanion = useUi((s) => s.openCompanion);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  // deciding a review now resumes its run on the server (PB-09); this follow-up call is kept for older servers, and a 409 only means "already resumed"
  const failUnlessResumed = (title: string) => (e: unknown) => {
    if (!(e instanceof ApiError && e.status === 409)) fail(title)(e);
  };
  // BF-F4: a browse started from chat opens the live view on the right, once, as soon as the run has its session
  const live = !!run && !!run.session_id && (run.status === 'running' || run.status === 'needs_user' || run.status === 'awaiting_review');
  useEffect(() => {
    if (!autoOpen || !live || !run || autoOpened.has(run.id)) return;
    autoOpened.add(run.id);
    openCompanion({ kind: 'browser', id: run.session_id as string, title: run.goal, url: lastUrl(run.history ?? []) });
  }, [autoOpen, live, run, openCompanion]);
  if (error) return <div className="text-xs text-bad">Could not load the browser run.</div>;
  if (!run) return <div className="text-xs text-muted">Starting the browser…</div>;
  const source = lastUrl(run.history);
  const sentence = describeRun(run);
  return (
    <div className="mt-2 space-y-2 rounded-xl border border-line p-2.5 text-sm" aria-label="Browser run">
      <div className="flex flex-wrap items-center gap-2">
        <Globe size={14} className="text-accent" />
        <b className="truncate">{run.goal}</b>
        <Badge tone={runTone(run.status)}>{STATUS_LABEL[run.status]}</Badge>
        {run.escalated ? <Badge tone="accent" title="the local model needed help from a stronger one">escalated</Badge> : null}
        <span className="text-xs text-muted" title="actions in the whole run, and how many times you were asked">
          {run.steps} {run.steps === 1 ? 'action' : 'actions'}
          {run.approvals ? ` · ${run.approvals} ${run.approvals === 1 ? 'approval' : 'approvals'}` : ''}
        </span>
        {run.allowed_domains?.length ? <Badge tone="neutral" title="You approved the first interaction; the rest of this run does not ask again for this site (purchases, sign-ins and submits are still reviewed)">allowed: {run.allowed_domains.join(', ')}</Badge> : null}
      </div>
      {run.status === 'needs_user' ? (
        <div className="rounded-lg border border-warn/40 p-2 text-warn">{sentence.text}</div>
      ) : (
        run.status !== 'done' && <div className="text-xs text-muted" role="status">{sentence.text}</div>
      )}
      {run.status === 'awaiting_review' && review.data && (
        <ReviewCard
          review={review.data}
          compact
          onDecided={() => {
            // approved or rejected, the decision is made - the agent takes it from here (continues, or is told
            // not to retry and adapts). Nothing further should need a click.
            resume.mutate({ id: run.id }, { onError: failUnlessResumed('Could not continue') });
          }}
        />
      )}
      {run.status === 'awaiting_review' && !review.data && <div className="text-xs text-muted">Loading the approval…</div>}
      {run.final && run.status !== 'needs_user' && (
        <div className="space-y-1">
          <div className="whitespace-pre-wrap break-words">{run.final}</div>
          {source && (
            <a href={source} target="_blank" rel="noreferrer" className="block truncate text-xs text-muted underline">
              Source: {source}
            </a>
          )}
        </div>
      )}
      {run.trace.length > 0 && (
        <Collapsible
          variant="subtle"
          title={`Steps (${run.trace.length})`}
          className="text-xs"
        >
          <ol className="mt-1 space-y-1.5 border-l border-line pl-2.5">
            {run.trace.map((t, i) => (
              <li key={i} className="flex flex-wrap items-center gap-1.5">
                {/* the model's own step counter restarts at 1 on every resume; index this list instead so the numbering reads as one continuous run */}
                <span className="text-muted tabular-nums font-mono text-xs">{i + 1}.</span>
                <span className="font-mono text-fg font-medium">{t.tool}</span>
                {t.target?.name && <span className="text-muted">"{t.target.name}"</span>}
                <Badge tone={t.status === 'ok' ? 'ok' : t.status === 'review' ? 'warn' : t.status === 'denied' ? 'bad' : 'neutral'}>{t.status}</Badge>
              </li>
            ))}
          </ol>
        </Collapsible>
      )}
      <div className="text-xs text-muted">{new Date(run.updated).toLocaleString()}</div>
      <div className="flex flex-wrap gap-2">
        {run.session_id && (
          <button
            type="button"
            onClick={() => openCompanion({ kind: 'browser', id: run.session_id, title: run.goal, url: source })}
            className="text-xs underline text-accent cursor-pointer"
          >
            Watch / take control
          </button>
        )}
        {run.status === 'needs_user' && (
          <Button size="sm" variant="primary" disabled={resume.isPending} onClick={() => resume.mutate({ id: run.id }, { onError: fail('Could not continue') })}>
            Done
          </Button>
        )}
        {(run.status === 'paused' || run.status === 'stalled' || run.status === 'max_steps') && (
          <>
            <Button size="sm" disabled={resume.isPending} title={sentence.continueHint} onClick={() => resume.mutate({ id: run.id }, { onError: fail('Could not continue') })}>
              Continue
            </Button>
            {sentence.continueHint && <span className="self-center text-xs text-muted">{sentence.continueHint}</span>}
          </>
        )}
        {run.status === 'done' && !naming && (
          <Button size="sm" onClick={() => setNaming(true)}>
            Save as recipe
          </Button>
        )}
        {(isActive(run.status) || run.status === 'needs_user' || run.status === 'paused') && (
          <Button size="sm" variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate(run.id, { onError: fail('Could not cancel') })}>
            Cancel
          </Button>
        )}
      </div>
      {naming && (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate(
              { runId: run.id, name: name.trim(), params: parseParams(params) },
              { onSuccess: () => { setNaming(false); toast({ title: 'Recipe saved', body: name.trim(), kind: 'info' }); }, onError: fail('Could not save the recipe') },
            );
          }}
        >
          <Input aria-label="Recipe name" placeholder="contact-form" value={name} onChange={(e) => setName(e.target.value)} className="w-40" />
          <Input aria-label="Parameters" placeholder="who=Ada, city=Kolkata (optional)" value={params} onChange={(e) => setParams(e.target.value)} className="w-64" />
          <Button size="sm" type="submit" variant="primary" disabled={save.isPending || !name.trim()}>
            Save
          </Button>
        </form>
      )}
    </div>
  );
}
