import { Newspaper, RefreshCw, Sparkles, Star } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useCards, useJobs, useRunJob } from '@/api/hooks';
import { errorMessage } from '@/api/client';
import { Button } from '@/components/ui/button';
import { ErrorState, Spinner } from '@/components/ui/states';
import { ActiveRunsWidget } from '@/features/dashboard/ActiveRunsWidget';
import { AgendaWidget } from '@/features/dashboard/AgendaWidget';
import { ThreadsWidget } from '@/features/dashboard/ThreadsWidget';
import { StudyWidget } from '@/features/dashboard/StudyWidget';
import { TodoWidget } from '@/features/dashboard/TodoWidget';
import { GreetingTile, NewsBoard } from '@/features/cards/NewsBoard';
import { SuggestionsTile } from '@/features/ideas/IdeaCard';
import { cn } from '@/lib/cn';
import { prettyDay, todayIso } from '@/lib/format';
import { useUi } from '@/store/ui';

/** Today: a one-screen bento board. Day tile (greeting, agenda, to-do) beside Good news, then India, Tech, AI, AI labs,
 * Ideas, For you - each a fixed-height tile with every headline visible. Running jobs show as a thin strip only when present;
 * rule-based suggestions (mail, goals, budgets, watches) sit below the board only when there are some. */
export function Today() {
  const day = todayIso();
  const cards = useCards({ day });
  const jobs = useJobs();
  const run = useRunJob();
  const toast = useUi((s) => s.toast);
  const [starred, setStarred] = useState(false);

  const visible = (jobs.data?.jobs ?? []).filter((j) => j.name !== 'style_profile');
  const anyRunning = visible.some((j) => j.running);
  const failed = visible.filter((j) => j.last_status === 'fail');
  const jobInfo = visible.map((j) => `${j.name.replace('_', ' ')}: ${j.running ? 'running…' : j.last_run_day ? `last ${j.last_run_day}${j.last_status === 'fail' ? ` (failed ${j.last_error})` : ''}` : 'not run yet'} · daily ${j.at}`).join('\n');
  const shown = useMemo(() => {
    const all = cards.data?.cards ?? [];
    return starred ? all.filter((c) => c.starred) : all;
  }, [cards.data, starred]);

  const start = (name: string) => run.mutate(name, { onError: (e) => toast({ title: 'Could not start', body: errorMessage(e), kind: 'error' }) });
  return (
    <div className="flex min-h-full flex-col gap-3 p-3 md:p-4">
      <div className="flex shrink-0 flex-wrap items-center gap-2.5">
        <div className="flex min-w-[12rem] flex-1 items-baseline gap-2.5">
          <h1 className="text-xl font-bold tracking-tight text-fg">
            Today
          </h1>
          <span className="text-sm font-medium text-muted">· {prettyDay(day)}</span>
        </div>
        <span
          className={cn(
            'hidden items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium sm:inline-flex',
            failed.length
              ? 'border-bad/30 bg-bad/10 text-bad'
              : anyRunning
                ? 'border-accent/30 bg-accent/10 text-accent'
                : 'border-transparent text-muted',
          )}
          title={jobInfo}
          aria-live="polite"
        >
          {anyRunning && <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-accent" aria-hidden />}
          {anyRunning ? 'Updating…' : failed.length ? `${failed.map((j) => j.name.replace('_', ' ')).join(', ')} failed` : ''}
        </span>
        <Button size="sm" variant={starred ? 'primary' : 'outline'} aria-pressed={starred} onClick={() => setStarred((v) => !v)}>
          <Star size={13} fill={starred ? 'currentColor' : 'none'} /> Starred
        </Button>
        <Button size="sm" disabled={anyRunning} title={jobInfo} onClick={() => start('ai_research')}>
          <Sparkles size={13} className="text-accent" /> AI news
        </Button>
        <Button size="sm" variant="primary" disabled={anyRunning} title={jobInfo} onClick={() => start('morning_brief')}>
          <RefreshCw size={13} className={anyRunning ? 'animate-spin' : ''} /> Refresh brief
        </Button>
      </div>
      <ActiveRunsWidget />
      <ThreadsWidget />
      {cards.isLoading ? (
        <Spinner />
      ) : cards.error ? (
        <ErrorState error={cards.error} retry={() => void cards.refetch()} />
      ) : (
        <NewsBoard
          cards={shown}
          empty={starred ? 'Nothing starred today.' : 'No cards yet today. Press "Refresh brief" to build your morning brief.'}
          lead={(greeting) => (
            <GreetingTile cards={greeting}>
              {greeting.length === 0 && (
                <p className="flex items-center gap-1.5 text-xs text-muted">
                  <Newspaper size={13} /> Your day at a glance
                </p>
              )}
              <AgendaWidget />
              <TodoWidget />
              <StudyWidget />
            </GreetingTile>
          )}
        />
      )}
      <SuggestionsTile />
    </div>
  );
}
