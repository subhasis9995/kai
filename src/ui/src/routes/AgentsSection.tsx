import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useAgentActions, useAgents, useAgentTrash } from '@/api/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Textarea } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

/** Agents (roles a team can use): create with Claude, approve a draft, delete to trash, restore. Saving is only ever your click. */
export function AgentsSection() {
  const agents = useAgents();
  const trash = useAgentTrash();
  const act = useAgentActions();
  const toast = useUi((s) => s.toast);
  const [idea, setIdea] = useState('');
  const [draft, setDraft] = useState<{ title: string; body: string } | null>(null);
  const err = (e: unknown) => toast({ title: 'Action failed', body: errorMessage(e), kind: 'error' });
  const ok = (title: string) => (r: { message?: string }) => toast({ title, body: r.message, kind: 'success' });
  const rows = agents.data?.agents ?? [];
  const bin = trash.data?.trash ?? [];

  const create = () =>
    act.author.mutate(idea.trim(), {
      onError: err,
      onSuccess: (r) => {
        setDraft({ title: r.name ? `Agent draft: ${r.name}` : 'Agent', body: r.text ?? r.message ?? '' });
        setIdea('');
      },
    });

  return (
    <Card className="space-y-3 overflow-hidden py-3" aria-label="Agents">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">Agents</h3>
        <span className="font-mono text-[11px] text-muted">{rows.length} saved</span>
        <a href="/app/garden" className="ml-auto text-xs text-accent hover:underline">Open the Garden to build by hand, wire agents together and review them</a>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-xl bg-gradient-to-r from-accent/[0.07] to-transparent p-2">
        <Textarea id="agent-idea" aria-label="What should the agent do?" rows={1} className="min-h-9 min-w-48 flex-1 resize-none" value={idea} onChange={(e) => setIdea(e.target.value)}
          placeholder="Describe an agent, e.g. a sceptical reviewer that checks claims against their sources" />
        <Button variant="primary" size="sm" disabled={act.author.isPending || idea.trim().length < 3} onClick={create}>
          {act.author.isPending ? 'Claude is writing and testing it…' : 'Create agent with Claude'}
        </Button>
      </div>
      {draft && (
        <pre className="max-h-48 overflow-auto rounded bg-panel-alt p-3 font-mono text-xs whitespace-pre-wrap" aria-label={draft.title}>{draft.body}</pre>
      )}
      {rows.length === 0 ? (
        <p className="text-xs text-muted">No agents yet.</p>
      ) : (
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {rows.map((a) => (
            <div key={a.name} className={cn('relative flex flex-col gap-1 rounded-xl border py-2 pl-4 pr-3 text-sm', a.status === 'draft' ? 'border-dashed border-warn/50' : 'border-line')}>
              <span className={cn('absolute inset-y-2 left-1.5 w-0.5 rounded-full', a.status === 'draft' ? 'bg-warn' : a.status === 'active' ? 'bg-ok' : 'bg-muted/40')} aria-hidden />
              <div className="flex items-center gap-2">
                <span className="font-medium">{a.name}</span>
                <Badge tone={a.status === 'active' ? 'ok' : a.status === 'draft' ? 'warn' : 'neutral'}>{a.status}</Badge>
                <span className="ml-auto font-mono text-[11px] text-muted">{a.uses ?? 0} uses</span>
              </div>
              <span className="line-clamp-2 text-xs text-muted">{a.description}</span>
              <span className="mt-auto flex gap-1.5 pt-1">
                {a.status === 'draft' && (
                  <>
                    <Button size="sm" variant="primary" disabled={act.approve.isPending} onClick={() => act.approve.mutate(a.name, { onError: err, onSuccess: ok('Agent approved') })}>Approve</Button>
                    <Button size="sm" onClick={() => act.discard.mutate(a.name, { onError: err, onSuccess: ok('Draft discarded') })}>Discard</Button>
                  </>
                )}
                {a.status !== 'draft' && (
                  <Button size="sm" variant="ghost" onClick={() => act.remove.mutate(a.name, { onError: err, onSuccess: ok('Moved to trash') })}>Delete</Button>
                )}
              </span>
            </div>
          ))}
        </div>
      )}
      {bin.length > 0 && (
        <div className="space-y-1 border-t border-border pt-2">
          <h4 className="text-xs font-medium text-muted">Trash (kept 30 days)</h4>
          {bin.map((a) => (
            <div key={a.name} className="flex items-center gap-2 text-sm">
              <span>{a.name}</span>
              <Button size="sm" className="ml-auto" onClick={() => act.restore.mutate(a.name, { onError: err, onSuccess: ok('Agent restored') })}>Restore</Button>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
