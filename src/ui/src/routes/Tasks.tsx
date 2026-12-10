import { Link, useNavigate, useParams } from '@tanstack/react-router';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useSubmitTask, useTasks } from '@/api/hooks';
import { Badge, statusTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Textarea } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { TaskLog } from '@/features/tasks/TaskPanel';
import { num } from '@/lib/format';
import { useTaskControl } from '@/api/uxHooks';
import { useUi } from '@/store/ui';

export function TasksPage() {
  const tasks = useTasks();
  const submit = useSubmitTask();
  const navigate = useNavigate();
  const openTask = useUi((s) => s.openTask);
  const toast = useUi((s) => s.toast);
  const [msg, setMsg] = useState('');
  const control = useTaskControl();
  const fail = (t: string) => (er: unknown) => toast({ title: t, body: errorMessage(er), kind: 'error' });
  return (
    <Page title="Tasks" bodyClassName="space-y-4">
      <Card>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit.mutate({ message: msg }, { onSuccess: (d) => { setMsg(''); openTask(d.id); toast({ title: `Task #${d.id} queued`, kind: 'success' }); }, onError: (er) => toast({ title: 'Could not queue task', body: errorMessage(er), kind: 'error' }) });
          }}
        >
          <Textarea aria-label="New task" rows={3} placeholder="Describe a new task…" value={msg} onChange={(e) => setMsg(e.target.value)} />
          <Button type="submit" variant="primary" className="mt-2" disabled={!msg.trim() || submit.isPending}>Submit task</Button>
        </form>
      </Card>
      {tasks.isLoading ? <Skeleton variant="line" count={5} /> : tasks.error ? <ErrorState error={tasks.error} retry={() => void tasks.refetch()} /> : (tasks.data ?? []).length === 0 ? <Empty title="No tasks yet." hint="Describe one above, or type /task in chat." /> : (
        <ul className="space-y-2">
          {tasks.data?.map((t) => (
            <li key={t.id}>
              <Card className="flex flex-wrap items-center gap-2 py-3">
                <button className="cursor-pointer font-semibold text-accent hover:underline" onClick={() => openTask(t.id)}>#{t.id}</button>
                <Badge tone={statusTone(t.status)}>{t.status}</Badge>
                <span className="text-xs text-muted">{t.channel} · {num(t.cloud_tokens)} tokens</span>
                <span className="basis-full truncate text-sm sm:basis-auto sm:flex-1">{t.message}</span>
                <Button size="sm" onClick={() => void navigate({ to: '/tasks/$id', params: { id: String(t.id) } })}>Open</Button>
                {t.status !== 'Done' && t.status !== 'Failed' && (
                  <Button size="sm" variant="danger" disabled={control.isPending} onClick={() => control.mutate({ id: t.id, action: 'cancel' }, { onError: fail('Could not cancel') })}>Cancel</Button>
                )}
                {(t.status === 'Done' || t.status === 'Failed') && (
                  <Button size="sm" disabled={control.isPending} onClick={() => control.mutate({ id: t.id, action: 'retry' }, { onSuccess: () => toast({ title: 'Queued again', kind: 'success' }), onError: fail('Could not retry') })}>Retry</Button>
                )}
              </Card>
            </li>
          ))}
        </ul>
      )}
    </Page>
  );
}

export function TaskDetail() {
  const { id } = useParams({ strict: false }) as { id: string };
  const n = Number(id);
  return (
    <Page title={`Task #${n}`} subtitle={<Link to="/tasks" className="text-sm text-accent hover:underline">← All tasks</Link>}>
      <Card className="p-0"><TaskLog id={n} /></Card>
    </Page>
  );
}
