import { CheckCircle2, XCircle } from 'lucide-react';
import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useQuiz, useSubmitQuiz, type StudyCourse } from '@/api/studyHooks';
import { Button } from '@/components/ui/button';
import { Empty, ErrorState, Spinner } from '@/components/ui/states';
import { Markdown } from '@/lib/markdown';
import { cn } from '@/lib/cn';

const lessonName = (course: StudyCourse, id: string | null) => course.modules.flatMap((m) => m.lessons).find((l) => l.id === id)?.title ?? '';

/** One question at a time; the answers are checked together at the end, and each wrong one points back to the lesson to re-read. */
export function Quiz({ course, lesson, onOpenLesson }: { course: StudyCourse; lesson?: string | undefined; onOpenLesson: (lessonId: string) => void }) {
  const q = useQuiz(course.id, lesson);
  const submit = useSubmitQuiz(course.id);
  const [i, setI] = useState(0);
  const [picked, setPicked] = useState<Record<string, number>>({});
  useEffect(() => { setI(0); setPicked({}); submit.reset(); }, [lesson, course.id]);   // eslint-disable-line react-hooks/exhaustive-deps

  if (q.isLoading) return <Spinner label="Loading the quiz…" />;
  if (q.isError) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const qs = q.data?.questions ?? [];
  if (!qs.length) return <Empty title="No quiz questions yet." hint={lesson ? 'In the chat, say “quiz me on this lesson” and I will make some.' : 'Questions are made after the lessons of a module are written.'} />;

  const res = submit.data;
  if (res) {
    const byId = new Map(res.results.map((r) => [r.id, r]));
    return (
      <div className="mx-auto w-full max-w-2xl space-y-4 p-4" data-testid="quiz-result">
        <div className="rounded-xl border border-line bg-panel p-4 text-center">
          <div className="text-3xl font-bold tabular-nums">{res.correct} / {res.total}</div>
          <div className="text-sm text-muted">{res.score >= 0.8 ? 'Strong. You have this.' : res.score >= 0.5 ? 'Good start. Look at the ones you missed.' : 'Worth re-reading the lessons linked below.'}</div>
        </div>
        {qs.map((x, n) => {
          const r = byId.get(x.id);
          return (
            <section key={x.id} className="rounded-xl border border-line bg-panel p-3.5" aria-label={`Question ${n + 1}`}>
              <div className="flex items-start gap-2">
                {r?.correct ? <CheckCircle2 size={17} className="mt-0.5 shrink-0 text-ok" aria-label="correct" /> : <XCircle size={17} className="mt-0.5 shrink-0 text-bad" aria-label="wrong" />}
                <div className="text-sm font-medium">{x.question}</div>
              </div>
              <ul className="mt-2 space-y-1 text-sm">
                {x.options.map((o, k) => (
                  <li key={k} className={cn('rounded-md px-2.5 py-1', k === r?.answer ? 'bg-ok/10 text-ok' : k === picked[x.id] ? 'bg-bad/10 text-bad' : 'text-muted')}>{o}{k === r?.answer ? '  ✓' : k === picked[x.id] ? '  (your answer)' : ''}</li>
                ))}
              </ul>
              {r && <div className="mt-2 text-sm"><Markdown>{r.why}</Markdown></div>}
              {r && !r.correct && x.lesson && (
                <button type="button" onClick={() => onOpenLesson(x.lesson!)} className="mt-1 cursor-pointer text-xs text-accent hover:underline">Re-read: {lessonName(course, x.lesson)}</button>
              )}
            </section>
          );
        })}
        <Button variant="primary" onClick={() => { setI(0); setPicked({}); submit.reset(); }}>Try again</Button>
      </div>
    );
  }

  const cur = qs[i]!;
  const last = i === qs.length - 1;
  return (
    <div className="mx-auto w-full max-w-2xl space-y-4 p-4 sm:p-6" data-testid="quiz">
      <div className="flex items-center justify-between gap-3 text-xs text-muted">
        <span className="truncate">Question {i + 1} of {qs.length}{cur.lesson ? ` · ${lessonName(course, cur.lesson)}` : ''}</span>
        <div className="h-1.5 w-32 shrink-0 overflow-hidden rounded-full bg-fg/10" role="progressbar" aria-valuemin={0} aria-valuemax={qs.length} aria-valuenow={i + 1}><div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${((i + 1) / qs.length) * 100}%` }} /></div>
      </div>
      <div className="space-y-4 rounded-2xl border border-line bg-panel p-5 shadow-xs sm:p-6">
        <h2 className="text-lg font-semibold leading-snug text-fg">{cur.question}</h2>
        <div role="radiogroup" aria-label="Answers" className="space-y-2">
          {cur.options.map((o, k) => {
            const selected = picked[cur.id] === k;
            return (
              <button key={k} type="button" role="radio" aria-checked={selected} onClick={() => setPicked((p) => ({ ...p, [cur.id]: k }))}
                className={cn('flex w-full cursor-pointer items-start gap-3 rounded-xl border px-3.5 py-3 text-left text-sm transition-colors', selected ? 'border-accent bg-accent/10 text-fg' : 'border-line bg-bg/40 hover:border-accent/60 hover:bg-panel')}>
                <span aria-hidden="true" className={cn('mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-md border text-xs font-semibold', selected ? 'border-accent bg-accent text-accent-fg' : 'border-line bg-panel text-muted')}>
                  {String.fromCharCode(65 + k)}
                </span>
                <span className="min-w-0 flex-1 leading-relaxed">{o}</span>
              </button>
            );
          })}
        </div>
        {submit.isError && <div role="alert" className="rounded-lg bg-bad/10 p-2 text-sm text-bad">{errorMessage(submit.error)}</div>}
        <div className="flex items-center justify-between gap-2 pt-2">
          <Button onClick={() => setI(i - 1)} disabled={i === 0}>Back</Button>
          {last ? (
            <Button variant="primary" disabled={submit.isPending || picked[cur.id] === undefined} onClick={() => submit.mutate(picked)}>See my score</Button>
          ) : (
            <Button variant="primary" disabled={picked[cur.id] === undefined} onClick={() => setI(i + 1)}>Next</Button>
          )}
        </div>
      </div>
    </div>
  );
}
