import { Lightbulb } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useIdeaAction, useIdeas, useRefreshIdeas, type Idea } from '@/api/autoHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

export function IdeaCard({ idea }: { idea: Idea }) {
  const act = useIdeaAction();
  const toast = useUi((s) => s.toast);
  const [edit, setEdit] = useState(false);
  const [prompt, setPrompt] = useState(idea.action.prompt ?? '');
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  return (
    <article className="flex flex-col gap-2 rounded-lg border border-line bg-bg/40 p-3" aria-label={`Idea ${idea.title}`}>
      <div className="flex flex-wrap items-center gap-2">
        <Lightbulb size={15} className="text-accent" />
        <b className="text-sm">{idea.title}</b>
        <Badge>{idea.kind}</Badge>
      </div>
      {idea.body && <p className="text-sm text-muted">{idea.body}</p>}
      {idea.evidence.length > 0 && (
        <figure className="space-y-2" aria-label="Why this idea">
          <figcaption className="text-xs font-medium text-muted">Why</figcaption>
          {idea.evidence.map((e, i) => (
            <blockquote key={i} className="border-l-2 border-accent/50 pl-3 text-sm italic leading-snug text-fg">
              “{e.quote}”
              <cite className="mt-0.5 block text-xs not-italic text-muted">
                — {e.from ? `${e.from}, ` : ''}
                {e.kind}
              </cite>
            </blockquote>
          ))}
        </figure>
      )}
      {edit && <Textarea aria-label="What the assistant should do" className="h-20" value={prompt} onChange={(e) => setPrompt(e.target.value)} />}
      <div className="mt-auto flex flex-wrap gap-2 pt-1">
        <Button size="sm" variant="primary" disabled={act.isPending} onClick={() => act.mutate({ id: idea.id, action: 'accept', prompt: edit ? prompt : undefined }, { onSuccess: (r) => toast({ title: 'Started', body: r.result, kind: 'info' }), onError: fail('Could not accept') })}>
          {edit ? 'Do it with my change' : 'Do it'}
        </Button>
        {!edit && (
          <Button size="sm" onClick={() => setEdit(true)}>
            Edit first
          </Button>
        )}
        <Button size="sm" variant="ghost" disabled={act.isPending} onClick={() => act.mutate({ id: idea.id, action: 'dismiss' }, { onError: fail('Could not dismiss') })}>
          Not now
        </Button>
      </div>
    </article>
  );
}

/** Rule-based suggestions (unanswered mail, overdue milestones, budgets, watches) on Today. Hidden when there are none. */
export function SuggestionsTile({ className }: { className?: string }) {
  const ideas = useIdeas();
  const refresh = useRefreshIdeas();
  const toast = useUi((s) => s.toast);
  const [all, setAll] = useState(false);
  const list = ideas.data?.ideas ?? [];
  if (!list.length) return null;
  const shown = all ? list : list.slice(0, 3);
  return (
    <section className={cn('mt-4 space-y-3 rounded-xl border border-line bg-panel p-4', className)} aria-label="Suggestions">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-base font-semibold tracking-tight">Suggestions</h2>
        <span className="text-xs text-muted">Each shows why. Nothing happens until you press “Do it”.</span>
        <Button size="sm" className="ml-auto" disabled={refresh.isPending} onClick={() => refresh.mutate(undefined, { onSuccess: (r) => toast({ title: r.new.length ? `${r.new.length} new suggestion${r.new.length > 1 ? 's' : ''}` : 'Nothing new right now', kind: 'info' }), onError: (e) => toast({ title: 'Could not refresh', body: errorMessage(e), kind: 'error' }) })}>
          Look again
        </Button>
      </div>
      <div className="grid items-stretch gap-3 [grid-template-columns:repeat(auto-fit,minmax(18rem,1fr))]">
        {shown.map((i) => (
          <IdeaCard key={i.id} idea={i} />
        ))}
      </div>
      {list.length > 3 && (
        <Button size="sm" variant="ghost" aria-expanded={all} onClick={() => setAll((v) => !v)}>
          {all ? 'Show fewer' : `Show all ${list.length}`}
        </Button>
      )}
    </section>
  );
}
