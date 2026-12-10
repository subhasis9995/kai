import { Link } from '@tanstack/react-router';
import { AlertTriangle, CheckCircle2, Circle, Clock, Download, Layers, ListChecks, Loader2, Play, RotateCcw, Square } from 'lucide-react';
import { exportUrl, isActiveCourse, useCourseAction, useRetryLesson, useWeakLessons, type StudyCourse, type StudyLessonRow } from '@/api/studyHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { JobTokenBadge } from '@/components/TokenBadge';
import { cn } from '@/lib/cn';

function LessonIcon({ l }: { l: StudyLessonRow }) {
  if (l.done) return <CheckCircle2 size={15} className="shrink-0 text-ok" aria-label="finished" />;
  if (l.status === 'writing') return <Loader2 size={15} className="shrink-0 animate-spin text-accent" aria-label="being written" />;
  if (l.status === 'failed') return <AlertTriangle size={15} className="shrink-0 text-bad" aria-label="could not be written" />;
  if (l.status === 'todo') return <Clock size={15} className="shrink-0 text-muted/70" aria-label="waiting to be written" />;
  return <Circle size={15} className="shrink-0 text-accent" aria-label="ready to read" />;
}

const hint = (l: StudyLessonRow) => (l.status === 'writing' ? 'Writing now…' : l.status === 'todo' ? 'Queued' : l.status === 'failed' ? 'Could not be written' : l.time_min ? `${l.time_min} min` : '');

export function CourseRail({ course, activeLesson, onSelect, view = 'read', className }: { course: StudyCourse; activeLesson: string | undefined; onSelect: (lessonId: string) => void; view?: 'read' | 'quiz' | 'cards'; className?: string }) {
  const retry = useRetryLesson(course.id);
  const act = useCourseAction(course.id);
  const weak = useWeakLessons(course.id);
  const writing = isActiveCourse(course.status);
  const done = course.modules.flatMap((m) => m.lessons).filter((l) => l.done).length;
  return (
    <nav aria-label="Lessons" className={cn('flex min-h-0 flex-col gap-3 overflow-y-auto pr-1 text-sm', className)}>
      <div>
        <h2 className="text-[15px] font-semibold leading-tight">{course.title}</h2>
        <JobTokenBadge id={course.id} />
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted">
          <Badge>{course.level}</Badge>
          <Badge>{course.mode === 'technical' ? 'technical' : course.mode === 'exam' ? 'exam prep' : 'overview'}</Badge>
          <span>{done}/{course.lesson_count} finished</span>
        </div>
        <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-fg/10" role="progressbar" aria-label="Course progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={course.lesson_count ? Math.round((done / course.lesson_count) * 100) : 0}>
          <div className="h-full rounded-full bg-ok transition-[width]" style={{ width: `${course.lesson_count ? (done / course.lesson_count) * 100 : 0}%` }} />
        </div>
      </div>

      {writing && (
        <div className="rounded-lg border border-accent/30 bg-accent/[0.06] p-2.5 text-xs" role="status" data-testid="writing-banner">
          <div className="flex items-center gap-1.5 font-medium"><Loader2 size={13} className="animate-spin text-accent" /> {course.step || 'Working on the course'}</div>
          <div className="mt-1 text-muted">{course.ready_count} of {course.lesson_count || '…'} lessons written. You can read the ready ones now.</div>
          <Button size="sm" variant="danger" className="mt-2" disabled={act.isPending} onClick={() => act.mutate('cancel')}><Square size={12} /> Cancel</Button>
        </div>
      )}
      {!writing && (course.status === 'interrupted' || course.status === 'failed' || course.status === 'cancelled') && (
        <div className="rounded-lg border border-warn/30 bg-warn/[0.07] p-2.5 text-xs">
          <div>{course.error ?? (course.status === 'cancelled' ? 'Stopped before it finished.' : 'Stopped before it finished.')}</div>
          <Button size="sm" className="mt-2" disabled={act.isPending} onClick={() => act.mutate('resume')}><Play size={12} /> Continue writing</Button>
        </div>
      )}
      {course.partial ? <div className="rounded-lg border border-warn/30 bg-warn/[0.07] p-2.5 text-xs">Stopped at the spending limit, so some lessons are missing. Raise the study budget in Settings to finish.</div> : null}

      {course.modules.map((m, mi) => (
        <section key={m.id} aria-label={`Module ${mi + 1}: ${m.title}`}>
          <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Module {mi + 1} · {m.title}</h3>
          <ul className="space-y-0.5">
            {m.lessons.map((l, li) => {
              const active = view === 'read' && l.id === activeLesson;
              const readable = l.status === 'ready' || l.status === 'writing' || l.status === 'todo';
              return (
                <li key={l.id}>
                  <div className={cn('flex items-start gap-2 rounded-lg px-2 py-1.5', active ? 'bg-accent/10 ring-1 ring-accent/30' : 'hover:bg-fg/[0.04]')}>
                    <LessonIcon l={l} />
                    <button type="button" onClick={() => onSelect(l.id)} disabled={!readable} aria-current={active ? 'true' : undefined} className="min-w-0 flex-1 cursor-pointer text-left disabled:cursor-default">
                      <span className={cn('block leading-snug', active && 'font-medium')}>{mi + 1}.{li + 1} {l.title}</span>
                      {hint(l) && <span className="block text-xs text-muted">{hint(l)}</span>}
                    </button>
                    {l.status === 'failed' && (
                      <Button size="sm" variant="ghost" disabled={retry.isPending} onClick={() => retry.mutate(l.id)} aria-label={`Write ${l.title} again`}><RotateCcw size={12} /></Button>
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ))}

      <section aria-label="Practice" className="border-t border-line pt-3">
        <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted">Practice</h3>
        <Link to="/study/$courseId/quiz" params={{ courseId: course.id }} className={cn('flex items-center gap-2 rounded-lg px-2 py-1.5 no-underline hover:bg-fg/[0.04]', view === 'quiz' ? 'bg-accent/10 text-fg' : 'text-fg')}>
          <ListChecks size={15} className="text-accent" /> Quiz
        </Link>
        <Link to="/study/$courseId/cards" params={{ courseId: course.id }} className={cn('flex items-center gap-2 rounded-lg px-2 py-1.5 no-underline hover:bg-fg/[0.04]', view === 'cards' ? 'bg-accent/10 text-fg' : 'text-fg')}>
          <Layers size={15} className="text-accent" /> Flashcards
        </Link>
        {weak.data?.lessons.length ? (
          <div className="mt-2 rounded-lg bg-warn/[0.07] p-2 text-xs" data-testid="weak-spots">
            <div className="font-medium">Worth another look</div>
            <ul className="mt-1 space-y-1">
              {weak.data.lessons.map((w) => (
                <li key={w.lesson}><button type="button" className="cursor-pointer text-left text-accent hover:underline" onClick={() => onSelect(w.lesson)}>{w.title}</button> <span className="text-muted">{Math.round(w.mastery * 100)}%</span></li>
              ))}
            </ul>
          </div>
        ) : null}
      </section>

      <section aria-label="Export" className="flex flex-wrap gap-2 border-t border-line pt-3 text-xs">
        <a className="inline-flex items-center gap-1 text-accent no-underline hover:underline" href={exportUrl(course.id, 'md')}><Download size={12} /> Markdown</a>
        <Link to="/study/$courseId/print" params={{ courseId: course.id }} className="inline-flex items-center gap-1 text-accent no-underline hover:underline" target="_blank"><Download size={12} /> Print / PDF</Link>
      </section>
    </nav>
  );
}
