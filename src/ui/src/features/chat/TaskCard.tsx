import { Check, FolderOpen, X } from 'lucide-react';
import { post } from '@/api/client';
import { useApprovals, useDecide, useMessageActions, useOutputRoot } from '@/api/hooks';
import type { ChatMessage, TaskSnapshot } from '@/api/schema';
import { Badge, statusTone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { num } from '@/lib/format';
import { errorMessage } from '@/api/client';
import { useUi } from '@/store/ui';

/** Task card inside chat: live status; clicking it opens the task log in the right-hand panel (no page change). */
export function TaskCard({ taskId, snap }: { taskId: number; snap?: TaskSnapshot }) {
  const openTask = useUi((s) => s.openTask);
  const decide = useDecide();
  const approvals = useApprovals();
  const pending = approvals.data?.approvals.find((a) => a.ref.startsWith(`task:${taskId}:`));
  const total = snap?.total_steps ?? 0;
  const pct = snap ? (snap.status === 'Done' ? 100 : total ? Math.round((100 * snap.done_steps) / total) : 0) : 0;
  return (
    <div className="mt-1 min-w-[260px] rounded-xl border border-line bg-panel p-3" data-testid={`task-card-${taskId}`}>
      <div className="flex items-center gap-2">
        <button className="cursor-pointer font-semibold text-accent hover:underline" onClick={() => openTask(taskId)}>
          Task #{taskId}
        </button>
        {snap && <Badge tone={statusTone(snap.status)}>{snap.status}</Badge>}
      </div>
      {snap && (
        <>
          <div className="mt-1 text-sm">{snap.message.slice(0, 140)}</div>
          <div className="my-2 h-1.5 overflow-hidden rounded bg-fg/10">
            <div className="h-full bg-accent transition-[width]" style={{ width: `${pct}%` }} />
          </div>
          <div className="text-xs text-muted">
            {total ? `step ${snap.done_steps}/${total} · ` : ''}
            {num(snap.cloud_tokens)} tokens
          </div>
          {(snap.status === 'Done' || snap.status === 'Failed') && snap.result && <pre className="mt-2 max-h-44 overflow-auto whitespace-pre-wrap rounded-lg bg-fg/5 p-2 text-xs">{snap.result}</pre>}
        </>
      )}
      {(snap?.approval || pending) && (
        <div className="mt-2 rounded-lg border border-warn/50 p-2 text-sm">
          <b>Approval needed</b>
          <div className="text-muted">Task #{taskId} needs your approval to continue.</div>
          <div className="mt-2 flex gap-2">
            <Button size="sm" variant="primary" disabled={decide.isPending} onClick={() => decide.mutate({ id: (snap?.approval?.id as number) ?? pending?.id ?? 0, approve: true })}>
              <Check size={14} /> Approve
            </Button>
            <Button size="sm" variant="danger" disabled={decide.isPending} onClick={() => decide.mutate({ id: (snap?.approval?.id as number) ?? pending?.id ?? 0, approve: false })}>
              <X size={14} /> Reject
            </Button>
          </div>
        </div>
      )}
      <Button size="sm" className="mt-2" onClick={() => openTask(taskId)}>
        Open log &amp; output
      </Button>
    </div>
  );
}

/** "This looks like work for a task" → choose where output goes → task created. */
export function TaskProposal({ msg }: { msg: ChatMessage }) {
  const actions = useMessageActions();
  const root = useOutputRoot();
  const toast = useUi((s) => s.toast);
  const start = (path: string | null) => actions.start.mutate({ mid: msg.id, path }, { onError: (e) => toast({ title: 'Could not start the task', body: errorMessage(e), kind: 'error' }) });
  const pick = async () => {
    try {
      const d = await post<{ path: string | null }>('/api/fs/pick', {});
      if (d.path) start(d.path);
    } catch (e) {
      toast({ title: 'Could not open the folder picker', body: errorMessage(e), kind: 'error' });
    }
  };
  if (msg.kind === 'proposal') {
    return (
      <div className="rounded-xl border border-line p-3">
        This looks like work for a task:
        <div className="my-1 italic text-muted">{msg.content}</div>
        <Button size="sm" variant="primary" disabled={actions.ask.isPending} onClick={() => actions.ask.mutate(msg.id)}>
          Submit as task
        </Button>
      </div>
    );
  }
  return (
    <div className="rounded-xl border border-line p-3">
      Where should I store the output for:
      <div className="my-1 italic text-muted">{msg.content}</div>
      <div className="mb-2 text-xs text-muted">
        Settings folder: <code>{root.data?.path ?? '…'}</code>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="primary" disabled={actions.start.isPending} onClick={() => start(null)}>
          Use settings folder
        </Button>
        <Button size="sm" disabled={actions.start.isPending} onClick={() => void pick()}>
          <FolderOpen size={14} /> Choose another folder…
        </Button>
      </div>
    </div>
  );
}
