import { Link, useParams } from '@tanstack/react-router';
import { Hammer } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { isLiveBuild, useBuildJob, useBuildJobs, useBuildSettings, useSaveBuildSettings, useStartBuild } from '@/api/buildHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { ArtifactViewer, BuildActions, DeliveryCard, GateBar, Kanban, STATUS_LABEL, STATUS_TONE, Stepper, phaseSteps, titleOf } from '@/features/build/BuildParts';
import { useUi } from '@/store/ui';

function SettingsStrip() {
  const q = useBuildSettings();
  const save = useSaveBuildSettings();
  const toast = useUi((s) => s.toast);
  const [budget, setBudget] = useState<string | null>(null);
  const s = q.data;
  if (!s) return null;
  const shown = budget ?? String(s.budget_usd);
  const fail = (e: unknown) => toast({ title: 'Could not save', body: errorMessage(e), kind: 'error' });
  return (
    <details className="rounded-lg border border-line bg-panel px-3 py-2 text-sm">
      <summary className="cursor-pointer text-muted">Limits and approvals: ${s.budget_usd.toFixed(2)} per build, approval after {s.gates.length ? s.gates.join(', ') : 'nothing (runs straight through)'}</summary>
      <form
        className="mt-2 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          const n = Number(shown);
          if (!(n >= 0.5 && n <= s.budget_max_usd)) return;
          save.mutate({ budget_usd: n }, { onSuccess: () => setBudget(null), onError: fail });
        }}
      >
        <label className="flex flex-col gap-1 text-xs text-muted">Spending cap per build (USD)
          <Input aria-label="Spending cap per build" type="number" step="any" min="0.5" max={s.budget_max_usd} value={shown} onChange={(e) => setBudget(e.target.value)} className="w-32" />
        </label>
        <Button type="submit" size="sm" disabled={save.isPending}>Save</Button>
        <fieldset className="flex flex-wrap items-center gap-3 text-xs text-muted">
          <legend className="mb-1">Ask for approval after</legend>
          {s.all_gates.map((g) => (
            <label key={g} className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={s.gates.includes(g)}
                onChange={(e) => save.mutate({ gates: e.target.checked ? [...s.gates, g] : s.gates.filter((x) => x !== g) }, { onError: fail })}
              />
              {g}
            </label>
          ))}
        </fieldset>
      </form>
    </details>
  );
}

export function BuildPage() {
  const q = useBuildJobs();
  const start = useStartBuild();
  const toast = useUi((s) => s.toast);
  const [idea, setIdea] = useState('');
  const jobs = q.data?.jobs ?? [];
  return (
    <Page title="Build" width="read">
      <div className="space-y-4">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (idea.trim().length < 4) return;
            start.mutate({ idea: idea.trim() }, { onSuccess: () => setIdea(''), onError: (er) => toast({ title: 'Could not start', body: errorMessage(er), kind: 'error' }) });
          }}
        >
          <Input aria-label="What should I build?" placeholder="e.g. a todo web app with login" value={idea} onChange={(e) => setIdea(e.target.value)} />
          <Button type="submit" disabled={start.isPending || idea.trim().length < 4}><Hammer size={15} /> Build</Button>
        </form>
        <SettingsStrip />
        {q.isLoading ? <Skeleton variant="card" count={3} /> : q.error ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : jobs.length === 0 ? (
          <Empty icon={<Hammer size={20} />} title="Nothing built yet." hint="Describe an app above, or type /build in any chat." />
        ) : (
          jobs.map((j) => (
            <Card key={j.id} className="flex flex-col gap-2" aria-label={`Build ${titleOf(j)}`}>
              <div className="flex items-start gap-2">
                <Link to="/build/$jobId" params={{ jobId: j.id }} className="min-w-0 flex-1 truncate rounded text-base font-semibold text-fg no-underline hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">{titleOf(j)}</Link>
                <Badge tone={STATUS_TONE[j.status]}>{STATUS_LABEL[j.status]}</Badge>
              </div>
              {isLiveBuild(j.status) || j.error ? <div className="text-xs text-muted">{j.error || j.step}</div> : null}
              <div className="flex items-center justify-between text-xs text-muted">
                <span>{j.phase} · ${j.cost.toFixed(2)}</span>
                <BuildActions j={j} />
              </div>
            </Card>
          ))
        )}
      </div>
    </Page>
  );
}

export function BuildJobPage({ jobId }: { jobId: string }) {
  const q = useBuildJob(jobId);
  const [tab, setTab] = useState<'docs' | 'stories' | 'log'>('docs');
  if (q.isLoading) return <Page title="Build" width="wide"><Skeleton variant="card" count={3} label="Loading the build…" /></Page>;
  if (q.error || !q.data) return <ErrorState error={q.error ?? new Error('Not found')} retry={() => void q.refetch()} />;
  const j = q.data;
  const tabs = [['docs', 'Documents'], ['stories', `Stories${j.board ? ` (${j.board.done}/${j.board.total})` : ''}`], ['log', 'Log']] as const;
  return (
    <Page title={titleOf(j)} width="wide" actions={<Badge tone={STATUS_TONE[j.status]}>{STATUS_LABEL[j.status]}</Badge>}>
      <div className="space-y-4">
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted">
          <span>${j.cost.toFixed(2)} spent · {j.workspace}</span>
          {j.session ? <Link to="/chat/$sid" params={{ sid: j.session }} className="print:hidden">Open chat</Link> : null}
          <span className="ml-auto"><BuildActions j={j} /></span>
        </div>
        <Stepper label="Build phases" steps={phaseSteps(j)} />
        {j.step && isLiveBuild(j.status) ? <div className="text-xs text-muted" role="status">{j.step}</div> : null}
        {j.error ? <div className="rounded-lg bg-bad-subtle p-2 text-sm text-bad-fg" role="alert">{j.error}</div> : null}
        <GateBar j={j} />
        <DeliveryCard j={j} />
        <div role="tablist" aria-label="Build views" className="flex gap-1 border-b border-line">
          {tabs.map(([id, label]) => (
            <button key={id} role="tab" type="button" aria-selected={tab === id} onClick={() => setTab(id)} className={`px-3 py-1.5 text-sm ${tab === id ? 'border-b-2 border-accent font-medium text-accent' : 'text-muted hover:text-fg'}`}>{label}</button>
          ))}
        </div>
        {tab === 'docs' ? <ArtifactViewer j={j} /> : null}
        {tab === 'stories' ? (j.board ? (
          <div className="space-y-3">
            {j.board.problems.length ? <div className="rounded-lg bg-warn-subtle p-2 text-sm text-warn-fg">{j.board.problems[0]}</div> : null}
            <Kanban board={j.board} />
          </div>
        ) : <Empty title="No stories yet." hint={j.board_error || 'They appear once the story breakdown is written.'} />) : null}
        {tab === 'log' ? <pre className="max-h-96 overflow-auto rounded-lg border border-line bg-panel p-3 text-xs" aria-label="Build log">{j.tail || 'No output yet.'}</pre> : null}
      </div>
    </Page>
  );
}

export function BuildJobRoute() {
  const { jobId } = useParams({ strict: false }) as { jobId?: string };
  return jobId ? <BuildJobPage jobId={jobId} /> : null;
}
