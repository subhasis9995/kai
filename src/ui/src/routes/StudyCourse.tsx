import { useQueries } from '@tanstack/react-query';
import { Link, useNavigate, useParams, useSearch } from '@tanstack/react-router';
import { ArrowLeft, BookOpen, Layers, ListChecks, ListTree, MessageSquare, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, Printer } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { get } from '@/api/client';
import {
  isActiveCourse, prioritizeLesson, useProgress, useSaveProgress, useStudyCourse, useStudyLesson,
  type StudyCourse, type StudyLesson, type StudyLessonRow,
} from '@/api/studyHooks';
import { Button } from '@/components/ui/button';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { AnswerView } from '@/features/chat/answer/AnswerView';
import { Cards } from '@/features/study/Cards';
import { CourseRail } from '@/features/study/CourseRail';
import { Quiz } from '@/features/study/Quiz';
import { ReaderChat } from '@/features/study/ReaderChat';
import { SectionReader, toSources } from '@/features/study/SectionReader';
import { StudyCourseCard } from '@/features/study/StudyCourseCard';
import { cn } from '@/lib/cn';
import { AddToChatButton } from '@/features/share/AddToChatButton';

type Tab = 'lessons' | 'read' | 'ask';
const flat = (c: StudyCourse): StudyLessonRow[] => c.modules.flatMap((m) => m.lessons);

/** Where to start reading: the first ready lesson that is not finished, else the first ready one, else the first. */
export function pickLesson(c: StudyCourse): StudyLessonRow | undefined {
  const all = flat(c);
  return all.find((l) => l.status === 'ready' && !l.done) ?? all.find((l) => l.status === 'ready') ?? all[0];
}

function useLoaded(courseId: string | undefined) {
  const q = useStudyCourse(courseId);
  return { q, course: q.data };
}

export function StudyCoursePage() {
  const { courseId } = useParams({ strict: false }) as { courseId?: string };
  const search = useSearch({ strict: false }) as { lesson?: string };
  const nav = useNavigate();
  const { q, course } = useLoaded(courseId);
  const progress = useProgress(courseId);
  const save = useSaveProgress(courseId ?? '');
  const [tab, setTab] = useState<Tab>('read');
  const [railOpen, setRailOpen] = useState(true);
  const [chatOpen, setChatOpen] = useState(false);   // collapsed by default; opens via Chat button or "Ask about this"
  const [section, setSection] = useState<string | null>(null);
  const [selection, setSelection] = useState('');
  const prioritized = useRef(new Set<string>());
  const saveTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const rows = useMemo(() => (course ? flat(course) : []), [course]);
  const active = rows.find((l) => l.id === search.lesson) ?? (course ? pickLesson(course) : undefined);
  const lesson = useStudyLesson(courseId, active?.id, active?.status, active?.version);
  const idx = rows.findIndex((l) => l.id === active?.id);
  const next = idx >= 0 ? rows[idx + 1] : undefined;
  const startIdx = (active && progress.data?.progress[active.id]?.section_idx) || 0;

  useEffect(() => {
    if (!courseId || !active || (active.status !== 'todo' && active.status !== 'failed') || prioritized.current.has(active.id)) return;
    prioritized.current.add(active.id);
    void prioritizeLesson(courseId, active.id).catch(() => undefined);   // the lesson you opened is written next
  }, [courseId, active]);

  useEffect(() => () => clearTimeout(saveTimer.current), []);
  const select = useCallback((id: string) => {
    setSelection('');
    setTab('read');
    void nav({ to: '/study/$courseId', params: { courseId: courseId ?? '' }, search: { lesson: id } });
  }, [nav, courseId]);
  const onIndex = useCallback((n: number) => {
    if (!active) return;
    clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => save.mutate({ lesson: active.id, section_idx: n }), 500);
  }, [active, save]);
  const onFinish = () => {
    if (!active) return;
    save.mutate({ lesson: active.id, done: true }, {
      onSuccess: () => {
        if (next) select(next.id);
        else void nav({ to: '/study/$courseId/quiz', params: { courseId: courseId ?? '' }, search: {} });
      },
    });
  };

  if (q.isLoading) return <div className="mx-auto max-w-3xl p-6"><Skeleton variant="card" count={3} label="Opening the course…" /></div>;
  if (q.isError || !course) return <ErrorState error={q.error ?? new Error('This course was not found.')} retry={() => void q.refetch()} />;

  const label = active ? `Lesson ${idx + 1} of ${rows.length} · ${active.title}` : course.title;
  const pending = !rows.length || course.status === 'waiting';
  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="study-course">
      <div className="glass flex items-center gap-2 border-b border-line px-3 py-2 text-sm">
        <Button size="sm" variant="ghost" className="hidden lg:inline-flex" onClick={() => setRailOpen(!railOpen)} aria-pressed={railOpen} title={railOpen ? 'Hide lessons' : 'Show lessons'}>
          {railOpen ? <PanelLeftClose size={15} /> : <PanelLeftOpen size={15} />}
        </Button>
        <Link to="/study" className="flex shrink-0 items-center gap-1 text-muted no-underline hover:text-fg"><ArrowLeft size={14} /> Study</Link>
        <span className="text-muted/50">/</span>
        <span className="min-w-0 flex-1 truncate font-medium text-fg">{course.title}</span>
        {active && rows.length > 0 && (
          <span className="hidden rounded-full bg-fg/[0.06] px-2.5 py-0.5 text-xs tabular-nums text-muted md:inline-block">
            Lesson {idx + 1} / {rows.length}
          </span>
        )}
        {rows.length ? <AddToChatButton kind="study" refId={course.id} label="Add to chat" /> : null}
        <Button size="sm" variant={chatOpen ? 'outline' : 'ghost'} className="hidden lg:inline-flex" onClick={() => setChatOpen(!chatOpen)} aria-pressed={chatOpen} title={chatOpen ? 'Hide the chat' : 'Show the chat'}>
          {chatOpen ? <PanelRightClose size={15} /> : <PanelRightOpen size={15} />} Chat
        </Button>
      </div>
      <div role="tablist" aria-label="Course sections" className="flex border-b border-line bg-panel/50 lg:hidden">
        {([['lessons', 'Lessons', ListTree], ['read', 'Read', BookOpen], ['ask', 'Ask', MessageSquare]] as const).map(([id, name, Icon]) => (
          <button key={id} role="tab" aria-selected={tab === id} onClick={() => setTab(id)} className={cn('flex flex-1 cursor-pointer items-center justify-center gap-1.5 py-2 text-sm', tab === id ? 'border-b-2 border-accent font-medium text-accent' : 'text-muted')}>
            <Icon size={14} /> {name}
          </button>
        ))}
      </div>
      <div className={cn(
        'grid min-h-0 flex-1 grid-cols-1',
        railOpen ? 'lg:grid-cols-[15.5rem_minmax(0,1fr)]' : 'lg:grid-cols-[minmax(0,1fr)]',
        chatOpen && (railOpen ? '2xl:grid-cols-[15.5rem_minmax(0,1fr)_22rem]' : '2xl:grid-cols-[minmax(0,1fr)_22rem]'),
      )}>
        <CourseRail course={course} activeLesson={active?.id} onSelect={select} className={cn('border-r border-line p-3', tab === 'lessons' ? 'flex' : railOpen ? 'hidden lg:flex' : 'hidden')} />
        <div className={cn('min-h-0 overflow-y-auto', tab === 'read' ? 'block' : 'hidden lg:block')}>
          {pending ? (
            <div className="mx-auto max-w-2xl space-y-3 p-6">
              <h1 className="text-2xl font-semibold tracking-tight">{course.title}</h1>
              {course.summary && <p className="text-muted">{course.summary}</p>}
              <StudyCourseCard id={course.id} />
              {isActiveCourse(course.status) && <p className="text-sm text-muted">The first lesson appears here as soon as it is written. You can keep this page open.</p>}
            </div>
          ) : active ? (
            <SectionReader
              course={course} row={active} lesson={lesson.data} loading={lesson.isLoading} startIdx={startIdx}
              onIndex={onIndex} onFinish={onFinish} nextTitle={next?.title}
              onAsk={(t) => { setSelection(t); setTab('ask'); setChatOpen(true); }} onSection={setSection}
            />
          ) : (
            <Empty title="No lessons yet." />
          )}
        </div>
        {(chatOpen || tab === 'ask') && (
          <ReaderChat
            course={course} lessonId={active?.id} lessonLabel={label} sectionId={section} selection={selection} onClearSelection={() => setSelection('')} onClose={() => setChatOpen(false)}
            className={cn('border-l', tab === 'ask' ? 'flex' : 'hidden', chatOpen ? 'lg:flex max-2xl:fixed max-2xl:inset-y-0 max-2xl:right-0 max-2xl:z-40 max-2xl:w-[min(24rem,100vw)] max-2xl:shadow-2xl' : 'lg:hidden')}
          />
        )}
      </div>
    </div>
  );
}

function SubShell({ course, view, children }: { course: StudyCourse; view: 'quiz' | 'cards'; children: React.ReactNode }) {
  const nav = useNavigate();
  return (
    <div className="grid h-full min-h-0 grid-cols-1 lg:grid-cols-[15.5rem_minmax(0,1fr)]">
      <CourseRail course={course} activeLesson={undefined} view={view} className="hidden border-r border-line p-3 lg:flex"
        onSelect={(id) => void nav({ to: '/study/$courseId', params: { courseId: course.id }, search: { lesson: id } })} />
      <div className="min-h-0 overflow-y-auto">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line bg-panel/70 px-3 py-2 text-sm">
          <Link to="/study/$courseId" params={{ courseId: course.id }} className="flex items-center gap-1 text-muted no-underline hover:text-fg"><ArrowLeft size={14} /> {course.title}</Link>
          <div className="flex items-center gap-1 lg:hidden">
            <Link to="/study/$courseId/quiz" params={{ courseId: course.id }} className={cn('inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium no-underline', view === 'quiz' ? 'bg-accent/10 text-accent' : 'text-muted hover:text-fg')}>
              <ListChecks size={13} /> Quiz
            </Link>
            <Link to="/study/$courseId/cards" params={{ courseId: course.id }} className={cn('inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-medium no-underline', view === 'cards' ? 'bg-accent/10 text-accent' : 'text-muted hover:text-fg')}>
              <Layers size={13} /> Flashcards
            </Link>
          </div>
        </div>
        {children}
      </div>
    </div>
  );
}

export function StudyQuizPage() {
  const { courseId } = useParams({ strict: false }) as { courseId?: string };
  const search = useSearch({ strict: false }) as { lesson?: string };
  const nav = useNavigate();
  const { q, course } = useLoaded(courseId);
  if (q.isLoading) return <div className="mx-auto max-w-3xl p-6"><Skeleton variant="card" count={2} /></div>;
  if (!course) return <ErrorState error={q.error ?? new Error('This course was not found.')} />;
  return (
    <SubShell course={course} view="quiz">
      <Quiz course={course} lesson={search.lesson} onOpenLesson={(id) => void nav({ to: '/study/$courseId', params: { courseId: course.id }, search: { lesson: id } })} />
    </SubShell>
  );
}

export function StudyCardsPage() {
  const { courseId } = useParams({ strict: false }) as { courseId?: string };
  const { q, course } = useLoaded(courseId);
  if (q.isLoading) return <div className="mx-auto max-w-3xl p-6"><Skeleton variant="card" count={2} /></div>;
  if (!course) return <ErrorState error={q.error ?? new Error('This course was not found.')} />;
  return <SubShell course={course} view="cards"><Cards courseId={course.id} /></SubShell>;
}

/** The whole course on one page, for the browser's Print / Save as PDF. Diagrams are drawn; the controls are hidden when printing. */
export function StudyPrintPage() {
  const { courseId } = useParams({ strict: false }) as { courseId?: string };
  const { q, course } = useLoaded(courseId);
  const ready = (course ? flat(course) : []).filter((l) => l.status === 'ready');
  const lessons = useQueries({ queries: ready.map((l) => ({ queryKey: ['study', 'lesson', courseId, l.id, l.status, l.version], queryFn: ({ signal }: { signal: AbortSignal }) => get<StudyLesson>(`/api/study/courses/${courseId}/lessons/${l.id}`, signal) })) });
  if (q.isLoading) return <div className="mx-auto max-w-3xl p-6"><Skeleton variant="card" count={2} /></div>;
  if (!course) return <ErrorState error={q.error ?? new Error('This course was not found.')} />;
  const byId = new Map(lessons.flatMap((x) => (x.data ? [[x.data.id, x.data] as const] : [])));
  const sources = toSources(course);
  return (
    <div className="h-full overflow-auto bg-bg">
      <article className="mx-auto max-w-3xl space-y-6 p-6 print:p-0" data-testid="print">
        <div className="flex items-center gap-2 print:hidden">
          <Button variant="primary" onClick={() => window.print()}><Printer size={14} /> Print or save as PDF</Button>
          {lessons.some((x) => x.isLoading) && <span className="text-sm text-muted">Loading lessons…</span>}
        </div>
        <h1 className="text-3xl font-bold tracking-tight">{course.title}</h1>
        <p className="text-muted">{course.summary}</p>
        {course.objectives.length > 0 && <ul className="list-disc pl-5">{course.objectives.map((o) => <li key={o}>{o}</li>)}</ul>}
        {course.modules.map((m, mi) => (
          <section key={m.id} className="space-y-4 print:break-before-page">
            <h2 className="text-2xl font-semibold">Module {mi + 1}: {m.title}</h2>
            {m.lessons.map((l, li) => {
              const full = byId.get(l.id);
              return (
                <div key={l.id} className="space-y-3">
                  <h3 className="text-xl font-semibold">{mi + 1}.{li + 1} {l.title}</h3>
                  {l.status !== 'ready' ? <p className="italic text-muted">This lesson has not been written yet.</p> : !full ? null : full.sections.map((s) => (
                    <div key={s.id} className="space-y-2 print:break-inside-avoid">
                      <h4 className="font-semibold">{s.title}</h4>
                      <AnswerView view={{ v: 1, by: 'rules', shape: 'structured', blocks: s.blocks }} sources={sources} />
                    </div>
                  ))}
                </div>
              );
            })}
          </section>
        ))}
        {sources.length > 0 && (
          <section>
            <h2 className="text-2xl font-semibold">Sources</h2>
            <ol className="list-decimal pl-5 text-sm">{sources.map((s) => <li key={s.n}>{s.title} — <a href={s.url} target="_blank" rel="noopener noreferrer">{s.url}</a></li>)}</ol>
          </section>
        )}
      </article>
    </div>
  );
}
