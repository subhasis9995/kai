import { Check, Pause, Play, Square } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  isActiveBuild,
  isLiveBuild,
  isResumableBuild,
  useBuildAction,
  usePushBuild,
  useBuildArtifact,
  useBuildArtifactPrevious,
  useBuildArtifacts,
  useRequestChanges,
  type BuildAction,
  type BuildBoard,
  type BuildJob,
  type BuildPhase,
  type BuildStatus,
} from '@/api/buildHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Empty } from '@/components/ui/states';
import { Stepper, type StepState } from '@/features/common/Stepper';
import { Markdown } from '@/lib/markdown';
import { changedCount, diffLines } from './diff';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

export const STATUS_TONE: Record<BuildStatus, Tone> = {
  queued: 'accent', running: 'accent', awaiting_approval: 'warn', paused: 'warn', blocked: 'bad', done: 'ok', failed: 'bad', cancelled: 'neutral', interrupted: 'bad',
};
export const STATUS_LABEL: Record<BuildStatus, string> = {
  queued: 'Queued', running: 'Building', awaiting_approval: 'Needs your approval', paused: 'Paused', blocked: 'Stopped', done: 'Done', failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Interrupted',
};
const PHASE_LABEL: Partial<Record<BuildPhase, string>> = {
  bootstrap: 'Set up', brief: 'Brief', prd: 'PRD', ux: 'UX', architecture: 'Architecture', stories: 'Stories', build: 'Build', verify: 'Verify', deliver: 'Deliver',
};
const STEP_ORDER: BuildPhase[] = ['bootstrap', 'brief', 'prd', 'ux', 'architecture', 'stories', 'build', 'verify', 'deliver'];
const GATE_LABEL: Record<string, string> = { prd: 'PRD', architecture: 'architecture', stories: 'story breakdown', epic: 'finished work' };

export const titleOf = (j: Pick<BuildJob, 'title'>) => (j.title.toLowerCase().startsWith('build') ? j.title : `Build: ${j.title}`);

export function phaseSteps(j: BuildJob): { label: string; state: StepState; detail?: string }[] {
  const done = new Set(j.flags.done ?? []);
  const phases = STEP_ORDER.filter((p) => p !== 'ux' || j.flags.ux);
  const stopped = j.status === 'blocked' || j.status === 'failed' || j.status === 'interrupted';
  return phases.map((p) => {
    const state: StepState = done.has(p) || j.status === 'done' ? 'done' : p === j.phase ? (stopped ? 'failed' : 'current') : 'todo';
    const st = j.flags.stories;
    return { label: PHASE_LABEL[p] ?? p, state, detail: p === 'build' && st?.total ? `${st.done}/${st.total} stories` : undefined };
  });
}

/** Pause, approve / resume, and stop; used on the list and on the job page. Approve at a gate lives in the GateBar. */
export function BuildActions({ j }: { j: Pick<BuildJob, 'id' | 'status' | 'title'> }) {
  const act = useBuildAction();
  const toast = useUi((s) => s.toast);
  const go = (action: BuildAction, fail: string) => act.mutate({ id: j.id, action }, { onError: (e) => toast({ title: fail, body: errorMessage(e), kind: 'error' }) });
  const name = titleOf(j);
  return (
    <div className="flex items-center gap-2 print:hidden">
      {isActiveBuild(j.status) ? <Button size="sm" aria-label={`Pause ${name}`} disabled={act.isPending} onClick={() => go('pause', 'Could not pause')}><Pause size={14} /> Pause</Button> : null}
      {isResumableBuild(j.status) ? <Button size="sm" aria-label={`Resume ${name}`} disabled={act.isPending} onClick={() => go('resume', 'Could not resume')}><Play size={14} /> Resume</Button> : null}
      {isLiveBuild(j.status) ? <Button size="sm" variant="ghost" aria-label={`Stop ${name}`} disabled={act.isPending} onClick={() => go('cancel', 'Could not stop')}><Square size={14} /> Stop</Button> : null}
    </div>
  );
}

/** The approval gate: shows what is being approved and offers Approve or Request changes (revisions are capped by the server). */
export function GateBar({ j }: { j: BuildJob }) {
  const act = useBuildAction();
  const changes = useRequestChanges();
  const toast = useUi((s) => s.toast);
  const [text, setText] = useState('');
  if (j.status !== 'awaiting_approval') return null;
  const gate = j.flags.gate ?? '';
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  return (
    <Card className="space-y-3 border-warn/40" role="region" aria-label="Approval needed">
      <div>
        <div className="text-sm font-semibold">Your approval is needed: {GATE_LABEL[gate] ?? gate}</div>
        <p className="text-xs text-muted">Read the document below. Approve to continue, or say what should change and it will be redone (up to 3 times).</p>
      </div>
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          changes.mutate({ id: j.id, comment: text.trim() }, { onSuccess: () => setText(''), onError: fail('Could not send the changes') });
        }}
      >
        <Button type="button" variant="primary" disabled={act.isPending || changes.isPending} onClick={() => act.mutate({ id: j.id, action: 'approve' }, { onError: fail('Could not approve') })}>
          <Check size={14} /> Approve
        </Button>
        <Input aria-label="What should change?" placeholder="What should change?" value={text} onChange={(e) => setText(e.target.value)} className="min-w-48 flex-1" />
        <Button type="submit" disabled={changes.isPending || !text.trim()}>Request changes</Button>
      </form>
    </Card>
  );
}

/** Hand-over for a finished build: how to run it, and an explicit, confirmed push (nothing is pushed on its own). */
export function DeliveryCard({ j }: { j: BuildJob }) {
  const push = usePushBuild();
  const toast = useUi((s) => s.toast);
  const [remote, setRemote] = useState('origin');
  if (j.status !== 'done') return null;
  const s = j.flags.summary;
  const pushed = j.flags.pushed;
  return (
    <Card className="space-y-3" role="region" aria-label="Delivery">
      <div className="text-sm font-semibold">Delivered{s?.branch ? ` on branch ${s.branch}` : ''}</div>
      {s?.run?.length ? <pre className="overflow-auto rounded-lg border border-line bg-bg p-2 text-xs" aria-label="How to run">{s.run.join('\n')}</pre> : <p className="text-xs text-muted">No start command was recognised. See the hand-over document.</p>}
      {pushed ? (
        <p className="text-sm text-ok-fg" role="status">Pushed {pushed.branch} to {pushed.remote}.</p>
      ) : (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!remote.trim()) return;
            if (!window.confirm(`Push branch ${s?.branch ?? ''} to ${remote.trim()}? This publishes it to that remote.`)) return;
            push.mutate({ id: j.id, remote: remote.trim() }, { onError: (er) => toast({ title: 'Could not push', body: errorMessage(er), kind: 'error' }) });
          }}
        >
          <label className="flex flex-col gap-1 text-xs text-muted">Remote name or address
            <Input aria-label="Remote" value={remote} onChange={(e) => setRemote(e.target.value)} className="w-64" />
          </label>
          <Button type="submit" size="sm" disabled={push.isPending || !remote.trim()}>Push branch</Button>
        </form>
      )}
    </Card>
  );
}

const COLUMN_TONE: Record<string, Tone> = { backlog: 'neutral', 'in-progress': 'accent', review: 'warn', blocked: 'bad', done: 'ok', dropped: 'neutral' };

export function Kanban({ board }: { board: BuildBoard }) {
  const cols = board.columns.filter((c) => c.cards.length || c.id !== 'dropped');
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5" aria-label="Stories board">
      {cols.map((c) => (
        <section key={c.id} aria-label={`${c.title}, ${c.cards.length}`} className="min-w-0 space-y-2">
          <div className="flex items-center justify-between text-xs font-semibold text-muted">
            <span>{c.title}</span>
            <Badge tone={COLUMN_TONE[c.id] ?? 'neutral'}>{c.cards.length}</Badge>
          </div>
          {c.cards.map((k) => (
            <div key={k.ref} className="rounded-lg border border-line bg-panel p-2 text-sm">
              <div className="text-xs text-muted">{k.ref}{k.epic ? ` · ${k.epic}` : ''}</div>
              <div className="font-medium">{k.title}</div>
              {k.blocked_reason ? <div className="mt-1 text-xs text-bad-fg">{k.blocked_reason}</div> : null}
            </div>
          ))}
        </section>
      ))}
    </div>
  );
}

const pick = (paths: string[], gate: string | undefined): string | null => {
  const key = gate === 'stories' ? 'epic' : gate === 'epic' ? 'story' : (gate ?? '');
  return paths.find((p) => key && p.toLowerCase().includes(key)) ?? paths[0] ?? null;
};

export function ArtifactViewer({ j }: { j: BuildJob }) {
  const list = useBuildArtifacts(j.id, `${j.status}:${j.phase}:${j.flags.done?.length ?? 0}`);
  const paths = (list.data?.artifacts ?? []).map((a) => a.path);
  const [chosen, setChosen] = useState<string | null>(null);
  const path = chosen && paths.includes(chosen) ? chosen : pick(paths, j.flags.gate);
  const doc = useBuildArtifact(j.id, path, j.status);
  const prev = useBuildArtifactPrevious(j.id, path, `${j.status}:${j.updated_at}`);
  const [showDiff, setShowDiff] = useState(true);
  const diff = prev.data != null && doc.data != null ? diffLines(prev.data, doc.data) : null;
  const changed = diff ? changedCount(diff) : 0;
  if (!paths.length) return <Empty title="No documents yet." hint="The brief, PRD, architecture and stories appear here as they are written." />;
  return (
    <div className="grid gap-3 md:grid-cols-[14rem_1fr]">
      <nav aria-label="Documents" className="space-y-1 text-sm">
        {paths.map((p) => (
          <button
            key={p}
            type="button"
            aria-current={p === path ? 'true' : undefined}
            onClick={() => setChosen(p)}
            className={cn('block w-full truncate rounded-md px-2 py-1 text-left hover:bg-fg/5', p === path && 'bg-accent/10 font-medium text-accent')}
            title={p}
          >
            {p}
          </button>
        ))}
      </nav>
      <Card className="min-w-0 overflow-x-auto" aria-label={path ?? 'Document'}>
        {diff && changed ? (
          <div className="mb-2 flex items-center gap-2 text-xs text-muted">
            <span>{changed} line{changed === 1 ? '' : 's'} changed since the earlier version</span>
            <button type="button" className="rounded border border-line px-2 py-0.5 hover:bg-fg/5" aria-pressed={showDiff} onClick={() => setShowDiff((v) => !v)}>
              {showDiff ? 'Show final text' : 'Show changes'}
            </button>
          </div>
        ) : null}
        {doc.isLoading ? <div className="text-sm text-muted">Loading…</div> : doc.error ? <div className="text-sm text-bad-fg">{errorMessage(doc.error)}</div> : diff && changed && showDiff ? (
          <pre className="whitespace-pre-wrap text-xs" aria-label="Changes">
            {diff.map((l, i) => (
              <div key={i} className={cn('px-1', l.kind === 'add' && 'bg-ok-subtle text-ok-fg', l.kind === 'del' && 'bg-bad-subtle text-bad-fg line-through')}>
                <span aria-hidden className="mr-2 select-none opacity-60">{l.kind === 'add' ? '+' : l.kind === 'del' ? '-' : ' '}</span>
                <span className="sr-only">{l.kind === 'add' ? 'added: ' : l.kind === 'del' ? 'removed: ' : ''}</span>
                {l.text}
              </div>
            ))}
          </pre>
        ) : <Markdown>{doc.data ?? ''}</Markdown>}
      </Card>
    </div>
  );
}

export { Stepper };
