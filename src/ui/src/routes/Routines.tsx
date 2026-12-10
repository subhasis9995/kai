import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { describeTrigger, useParseRoutine, useRoutineAction, useRoutineRuns, useRoutines, type Routine } from '@/api/autoHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Textarea } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

export function RoutineCard({ r }: { r: Routine }) {
  const act = useRoutineAction();
  const [showRuns, setShowRuns] = useState(false);
  const runs = useRoutineRuns(showRuns ? r.id : null);
  const toast = useUi((s) => s.toast);
  const go = (action: 'active' | 'paused' | 'run' | 'delete') => act.mutate({ id: r.id, action }, { onError: (e) => toast({ title: 'Could not do that', body: errorMessage(e), kind: 'error' }) });
  return (
    <Card className="space-y-2" aria-label={`Routine ${r.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <b className="text-sm">{r.name}</b>
        <Badge tone={r.status === 'active' ? 'ok' : r.status === 'paused' ? 'warn' : 'accent'}>{r.status === 'draft' ? 'draft: not running' : r.status}</Badge>
        <span className="text-xs text-muted">{describeTrigger(r.trigger)}</span>
      </div>
      {r.summary && <p className="text-sm">{r.summary}</p>}
      <ol className="list-decimal space-y-0.5 pl-5 text-sm">
        {r.risks.map((x, i) => (
          <li key={i}>
            <code>{x.tool}</code>{' '}
            <Badge tone={x.asks_first ? 'warn' : 'neutral'}>{x.asks_first ? 'asks you first' : x.risk.toLowerCase().replace('_', ' ')}</Badge>
          </li>
        ))}
      </ol>
      {r.status === 'draft' && <p className="text-xs text-warn-fg">Read the steps above. Nothing runs until you switch it on. Steps that send or change things outside this computer always wait for your approval.</p>}
      <div className="flex flex-wrap gap-2">
        {r.status !== 'active' && (
          <Button size="sm" variant="primary" disabled={act.isPending} onClick={() => go('active')}>
            Switch on
          </Button>
        )}
        {r.status === 'active' && (
          <Button size="sm" onClick={() => go('paused')}>
            Pause
          </Button>
        )}
        <Button size="sm" disabled={act.isPending} onClick={() => go('run')}>
          Run now
        </Button>
        <Button size="sm" onClick={() => setShowRuns((v) => !v)}>
          {showRuns ? 'Hide history' : 'History'}
        </Button>
        <Button size="sm" variant="danger" onClick={() => go('delete')}>
          Delete
        </Button>
      </div>
      {showRuns && (
        <ul className="space-y-1 text-xs" aria-label="Run history">
          {runs.data?.runs.length ? runs.data.runs.map((run) => (
            <li key={run.id} className="rounded-lg bg-fg/5 px-2 py-1">
              {new Date(run.ts).toLocaleString()} · <b>{run.status}</b>
              {run.log.map((l) => <div key={l.step} className="text-muted">step {l.step} {l.tool}: {l.status}{l.detail ? ` (${l.detail})` : ''}</div>)}
            </li>
          )) : <li className="text-muted">No runs yet.</li>}
        </ul>
      )}
    </Card>
  );
}

export function RoutinesPage() {
  const list = useRoutines();
  const parse = useParseRoutine();
  const toast = useUi((s) => s.toast);
  const [text, setText] = useState('');
  if (list.isLoading)
    return (
      <Page title="Routines" width="read">
        <Skeleton variant="card" count={3} />
      </Page>
    );
  if (list.error || !list.data) return <ErrorState error={list.error} retry={() => void list.refetch()} />;
  return (
    <Page title="Routines" width="read" bodyClassName="space-y-4">
      <Card className="space-y-2">
        <label htmlFor="rtext" className="text-sm font-medium">
          Describe what should happen
        </label>
        <Textarea id="rtext" className="h-20" placeholder="Every weekday at 8, summarize my unread mail and add anything urgent to my goals" value={text} onChange={(e) => setText(e.target.value)} />
        <Button variant="primary" disabled={parse.isPending || text.trim().length < 5} onClick={() => parse.mutate(text.trim(), { onSuccess: () => setText(''), onError: (e) => toast({ title: 'I could not turn that into a routine', body: errorMessage(e), kind: 'error' }) })}>
          {parse.isPending ? 'Reading…' : 'Create a draft'}
        </Button>
        <p className="text-xs text-muted">The assistant reads your sentence once and shows the exact steps. After you switch it on, plain code runs it: no guessing at run time.</p>
      </Card>
      {list.data.routines.length ? list.data.routines.map((r) => <RoutineCard key={r.id} r={r} />) : <Empty title="No routines yet" hint="Routines repeat something for you, on a schedule or when something happens." />}
    </Page>
  );
}
