import { ArrowRight, Repeat } from 'lucide-react';
import { Badge, type Tone } from '@/components/ui/badge';
import { cn } from '@/lib/cn';
import type { AgentView, LayoutCell, Pattern } from '@/api/agentBuilderHooks';

const ROLE_LABEL: Record<string, string> = {
  lead: 'this agent', stage: 'step', worker: 'works in parallel', critic: 'reviews', side: 'argues a side', specialist: 'called when needed',
};
const STATUS_TONE: Record<string, Tone> = { active: 'ok', draft: 'warn', disabled: 'neutral', missing: 'bad' };

/** Words under each column header, per pattern: what that column does in the run. */
function headers(pattern: Pattern, n: number, rounds: number): string[] {
  switch (pattern) {
    case 'sequential': return [...Array.from({ length: n - 1 }, (_, i) => `step ${i + 1}`), 'finishes'];
    case 'parallel': return ['at the same time', 'joins the results'];
    case 'critique': return ['drafts', ...Array.from({ length: n - 1 }, (_, i) => (i === 0 ? `reviews (up to ${rounds} revision${rounds === 1 ? '' : 's'})` : 'then reviews'))];
    case 'debate': return [`argue (${rounds} round${rounds === 1 ? '' : 's'})`, 'rules'];
    case 'coordinator': return ['chooses who to call', 'called in parallel', 'combines the answers'];
    default: return ['works alone'];
  }
}

/** The run drawn as columns, left to right: what is in one column runs together. The same picture in the builder, the review and the roster. */
export function OrchestrationGraph({ view, onOpen, className }: { view: Pick<AgentView, 'layout' | 'members' | 'pattern' | 'rounds' | 'name' | 'title' | 'skills' | 'tools'>; onOpen?: (name: string) => void; className?: string }) {
  const { layout, members, pattern, rounds } = view;
  const heads = headers(pattern, layout.length, rounds);
  const byId = new Map(members.map((m) => [m.id, m]));
  const chip = (c: LayoutCell, key: string) => {
    const m = byId.get(c.id);
    const lead = c.role === 'lead';
    const missing = !lead && (!m || !m.exists);
    const status = lead ? '' : m?.status ?? 'missing';
    const title = lead ? view.title || view.name : m?.title || c.id;
    const body = (
      <>
        <span className="flex flex-wrap items-center gap-1.5 text-sm font-medium">
          {title}
          {!lead && status && status !== 'active' && <Badge tone={STATUS_TONE[status] ?? 'neutral'}>{status}</Badge>}
        </span>
        <span className="text-xs text-muted">{lead ? ROLE_LABEL.lead : missing ? 'no such agent' : ROLE_LABEL[c.role] ?? c.role}</span>
        {lead && (
          <span className="mt-0.5 flex flex-wrap gap-1 text-xs text-muted">
            <span>{view.skills.length} skill{view.skills.length === 1 ? '' : 's'}</span>·<span>{view.tools.length} tool{view.tools.length === 1 ? '' : 's'}</span>
          </span>
        )}
        {!lead && m && m.has_members && <span className="text-xs text-warn-fg">has its own agents (not used here)</span>}
      </>
    );
    const cls = cn('flex min-w-36 flex-col rounded-lg border px-3 py-2 text-left', lead ? 'border-accent/60 bg-accent-subtle' : missing ? 'border-dashed border-bad/60 bg-bad-subtle' : 'border-line bg-panel-alt');
    return !lead && onOpen && m?.exists ? (
      <button key={key} type="button" aria-label={`Open agent ${c.id}`} onClick={() => onOpen(c.id)} className={cn(cls, 'cursor-pointer hover:border-accent/50')}>{body}</button>
    ) : <div key={key} className={cls} aria-label={lead ? 'This agent' : `Agent ${c.id}`}>{body}</div>;
  };
  return (
    <div className={cn('space-y-2', className)} aria-label="Run diagram">
      <div className="flex flex-wrap items-stretch gap-2" role="list">
        {layout.map((col, i) => (
          <div key={i} className="flex items-center gap-2" role="listitem">
            {i > 0 && <ArrowRight size={16} className="shrink-0 text-muted" aria-hidden />}
            <div className="flex flex-col gap-1.5">
              <span className="text-xs uppercase tracking-wide text-muted">{heads[i] ?? ''}</span>
              {col.map((c, j) => chip(c, `${i}-${j}-${c.id}`))}
            </div>
          </div>
        ))}
      </div>
      {pattern === 'critique' && layout.length > 1 && (
        <p className="flex items-center gap-1.5 text-xs text-muted"><Repeat size={13} aria-hidden /> A reviewer that says “needs revision” sends the draft back, at most {rounds} time{rounds === 1 ? '' : 's'}.</p>
      )}
    </div>
  );
}
