import { Target } from 'lucide-react';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useAddMilestone, useCreateGoal, useDiscussGoal, useGoalLinks, useGoals, useGoalStatus, useSetMilestone, type Goal } from '@/api/autoHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Label } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

export const pct = (p: number) => `${Math.round(p * 100)}%`;

export function GoalCard({ goal }: { goal: Goal }) {
  const setMs = useSetMilestone();
  const add = useAddMilestone();
  const status = useGoalStatus();
  const discuss = useDiscussGoal();
  const navigate = useNavigate();
  const toast = useUi((s) => s.toast);
  const [expanded, setExpanded] = useState(false);
  const links = useGoalLinks(goal.id, expanded);
  const [title, setTitle] = useState('');
  const [due, setDue] = useState('');
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  return (
    <Card className="space-y-3" aria-label={`Goal ${goal.title}`}>
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle>{goal.title}</CardTitle>
        <Badge tone={goal.status === 'completed' ? 'ok' : goal.status === 'paused' ? 'warn' : 'accent'}>{goal.status}</Badge>
        {goal.overdue > 0 && <Badge tone="bad">{goal.overdue} overdue</Badge>}
        {goal.days_left !== null && <span className="text-xs text-muted">{goal.days_left >= 0 ? `${goal.days_left} days left` : `${-goal.days_left} days past target`}</span>}
        <div className="ml-auto flex items-center gap-1.5">
          <Button size="sm" variant={expanded ? 'primary' : 'outline'} onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
            {expanded ? 'Hide Details' : 'Details & Links'}
          </Button>
          <Button
            size="sm"
            variant="outline"
            aria-label={`Discuss ${goal.title} in chat`}
            disabled={discuss.isPending}
            onClick={() =>
              discuss.mutate(goal.id, {
                onSuccess: (d) => void navigate({ to: '/chat/$sid', params: { sid: d.session_id } }),
                onError: fail('Could not open the chat'),
              })
            }
          >
            Discuss in chat
          </Button>
          {goal.status === 'active' && (
            <Button size="sm" onClick={() => status.mutate({ id: goal.id, status: 'paused' }, { onError: fail('Could not pause') })}>
              Pause
            </Button>
          )}
          {goal.status === 'paused' && (
            <Button size="sm" onClick={() => status.mutate({ id: goal.id, status: 'active' }, { onError: fail('Could not resume') })}>
              Resume
            </Button>
          )}
        </div>
      </div>
      {goal.outcome && <p className="text-sm text-muted">{goal.outcome}</p>}
      <div className="flex items-center gap-2">
        <div className="h-2 flex-1 overflow-hidden rounded bg-fg/10" role="progressbar" aria-label={`${goal.title} progress`} aria-valuenow={Math.round(goal.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
          <div className="h-full bg-accent" style={{ width: pct(goal.progress) }} />
        </div>
        <span className="text-xs text-muted">{pct(goal.progress)}</span>
      </div>

      <div
        className={cn(
          'grid transition-[grid-template-rows] duration-250 ease-out',
          expanded ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]',
        )}
      >
        <div className="min-h-0 overflow-hidden">
          <div className="space-y-3 pt-3 mt-1 border-t border-line/60">
            <div className="space-y-1.5 rounded-lg border border-line bg-bg/60 p-3">
              <div className="text-xs font-medium text-muted">Linked Sensors & Watches</div>
              {links.isLoading ? (
                <Skeleton variant="line" count={2} />
              ) : links.data?.watches?.length ? (
                <ul className="space-y-1">
                  {links.data.watches.map((w) => (
                    <li key={w.id} className="flex items-center gap-2 text-sm">
                      <Badge tone={w.status === 'active' ? 'ok' : 'warn'}>{w.kind}</Badge>
                      <span className="font-medium text-fg">{w.name}</span>
                      {w.last_value && <span className="text-xs text-muted font-mono tabular-nums">({w.last_value})</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-muted">No linked sensors/watches</p>
              )}
            </div>

            <div className="space-y-1.5 rounded-lg border border-line bg-bg/60 p-3">
              <div className="text-xs font-medium text-muted">Notes</div>
              {links.isLoading ? (
                <Skeleton variant="line" count={2} />
              ) : links.data?.notes?.length ? (
                <ul className="space-y-1">
                  {links.data.notes.map((n) => (
                    <li key={n.id} className="flex items-center gap-2 text-sm">
                      <Badge tone={n.status === 'done' ? 'ok' : n.status === 'in_progress' ? 'accent' : 'neutral'}>{n.status === 'in_progress' ? 'started' : n.status === 'open' ? 'pending' : n.status}</Badge>
                      <span className="font-medium text-fg">{n.title}</span>
                      {n.session ? <a className="text-xs" href={`/app/chat/${n.session}`}>chat</a> : null}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-muted">No notes attached. Attach one from the Notes screen.</p>
              )}
            </div>

            <div className="space-y-1.5 rounded-lg border border-line bg-bg/60 p-3">
              <div className="text-xs font-medium text-muted">Linked Routines & Cadence</div>
              {links.isLoading ? (
                <Skeleton variant="line" count={2} />
              ) : links.data?.routines?.length ? (
                <ul className="space-y-1">
                  {links.data.routines.map((r) => (
                    <li key={r.id} className="flex items-center gap-2 text-sm">
                      <Badge tone={r.status === 'active' ? 'ok' : 'warn'}>{r.status}</Badge>
                      <span className="font-medium text-fg">{r.name}</span>
                      {r.summary && <span className="text-xs text-muted">— {r.summary}</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-xs text-muted">No linked routines</p>
              )}
            </div>

            {links.data?.tasks && links.data.tasks.length > 0 && (
              <div className="space-y-1.5 rounded-lg border border-line bg-bg/60 p-3">
                <div className="text-xs font-medium text-muted">Linked Tasks</div>
                <ul className="space-y-1">
                  {links.data.tasks.map((t) => (
                    <li key={t.id} className="flex items-center gap-2 text-sm">
                      <Badge tone={t.status.toLowerCase() === 'done' ? 'ok' : 'accent'}>{t.status}</Badge>
                      <span className="text-fg">{t.title}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {links.data?.todos && links.data.todos.length > 0 && (
              <div className="space-y-1.5 rounded-lg border border-line bg-bg/60 p-3">
                <div className="text-xs font-medium text-muted">To-dos</div>
                <ul className="space-y-1">
                  {links.data.todos.map((t) => (
                    <li key={t.id} className="flex items-center gap-2 text-sm">
                      <Badge tone={t.done ? 'ok' : 'neutral'}>{t.done ? 'done' : 'open'}</Badge>
                      <span className={t.done ? 'text-muted line-through' : 'text-fg'}>{t.title}</span>
                      {t.due && <span className="text-xs text-muted">due {t.due}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="space-y-1 pt-1">
        <div className="text-xs font-medium text-muted">Milestones</div>
        <ul className="space-y-1">
          {goal.milestones.map((m) => (
            <li key={m.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" aria-label={`Milestone ${m.title}`} checked={m.status === 'done'} onChange={(e) => setMs.mutate({ id: m.id, done: e.target.checked }, { onError: fail('Could not update the milestone') })} />
              <span className={m.status === 'done' ? 'text-muted line-through' : ''}>{m.title}</span>
              {m.due && <span className={`text-xs ${m.overdue ? 'text-bad' : 'text-muted'}`}>{m.overdue ? 'overdue · ' : 'due '}{m.due}</span>}
            </li>
          ))}
        </ul>
      </div>
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!title.trim()) return;
          add.mutate({ goal: goal.id, title: title.trim(), due }, { onSuccess: () => { setTitle(''); setDue(''); }, onError: fail('Could not add the milestone') });
        }}
      >
        <Input aria-label={`New milestone for ${goal.title}`} placeholder="Add a milestone" className="min-w-[10rem] flex-1" value={title} onChange={(e) => setTitle(e.target.value)} />
        <Input aria-label="Milestone due date" type="date" className="w-40" value={due} onChange={(e) => setDue(e.target.value)} />
        <Button type="submit" disabled={add.isPending || !title.trim()}>
          Add
        </Button>
      </form>
    </Card>
  );
}

export function GoalsPage() {
  const goals = useGoals();
  const create = useCreateGoal();
  const toast = useUi((s) => s.toast);
  const [title, setTitle] = useState('');
  const [target, setTarget] = useState('');
  const [ms, setMs] = useState('');
  if (goals.isLoading)
    return (
      <Page title="Goals">
        <Skeleton variant="card" count={3} label="Loading goals…" />
      </Page>
    );
  if (goals.error || !goals.data) return <ErrorState error={goals.error} retry={() => void goals.refetch()} />;
  const list = goals.data.goals;
  return (
    <Page title="Goals" bodyClassName="space-y-4">
      <Card>
        <form
          className="grid gap-2 sm:grid-cols-[1fr_10rem]"
          onSubmit={(e) => {
            e.preventDefault();
            create.mutate(
              { title: title.trim(), target_date: target, milestones: ms.split('\n').map((x) => x.trim()).filter(Boolean) },
              { onSuccess: () => { setTitle(''); setTarget(''); setMs(''); }, onError: (er) => toast({ title: 'Could not create the goal', body: errorMessage(er), kind: 'error' }) },
            );
          }}
        >
          <div>
            <Label htmlFor="gtitle">New goal</Label>
            <Input id="gtitle" placeholder="Run a 10k" value={title} onChange={(e) => setTitle(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="gtarget">Target date</Label>
            <Input id="gtarget" type="date" value={target} onChange={(e) => setTarget(e.target.value)} />
          </div>
          <div className="sm:col-span-2">
            <Label htmlFor="gms">Milestones (one per line, optional)</Label>
            <textarea id="gms" className="h-20 w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30" value={ms} onChange={(e) => setMs(e.target.value)} />
          </div>
          <div className="sm:col-span-2">
            <Button type="submit" variant="primary" disabled={create.isPending || !title.trim()}>
              Create goal
            </Button>
          </div>
        </form>
      </Card>
      {list.length ? list.map((g) => <GoalCard key={g.id} goal={g} />) : <Empty icon={<Target size={20} />} title="No goals yet" hint="A goal is an outcome with milestones. Ask the assistant to plan one, or add it above." />}
    </Page>
  );
}
