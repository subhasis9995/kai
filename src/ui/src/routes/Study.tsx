import { Link, useNavigate } from '@tanstack/react-router';
import { Archive, ArchiveRestore, BookOpen, Copy, GraduationCap, Layers, Pencil, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { isActiveCourse, useArchiveCourse, useDeleteCourse, useDueCards, useRenameCourse, useStartCourse, useStudyCourses, type StudyCourse, type StudyLevel } from '@/api/studyHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Menu } from '@/components/ui/menu';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { NewCourse } from '@/features/study/NewCourse';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

const COVERS = ['bg-cat-1', 'bg-cat-2', 'bg-cat-3', 'bg-cat-4', 'bg-cat-5', 'bg-cat-6', 'bg-cat-7', 'bg-cat-8'];
/** A stable cover colour per subject, from the shared category palette. */
export function coverOf(subject: string): string {
  let h = 0;
  for (const ch of subject.toLowerCase()) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return COVERS[h % COVERS.length]!;
}

const TONE: Record<StudyCourse['status'], Tone> = { scoping: 'accent', researching: 'accent', outlining: 'accent', writing: 'accent', practice: 'accent', waiting: 'warn', done: 'ok', failed: 'bad', cancelled: 'neutral', interrupted: 'warn' };
const LABEL: Record<StudyCourse['status'], string> = { scoping: 'Starting', researching: 'Researching', outlining: 'Planning', writing: 'Writing', practice: 'Making the quiz', waiting: 'Needs you', done: 'Ready', failed: 'Failed', cancelled: 'Cancelled', interrupted: 'Paused' };

function CourseTile({ c }: { c: StudyCourse }) {
  const del = useDeleteCourse();
  const archive = useArchiveCourse();
  const again = useStartCourse();
  const nav = useNavigate();
  const rename = useRenameCourse(c.id);
  const toast = useUi((s) => s.toast);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(c.title);
  const [confirm, setConfirm] = useState(false);
  const [level, setLevel] = useState<StudyLevel | null>(null);
  const archived = !!c.flags['archived'];
  const total = c.lesson_count || 0;
  const done = c.done_count ?? 0;
  const pct = c.status === 'done' || !isActiveCourse(c.status) ? (total ? done / total : 0) : c.progress;
  const active = isActiveCourse(c.status);
  const fail = (t: string) => (er: unknown) => toast({ title: t, body: errorMessage(er), kind: 'error' });
  return (
    <article className="group flex flex-col overflow-hidden rounded-xl border border-line bg-panel shadow-xs transition-all hover:border-accent/40 hover:shadow-sm" aria-label={`Course ${c.title}`}>
      <Link to="/study/$courseId" params={{ courseId: c.id }} className={cn('relative flex h-16 items-end justify-between px-4 pb-2 text-white no-underline', coverOf(c.subject || c.title))} aria-hidden tabIndex={-1}>
        <BookOpen size={22} className="opacity-90 transition-transform group-hover:scale-105" />
        <span className="rounded-full bg-black/25 px-2.5 py-0.5 text-xs font-medium capitalize backdrop-blur-xs">{c.level}</span>
      </Link>
      <div className="flex flex-1 flex-col gap-2.5 p-4">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <h2 className="truncate text-base font-semibold tracking-tight text-fg" title={c.title}>{c.title}</h2>
          <div className="mt-0.5 truncate text-xs text-muted">{c.subject !== c.title ? c.subject : c.topic}</div>
        </div>
        <Badge tone={TONE[c.status]}>{LABEL[c.status]}</Badge>
        <Menu
          label={`Course actions for ${c.title}`}
          className="-mr-2 -mt-1"
          items={[
            { label: 'Rename', icon: <Pencil size={14} />, onSelect: () => { setName(c.title); setEditing(true); } },
            { label: 'Another version at a different level', icon: <Copy size={14} />, onSelect: () => setLevel(c.level === 'beginner' ? 'intermediate' : 'beginner') },
            {
              label: archived ? 'Restore' : 'Archive',
              icon: archived ? <ArchiveRestore size={14} /> : <Archive size={14} />,
              disabled: active,
              onSelect: () => archive.mutate({ id: c.id, archived: !archived }, { onError: fail('Could not archive') }),
            },
            { label: active ? 'Delete (cancel the course first)' : 'Delete', icon: <Trash2 size={14} />, danger: true, disabled: active, onSelect: () => setConfirm(true) },
          ]}
        />
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted">
        <Badge>{c.mode === 'exam' ? 'exam prep' : c.mode === 'general' ? 'overview' : 'technical'}</Badge>
        <span className="tabular-nums">{c.ready_count}/{total || '…'} lessons{total ? ` · ${done} finished` : ''}</span>
        {total > 0 && <span className="ml-auto tabular-nums font-medium text-fg/80">{Math.round(pct * 100)}%</span>}
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-fg/10" role="progressbar" aria-label={`${c.title} progress`} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(pct * 100)}>
        <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${Math.round(pct * 100)}%` }} />
      </div>
      {c.status === 'writing' || c.status === 'researching' || c.status === 'outlining' ? <div className="text-xs text-muted">{c.step}</div> : null}
      <div className="mt-auto flex items-center gap-2 pt-1">
        <Link to="/study/$courseId" params={{ courseId: c.id }} className={buttonClass('primary', 'md', 'no-underline')}>
          <BookOpen size={15} /> {done ? 'Continue' : c.ready_count ? 'Start reading' : 'Open'}
        </Link>
      </div>
      </div>
      <Dialog open={editing} onOpenChange={setEditing} title="Rename course">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); rename.mutate(name, { onSuccess: () => setEditing(false), onError: (er) => toast({ title: 'Could not rename', body: errorMessage(er), kind: 'error' }) }); }}>
          <Input value={name} onChange={(e) => setName(e.target.value)} aria-label="Course name" maxLength={140} />
          <Button type="submit" variant="primary" disabled={name.trim().length < 2 || rename.isPending}>Save</Button>
        </form>
      </Dialog>
      <Dialog open={level !== null} onOpenChange={(o) => !o && setLevel(null)} title="Another version of this course" description={`A new course on ${c.subject}, written for a different level. This one stays as it is.`}>
        <div className="space-y-3">
          <div role="radiogroup" aria-label="Level" className="flex gap-2">
            {(['beginner', 'intermediate', 'advanced'] as StudyLevel[]).map((l) => (
              <button key={l} type="button" role="radio" aria-checked={level === l} onClick={() => setLevel(l)} className={`cursor-pointer rounded-full border px-3 py-1 text-xs font-medium focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${level === l ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted'}`}>{l}</button>
            ))}
          </div>
          <div className="flex justify-end">
            <Button variant="primary" disabled={!level || level === c.level || again.isPending}
              onClick={() => again.mutate({ text: c.subject, mode: c.mode, level: level! }, { onSuccess: (r) => { setLevel(null); if (r.id) void nav({ to: '/study/$courseId', params: { courseId: r.id } }); }, onError: (er) => toast({ title: 'Could not start', body: errorMessage(er), kind: 'error' }) })}>
              Start the new course
            </Button>
          </div>
        </div>
      </Dialog>
      <Dialog open={confirm} onOpenChange={setConfirm} title="Delete this course?" description="Its lessons, quiz, flashcards and progress are removed. This cannot be undone.">
        <div className="flex justify-end gap-2">
          <Button onClick={() => setConfirm(false)}>Keep it</Button>
          <Button variant="danger" disabled={del.isPending} onClick={() => del.mutate(c.id, { onSuccess: () => setConfirm(false), onError: (er) => toast({ title: 'Could not delete', body: errorMessage(er), kind: 'error' }) })}>Delete</Button>
        </div>
      </Dialog>
    </article>
  );
}

export function StudyPage() {
  const q = useStudyCourses();
  const due = useDueCards();
  const [showArchived, setShowArchived] = useState(false);
  if (q.isLoading)
    return (
      <Page title="Study" width="read">
        <Skeleton variant="tile" count={3} label="Loading your courses…" className="sm:grid-cols-2 lg:grid-cols-2" />
      </Page>
    );
  if (q.isError) {
    const old = (q.error as { status?: number } | null)?.status === 404;   // the page is newer than the running server
    return old ? <Empty icon={<GraduationCap size={20} />} title="Study is not available on the running Kai server." hint="Restart Kai (the server started before study courses were added), then reload this page." /> : <ErrorState error={q.error} retry={() => void q.refetch()} />;
  }
  const all = q.data?.courses ?? [];
  const courses = all.filter((c) => (showArchived ? !!c.flags['archived'] : !c.flags['archived']));
  const archivedCount = all.length - all.filter((c) => !c.flags['archived']).length;
  const dueBy = new Map<string, number>();
  for (const k of due.data?.cards ?? []) dueBy.set(k.course, (dueBy.get(k.course) ?? 0) + 1);
  const firstDue = [...dueBy.entries()][0];
  return (
    <Page title="Study" subtitle="Interactive courses, quizzes, and spaced-repetition flashcards." width="wide" bodyClassName="space-y-5">
      <NewCourse />
      {firstDue && (
        <Link to="/study/$courseId/cards" params={{ courseId: firstDue[0] }} className="flex items-center gap-2 rounded-xl border border-accent/30 bg-accent/[0.06] px-4 py-3 text-sm text-fg no-underline hover:border-accent" data-testid="due-banner">
          <Layers size={16} className="text-accent" /> <b>{due.data?.count}</b> flashcard{due.data?.count === 1 ? '' : 's'} due for review. Review them now.
        </Link>
      )}
      {(archivedCount > 0 || showArchived) && (
        <div role="radiogroup" aria-label="Which courses" className="inline-flex rounded-lg border border-line bg-panel p-0.5 text-sm">
          {[
            { on: !showArchived, label: 'Active', set: false },
            { on: showArchived, label: `Archived (${archivedCount})`, set: true },
          ].map((o) => (
            <button
              key={o.label}
              type="button"
              role="radio"
              aria-checked={o.on}
              onClick={() => setShowArchived(o.set)}
              className={cn('cursor-pointer rounded-md px-3 py-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent', o.on ? 'bg-accent/10 font-medium text-fg' : 'text-muted hover:text-fg')}
            >
              {o.label}
            </button>
          ))}
        </div>
      )}
      {courses.length ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {courses.map((c) => <CourseTile key={c.id} c={c} />)}
        </div>
      ) : (
        <Empty icon={<GraduationCap size={20} />} title={showArchived ? 'No archived courses.' : 'No courses yet.'} hint="Type a subject above, or tell Kai in the chat: “I want to study …”." />
      )}
    </Page>
  );
}
