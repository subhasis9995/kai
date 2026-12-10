import { Link, useNavigate } from '@tanstack/react-router';
import { Sparkles } from 'lucide-react';
import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useRuntime } from '@/api/hooks';
import { isActiveCourse, useStartCourse, useStudyCourse, type StudyLevel, type StudyMode } from '@/api/studyHooks';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { StudyCourseCard } from './StudyCourseCard';

const MODES: { id: StudyMode | ''; label: string; hint: string }[] = [
  { id: '', label: 'Let Kai decide', hint: 'It picks the style from the topic' },
  { id: 'technical', label: 'Technical', hint: 'Concepts, diagrams, code, exercises' },
  { id: 'general', label: 'Plain-language', hint: 'Stories, key ideas, timelines, cases' },
  { id: 'exam', label: 'Exam or interview', hint: 'Summaries, worked examples, practice' },
];
const LEVELS: { id: StudyLevel | ''; label: string }[] = [
  { id: '', label: 'Any' },
  { id: 'beginner', label: 'Beginner' },
  { id: 'intermediate', label: 'Intermediate' },
  { id: 'advanced', label: 'Advanced' },
];

function Chips<T extends string>({
  value,
  onChange,
  options,
  label,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { id: T; label: string; hint?: string }[];
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="flex flex-wrap gap-1.5">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          role="radio"
          aria-checked={value === o.id}
          title={o.hint}
          onClick={() => onChange(o.id)}
          className={cn(
            'cursor-pointer rounded-full border px-3 py-1 text-xs font-medium transition-colors',
            value === o.id ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:border-accent/60 hover:text-fg',
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** "What do you want to study?" — the topic, an optional style and level, then the course starts (or asks one question first). */
export function NewCourse() {
  const start = useStartCourse();
  const nav = useNavigate();
  const [topic, setTopic] = useState('');
  const [mode, setMode] = useState<StudyMode | ''>('');
  const [level, setLevel] = useState<StudyLevel | ''>('');
  const runtime = useRuntime();
  const [pending, setPending] = useState<string | null>(null);
  const [note, setNote] = useState('');
  const watched = useStudyCourse(pending ?? undefined);

  useEffect(() => {
    if (pending && watched.data && isActiveCourse(watched.data.status)) void nav({ to: '/study/$courseId', params: { courseId: pending } });
  }, [pending, watched.data, nav]);

  const submit = () => {
    const text = topic.trim();
    if (!text) return;
    setNote('');
    start.mutate(
      { text, mode, level },
      {
        onSuccess: (r) => {
          if (r.outcome === 'declined') return setNote(r.message ?? 'That looks like a quick question. Ask it in the chat.');
          if (!r.id) return;
          if (r.outcome === 'started' || r.outcome === 'existing') void nav({ to: '/study/$courseId', params: { courseId: r.id } });
          else setPending(r.id);
        },
      },
    );
  };

  return (
    <Card className="space-y-3" aria-label="Start a new course">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <div>
          <label htmlFor="study-topic" className="mb-1 flex items-center gap-1.5 text-sm font-semibold">
            <Sparkles size={15} className="text-accent" /> What do you want to study?
          </label>
          <div className="flex flex-col gap-2 sm:flex-row">
            <Input
              id="study-topic"
              value={topic}
              onChange={(e) => setTopic(e.target.value)}
              placeholder="e.g. Docker networking, the French Revolution, linear algebra"
              maxLength={300}
            />
            <Button type="submit" variant="primary" className="shrink-0" disabled={start.isPending || !topic.trim()}>
              {start.isPending ? 'Starting…' : 'Create course'}
            </Button>
          </div>
        </div>
        <p className="text-xs text-muted">
          Written by: <b>{runtime.data?.modes.find((m) => m.id === runtime.data?.mode)?.label ?? '…'}</b> · change it once for the whole app in{' '}
          <Link to="/settings/models" className="text-accent underline underline-offset-2">
            Settings &gt; Models
          </Link>
          .
        </p>
        <details className="text-sm">
          <summary className="cursor-pointer text-xs text-muted hover:text-fg">Style and level (optional)</summary>
          <div className="mt-2 space-y-2">
            <Chips label="Teaching style" value={mode} onChange={setMode} options={MODES} />
            <Chips label="Level" value={level} onChange={setLevel} options={LEVELS} />
          </div>
        </details>
      </form>
      {start.isError && (
        <div role="alert" className="rounded-lg bg-bad/10 p-2 text-sm text-bad">
          {errorMessage(start.error)}
        </div>
      )}
      {note && (
        <div role="status" className="rounded-lg bg-warn/10 p-2 text-sm">
          {note}
        </div>
      )}
      {pending && <StudyCourseCard id={pending} />}
    </Card>
  );
}
