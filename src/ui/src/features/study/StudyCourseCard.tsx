import { Link } from '@tanstack/react-router';
import { BookOpen } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useAnswerCourse, useCourseAction, useStudyCourse, type StudyCourse } from '@/api/studyHooks';
import type { WorkItem } from '@/api/schema';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useJobTokens } from '@/components/TokenBadge';
import { ProgressView } from '@/features/work/WorkCard';

const STATUS: Record<StudyCourse['status'], WorkItem['status']> = {
  scoping: 'running', researching: 'running', outlining: 'running', writing: 'running', practice: 'running',
  waiting: 'waiting', done: 'done', failed: 'failed', cancelled: 'cancelled', interrupted: 'failed',
};
const MODULE_STATE: Record<string, string> = { todo: 'todo', writing: 'running', ready: 'done', failed: 'failed' };

type Opt = { label: string; value: string } | string;
const optLabel = (o: Opt) => (typeof o === 'string' ? o : o.label);
const optValue = (o: Opt) => (typeof o === 'string' ? o : o.value);

/** The chat card for a study course (message meta `study_course`): live progress while it is written, a question when it waits on you, an Open button when it is ready. */
export function StudyCourseCard({ id }: { id: string }) {
  const q = useStudyCourse(id);
  const act = useCourseAction(id);
  const answer = useAnswerCourse(id);
  const [typed, setTyped] = useState('');
  const c = q.data;
  const tokens = useJobTokens(id).data;
  if (!c) return <div className="mt-1 text-xs text-muted">{q.isError ? 'This course is no longer available.' : 'Loading the course…'}</div>;

  const asking = c.status === 'waiting' ? c.flags.ask : undefined;
  const question = (c.flags['questions'] as { id: string; prompt?: string; options?: Opt[]; items?: string[] }[] | undefined)?.[0];
  const options: Opt[] = question?.options ?? question?.items ?? [];

  if (asking) {
    return (
      <div className="mt-1 w-full max-w-xl rounded-xl border border-line bg-panel p-3 shadow-xs" data-testid="study-ask">
        <div className="flex items-center gap-2 font-semibold"><BookOpen size={15} className="text-accent" /> {c.subject === '?' ? 'New course' : c.title}</div>
        {asking === 'confirm' ? (
          <>
            <p className="mt-2 text-sm">A full course will use the model for research and every lesson, roughly <b>${(c.flags.estimate ?? c.est_cost).toFixed(2)}</b>.</p>
            <div className="mt-2 flex gap-2">
              <Button size="sm" variant="primary" disabled={answer.isPending} onClick={() => answer.mutate('yes')}>Start the course</Button>
              <Button size="sm" disabled={answer.isPending} onClick={() => answer.mutate('no')}>Cancel</Button>
            </div>
          </>
        ) : asking === 'subject' ? (
          <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (typed.trim()) answer.mutate(typed.trim()); }}>
            <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="What would you like to study?" aria-label="What would you like to study?" />
            <Button size="sm" variant="primary" type="submit" disabled={answer.isPending || !typed.trim()}>Go</Button>
          </form>
        ) : (
          <>
            <p className="mt-2 text-sm">{question?.prompt ?? 'How should I teach it?'}</p>
            <div className="mt-2 flex flex-wrap gap-2">
              {options.map((o) => (
                <Button key={optValue(o)} size="sm" disabled={answer.isPending} onClick={() => answer.mutate(optValue(o))}>{optLabel(o)}</Button>
              ))}
            </div>
          </>
        )}
        {answer.isError && <div className="mt-2 rounded-lg bg-bad/10 p-2 text-xs text-bad">{errorMessage(answer.error)}</div>}
      </div>
    );
  }

  const modules = c.modules ?? [];
  const status = STATUS[c.status];
  const total = c.lesson_count;
  return (
    <div className="w-full max-w-xl" data-testid={`study-card-${id}`}>
      <ProgressView
        title={`Course: ${c.title}`}
        tokens={tokens}
        status={status}
        step={c.step}
        progress={c.progress}
        started={c.created}
        finished={c.finished}
        {...(modules.length ? { plan: modules.map((m) => m.title), planStatus: Object.fromEntries(modules.map((m) => [m.title, MODULE_STATE[m.status] ?? 'todo'])) } : {})}
        error={c.error ?? (act.isError ? errorMessage(act.error) : null)}
        {...(status === 'running' ? { onCancel: () => act.mutate('cancel'), cancelling: act.isPending } : {})}
      />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {c.ready_count > 0 && (
          <Link to="/study/$courseId" params={{ courseId: id }} className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-accent px-3.5 text-sm font-medium text-accent-fg no-underline hover:brightness-110">
            <BookOpen size={15} /> {c.status === 'done' ? 'Open course' : `Start reading (${c.ready_count} of ${total || '…'} ready)`}
          </Link>
        )}
        {(c.status === 'interrupted' || c.status === 'failed') && c.ready_count > 0 && (
          <Button size="sm" disabled={act.isPending} onClick={() => act.mutate('resume')}>Continue writing</Button>
        )}
        {c.partial ? <span className="text-xs text-warn">Stopped at the spending limit, so some lessons are missing.</span> : null}
      </div>
    </div>
  );
}
