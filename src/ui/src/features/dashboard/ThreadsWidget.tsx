import { Link } from '@tanstack/react-router';
import { Layers } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { useAnswerAsk, useThreads, type ThreadItem } from '@/api/threadHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { useUi } from '@/store/ui';

const needsYou = (t: ThreadItem) => ['needs_you', 'blocked', 'locked'].includes(t.health);

/** Today: the questions waiting on the user (at most three) and the pursued threads that are moving. Hidden when there is nothing to say. */
export function ThreadsWidget() {
  const q = useThreads({ stage: 'pursued' });
  const answer = useAnswerAsk();
  const toast = useUi((s) => s.toast);
  const all = (q.data?.threads ?? []).filter((t) => t.state === 'open');
  const waiting = all.filter(needsYou).slice(0, 3);
  const moving = all.filter((t) => !needsYou(t)).slice(0, 4);
  if (waiting.length === 0 && moving.length === 0) return null;
  return (
    <div className="grid gap-3 md:grid-cols-2" aria-label="Threads">
      {waiting.length > 0 && (
        <section aria-label="Needs you" className="space-y-2 rounded-xl border border-warn/50 bg-warn/10 p-3">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold"><Layers size={14} /> Needs you</h2>
          {waiting.map((t) => (
            <div key={t.id} className="space-y-1 text-sm">
              <Link to="/threads/$ref" params={{ ref: t.ref }} className="font-medium no-underline hover:underline">{t.ref} {t.title}</Link>
              <div className="text-xs text-muted">{t.ask?.question ?? t.reason}</div>
              {t.ask && (
                <div className="flex flex-wrap gap-1.5">
                  {(t.ask.options.length ? t.ask.options : ['Yes', 'No']).map((o) => (
                    <Button key={o} size="sm" variant="outline" disabled={answer.isPending}
                      onClick={() => answer.mutate({ ref: t.ref, askId: t.ask!.id, answer: o }, { onError: (e) => toast({ title: 'Could not answer', body: errorMessage(e), kind: 'error' }) })}>{o}</Button>
                  ))}
                </div>
              )}
            </div>
          ))}
        </section>
      )}
      {moving.length > 0 && (
        <section aria-label="In motion" className="space-y-2 rounded-xl border border-line bg-panel p-3">
          <h2 className="flex items-center gap-1.5 text-sm font-semibold"><Layers size={14} /> In motion</h2>
          {moving.map((t) => (
            <Link key={t.id} to="/threads/$ref" params={{ ref: t.ref }} className="flex items-center gap-2 text-sm no-underline hover:underline">
              <span className="min-w-0 flex-1 truncate">{t.ref} {t.title}</span>
              {t.next && <span className="hidden truncate text-xs text-muted sm:inline">Next: {t.next}</span>}
              <Badge tone={t.health === 'moving' ? 'ok' : 'neutral'}>{t.health ? t.health.replace('_', ' ') : 'pursued'}</Badge>
            </Link>
          ))}
        </section>
      )}
    </div>
  );
}
