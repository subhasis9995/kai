import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useCards, useGradeCard, type StudyCard } from '@/api/studyHooks';
import { Button } from '@/components/ui/button';
import { Empty, ErrorState, Spinner } from '@/components/ui/states';

const GRADES = [
  { id: 'again', label: 'Again', hint: 'in 10 minutes' },
  { id: 'hard', label: 'Hard', hint: 'soon' },
  { id: 'good', label: 'Good', hint: 'later' },
  { id: 'easy', label: 'Easy', hint: 'much later' },
] as const;

/** Flashcards with spaced repetition: flip the card, say how it went, and the next review is scheduled. */
export function Cards({ courseId }: { courseId: string }) {
  const [all, setAll] = useState(false);
  const due = useCards(courseId, !all);
  const grade = useGradeCard();
  const [flipped, setFlipped] = useState(false);
  const [done, setDone] = useState<string[]>([]);
  const cards: StudyCard[] = (due.data?.cards ?? []).filter((c) => !done.includes(c.id));
  const cur = cards[0];
  useEffect(() => setFlipped(false), [cur?.id]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA')) return;
      if (e.key === ' ' || e.key === 'Enter') { if (!flipped && cur) { e.preventDefault(); setFlipped(true); } }
      else if (flipped && cur && '1234'.includes(e.key)) rate(GRADES[Number(e.key) - 1]!.id);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const rate = (g: (typeof GRADES)[number]['id']) => {
    if (!cur) return;
    grade.mutate({ id: cur.id, grade: g }, { onSuccess: () => setDone((d) => [...d, cur.id]) });
  };

  if (due.isLoading) return <Spinner label="Loading flashcards…" />;
  if (due.isError) return <ErrorState error={due.error} retry={() => void due.refetch()} />;
  if (!cur) {
    return (
      <Empty
        title={all ? 'No flashcards in this course yet.' : done.length ? `All done. You reviewed ${done.length} card${done.length === 1 ? '' : 's'}.` : 'Nothing is due right now.'}
        hint={all ? 'They are made after the lessons of a module are written.' : 'Cards come back when it is time to review them.'}
        action={!all ? <Button onClick={() => { setAll(true); setDone([]); }}>Practise all cards anyway</Button> : undefined}
      />
    );
  }
  const total = (due.data?.cards ?? []).length;
  const reviewed = done.length;
  return (
    <div className="mx-auto w-full max-w-xl space-y-4 p-4 sm:p-6" data-testid="cards">
      <div className="flex items-center justify-between gap-3 text-xs text-muted">
        <span className="tabular-nums">{cards.length} card{cards.length === 1 ? '' : 's'} left{all ? ' · practising all' : ' due'}</span>
        <div className="flex items-center gap-3">
          {total > 0 && (
            <div className="h-1.5 w-24 overflow-hidden rounded-full bg-fg/10" aria-label="Session progress">
              <div className="h-full rounded-full bg-ok transition-[width]" style={{ width: `${Math.round((reviewed / total) * 100)}%` }} />
            </div>
          )}
          <button type="button" onClick={() => { setAll(!all); setDone([]); }} className="cursor-pointer rounded-md border border-line bg-panel px-2 py-0.5 text-xs font-medium text-muted hover:border-accent/50 hover:text-fg">
            {all ? 'Due only' : 'All cards'}
          </button>
        </div>
      </div>
      <button type="button" onClick={() => setFlipped(true)} aria-label={flipped ? 'Answer' : 'Show the answer'} className="grid min-h-56 w-full cursor-pointer place-items-center rounded-2xl border border-line bg-panel p-8 text-center shadow-sm transition-all hover:border-accent/60 hover:shadow-md">
        <div className="max-w-md">
          <span className="inline-block rounded-full bg-fg/[0.06] px-2.5 py-0.5 text-xs font-medium uppercase tracking-wide text-muted">{flipped ? 'Answer' : 'Question'}</span>
          <div className="mt-3 whitespace-pre-wrap text-lg font-medium leading-relaxed text-fg">{flipped ? cur.back : cur.front}</div>
          {!flipped && <div className="mt-5 text-xs text-muted">Think of the answer, then click or press Space</div>}
        </div>
      </button>
      {flipped && (
        <div className="grid grid-cols-4 gap-2" role="group" aria-label="How did it go?">
          {GRADES.map((g, n) => (
            <Button key={g.id} variant={g.id === 'good' ? 'primary' : 'outline'} disabled={grade.isPending} onClick={() => rate(g.id)} className="h-auto flex-col py-2">
              <span>{g.label} <kbd className="ml-0.5 text-xs opacity-60">{n + 1}</kbd></span>
              <span className="text-xs font-normal opacity-70">{g.hint}</span>
            </Button>
          ))}
        </div>
      )}
      {grade.isError && <div role="alert" className="rounded-lg bg-bad/10 p-2 text-sm text-bad">{errorMessage(grade.error)}</div>}
    </div>
  );
}
