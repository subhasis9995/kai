import { Link } from '@tanstack/react-router';
import { ArrowLeft, ArrowRight, Check, Loader2, MessageSquareQuote, Rows3, Presentation, RotateCcw } from 'lucide-react';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useRetryLesson, type StudyCourse, type StudyLesson, type StudyLessonRow, type StudySection } from '@/api/studyHooks';
import { Button } from '@/components/ui/button';
import { Empty } from '@/components/ui/states';
import { AnswerView } from '@/features/chat/answer/AnswerView';
import type { AnswerBlock, AnswerSource } from '@/features/chat/answer/types';
import { cn } from '@/lib/cn';
import { ReadAloud } from './ReadAloud';
import { bannerFor, sectionStyle } from './sectionStyle';

type Variant = 'original' | 'simple' | 'example';
const MODE_KEY = 'kai.study.mode';

export const CARE: Record<string, string> = {
  medical: 'This course is for learning, not medical advice. Check anything about your own health with a qualified doctor.',
  legal: 'This course is for learning, not legal advice. Laws differ by place and change; check your own situation with a qualified lawyer.',
  financial: 'This course is for learning, not financial advice. Check decisions about your own money with a licensed adviser.',
};

export const toSources = (course: StudyCourse): AnswerSource[] =>
  course.sources.map((s, i) => {
    let host = '';
    try {
      host = new URL(s.url).hostname.replace(/^www\./, '');
    } catch {
      /* keep empty */
    }
    return { n: i + 1, title: s.title || host || s.url, url: s.url, host, fetched: s.fetched };
  });

const view = (blocks: AnswerBlock[]) => ({ v: 1, by: 'rules' as const, shape: 'structured' as const, blocks });

function readMode(): 'slides' | 'scroll' {
  try {
    return localStorage.getItem(MODE_KEY) === 'scroll' ? 'scroll' : 'slides';   // book-chapter pages (slides) by default
  } catch {
    return 'slides';
  }
}

function SectionBody({ s, variant, lesson, sources }: { s: StudySection; variant: Variant; lesson: StudyLesson; sources: AnswerSource[] }) {
  const v = lesson.variants?.[s.id];
  if (variant === 'simple' && v?.simple) return <AnswerView view={view(v.simple)} sources={sources} />;
  return (
    <>
      <AnswerView view={view(s.blocks)} sources={sources} />
      {variant === 'example' && v?.example && (
        <div className="mt-4 rounded-xl border border-accent/25 bg-accent/[0.04] p-3">
          <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-accent">Another example</div>
          <AnswerView view={view(v.example)} sources={sources} />
        </div>
      )}
    </>
  );
}

export function SectionReader(p: {
  course: StudyCourse;
  row: StudyLessonRow;
  lesson: StudyLesson | undefined;
  loading: boolean;
  startIdx: number;
  onIndex: (idx: number) => void;
  onFinish: () => void;
  nextTitle?: string | undefined;
  onAsk: (selection: string) => void;
  onSection: (sectionId: string | null) => void;
}) {
  const { course, row, lesson, startIdx, onIndex, onFinish, onAsk, onSection } = p;
  const retry = useRetryLesson(course.id);
  const sources = useMemo(() => toSources(course), [course]);
  const [mode, setMode] = useState<'slides' | 'scroll'>(readMode);
  const [idx, setIdx] = useState(startIdx);
  const [turnDir, setTurnDir] = useState<'next' | 'prev' | null>(null);
  const [variants, setVariants] = useState<Record<string, Variant>>({});
  const [sel, setSel] = useState<{ text: string; x: number; y: number } | null>(null);
  const box = useRef<HTMLDivElement>(null);
  const sections = useMemo(() => lesson?.sections ?? [], [lesson]);
  const last = Math.max(0, sections.length - 1);
  const moduleIdx = useMemo(() => [...String(row.module ?? row.id)].reduce((a, c) => a + c.charCodeAt(0), 0), [row.module, row.id]);
  const entityName = String((course.flags['entity'] as { canonical?: string } | undefined)?.canonical ?? '');
  const cur = Math.min(idx, last);

  useEffect(() => {
    setTurnDir(null);
    setIdx(Math.min(startIdx, Math.max(0, sections.length - 1)));
  }, [row.id]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => onSection(mode === 'slides' ? sections[cur]?.id ?? null : null), [cur, sections, mode, onSection]);

  const go = (n: number) => {
    const next = Math.max(0, Math.min(last, n));
    if (next !== cur) setTurnDir(next > cur ? 'next' : 'prev');
    setIdx(next);
    onIndex(next);
    box.current?.scrollTo?.({ top: 0 });
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
      if (mode !== 'slides' || e.altKey || e.ctrlKey || e.metaKey) return;
      if (e.key === 'ArrowRight') go(cur + 1);
      if (e.key === 'ArrowLeft') go(cur - 1);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const toggleMode = () => {
    const next = mode === 'slides' ? 'scroll' : 'slides';
    setMode(next);
    try {
      localStorage.setItem(MODE_KEY, next);
    } catch {
      /* fine */
    }
  };

  const variantOf = useCallback((id: string): Variant => variants[id] ?? 'original', [variants]);
  const listenTo = useCallback((n: number) => {
    go(n);
    if (mode === 'scroll' && sections[n]) document.getElementById(`sec-${sections[n]!.id}`)?.scrollIntoView?.({ behavior: 'smooth' });
  }, [mode, sections, cur]);   // eslint-disable-line react-hooks/exhaustive-deps

  const onMouseUp = () => {
    const s = window.getSelection();
    const text = s?.toString().trim() ?? '';
    if (!s || text.length < 4 || !s.rangeCount || !box.current?.contains(s.getRangeAt(0).commonAncestorContainer)) return setSel(null);
    const r = s.getRangeAt(0).getBoundingClientRect();
    setSel({ text: text.slice(0, 800), x: Math.max(8, Math.min(window.innerWidth - 150, r.left + r.width / 2 - 65)), y: Math.max(8, r.top - 40) });
  };

  if (!lesson || row.status !== 'ready') {
    return (
      <div className="mx-auto w-full max-w-3xl p-6" data-testid="lesson-pending">
        <h1 className="text-2xl font-semibold tracking-tight">{row.title}</h1>
        {row.goal && <p className="mt-1 text-muted">{row.goal}</p>}
        {row.status === 'failed' ? (
          <div className="mt-6 rounded-xl border border-bad/30 bg-bad/[0.06] p-4 text-sm" role="alert">
            <div className="font-medium text-bad">This lesson could not be written.</div>
            {row.error && <div className="mt-1 text-muted">{row.error}</div>}
            <Button size="sm" className="mt-3" disabled={retry.isPending} onClick={() => retry.mutate(row.id)}><RotateCcw size={13} /> Try again</Button>
          </div>
        ) : (
          <div className="mt-6 flex items-center gap-3 rounded-xl border border-line bg-panel p-4 text-sm" role="status">
            <Loader2 size={18} className="animate-spin text-accent" />
            <div>
              <div className="font-medium">{row.status === 'writing' ? 'Writing this lesson now…' : 'This lesson is next in line.'}</div>
              <div className="text-muted">It appears here the moment it is ready. You can read another lesson meanwhile.</div>
            </div>
          </div>
        )}
      </div>
    );
  }

  const show = mode === 'slides' ? sections.slice(cur, cur + 1) : sections;
  const atEnd = cur === last;
  return (
    <div ref={box} onMouseUp={onMouseUp} className="relative mx-auto w-full max-w-4xl px-4 py-5 sm:px-6" data-testid="reader">
      {CARE[String(course.flags['care'] ?? '')] && <p role="note" className="mb-3 rounded-lg border border-warn/30 bg-warn/[0.07] px-3 py-2 text-xs" data-testid="care-note">{CARE[String(course.flags['care'])]}</p>}
      <header className="surface-native relative mb-4 overflow-hidden rounded-xl border border-line bg-panel" data-testid="lesson-banner">
        <div aria-hidden className={cn('h-1.5 w-full bg-gradient-to-r', bannerFor(moduleIdx))} />
        <div className="px-4 py-3.5 sm:px-5 sm:py-4">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
            {entityName ? <span className="rounded-full bg-accent/10 px-2 py-0.5 font-medium text-accent">{entityName}</span> : null}
            {row.time_min ? <span>{row.time_min} min read</span> : null}
            {row.words ? <span>· {row.words} words</span> : null}
            <span>· {sections.length} sections</span>
            {sources.length ? <span>· {sources.length} sources</span> : null}
            {lesson.general ? <span className="rounded-full bg-fg/[0.06] px-2 py-0.5">general knowledge</span> : null}
          </div>
          <h1 className="mt-1.5 text-xl font-bold tracking-tight text-fg sm:text-2xl">{lesson.title}</h1>
          {lesson.goal && <p className="mt-1 max-w-2xl text-sm leading-snug text-muted">{lesson.goal}</p>}
          {mode === 'scroll' && sections.length > 2 ? (
            <nav aria-label="In this lesson" className="mt-2.5 flex flex-wrap gap-1">
              {sections.map((s) => {
                const st = sectionStyle(s.title);
                const Icon = st.icon;
                return (
                  <button key={s.id} type="button" onClick={() => document.getElementById(`sec-${s.id}`)?.scrollIntoView?.({ behavior: 'smooth' })}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-line/80 bg-bg/60 px-2 py-0.5 text-xs text-muted transition-colors hover:border-accent/50 hover:text-fg">
                    <Icon size={11} className={st.text} /> {s.title}
                  </button>
                );
              })}
            </nav>
          ) : null}
        </div>
      </header>

      <div className="glass surface-native sticky top-2 z-20 mb-4 flex flex-wrap items-center gap-2.5 rounded-xl border border-line/80 px-3 py-2 shadow-sm">
        {mode === 'slides' && sections.length > 0 && (
          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              aria-label="Step backward"
              title="Previous page (←)"
              disabled={cur === 0}
              onClick={() => go(cur - 1)}
              className="grid h-7 w-7 cursor-pointer place-items-center rounded-lg border border-line bg-panel text-fg transition-colors hover:border-accent/50 hover:text-accent disabled:pointer-events-none disabled:opacity-40"
            >
              <ArrowLeft size={13} />
            </button>
            <span className="px-1 text-xs font-medium tabular-nums text-muted">
              Page {cur + 1} / {sections.length}
            </span>
            <button
              type="button"
              aria-label="Step forward"
              title={atEnd ? 'Last page' : 'Next page (→)'}
              disabled={atEnd}
              onClick={() => go(cur + 1)}
              className="grid h-7 w-7 cursor-pointer place-items-center rounded-lg border border-line bg-panel text-fg transition-colors hover:border-accent/50 hover:text-accent disabled:pointer-events-none disabled:opacity-40"
            >
              <ArrowRight size={13} />
            </button>
          </div>
        )}
        <ol className="flex flex-1 gap-1" aria-label="Sections">
          {sections.map((s, i) => (
            <li key={s.id} className="flex-1">
              <button type="button" aria-label={`Section ${i + 1}: ${s.title}`} aria-current={mode === 'slides' && i === cur ? 'step' : undefined} onClick={() => (mode === 'slides' ? go(i) : document.getElementById(`sec-${s.id}`)?.scrollIntoView?.({ behavior: 'smooth' }))}
                className={cn('h-2 w-full cursor-pointer rounded-full transition-colors', i < cur ? 'bg-accent' : i === cur && mode === 'slides' ? 'bg-accent/70 ring-2 ring-accent/30' : 'bg-fg/15 hover:bg-fg/25')} />
            </li>
          ))}
        </ol>
        <ReadAloud courseId={course.id} lessonId={row.id} sectionIds={sections.map((x) => x.id)} cur={cur} variantOf={variantOf} onSection={listenTo} />
        <button type="button" onClick={toggleMode} className="flex shrink-0 cursor-pointer items-center gap-1.5 rounded-lg border border-line bg-panel px-2.5 py-1 text-xs font-medium text-muted transition-colors hover:border-accent/50 hover:text-fg" title={mode === 'slides' ? 'Show the whole lesson on one page' : 'Show one page at a time'}>
          {mode === 'slides' ? <Rows3 size={14} /> : <Presentation size={14} />} {mode === 'slides' ? 'Scroll' : 'Pages'}
        </button>
      </div>

      {show.map((s) => {
        const v = lesson.variants?.[s.id];
        const variant = variants[s.id] ?? 'original';
        const style = sectionStyle(s.title);
        const StyleIcon = style.icon;
        const pageAnim = mode === 'slides' ? (turnDir === 'next' ? 'page-turn-next' : turnDir === 'prev' ? 'page-turn-prev' : '') : '';
        return (
          <section
            key={mode === 'slides' ? `${row.id}-${s.id}` : s.id}
            id={`sec-${s.id}`}
            className={cn(
              'surface-native mb-6 scroll-mt-4 rounded-2xl border border-line border-l-4 bg-panel p-5 sm:p-6',
              mode === 'slides' ? 'min-h-[22rem] shadow-sm' : '',
              pageAnim,
              style.rule,
            )}
            aria-label={s.title}
            data-kind={style.kind}
          >
            <div className="mb-4 flex flex-wrap items-center gap-2.5 border-b border-line/60 pb-3">
              <span className={cn('flex h-8 w-8 shrink-0 items-center justify-center rounded-lg', style.tile)} aria-hidden><StyleIcon size={16} /></span>
              <h2 className={cn('text-lg font-semibold tracking-tight', style.text)}>{s.title}</h2>
              {mode === 'slides' && <span className="rounded-full bg-fg/[0.06] px-2 py-0.5 text-xs tabular-nums text-muted">Page {cur + 1} of {sections.length}</span>}
              {v && (v.simple || v.example) && (
                <div className="ml-auto flex gap-1 text-xs" role="group" aria-label="Version of this section">
                  {(['original', ...(v.simple ? ['simple'] : []), ...(v.example ? ['example'] : [])] as Variant[]).map((k) => (
                    <button key={k} type="button" aria-pressed={variant === k} onClick={() => setVariants((o) => ({ ...o, [s.id]: k }))}
                      className={cn('cursor-pointer rounded-full border px-2.5 py-0.5', variant === k ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:text-fg')}>
                      {k === 'original' ? 'Original' : k === 'simple' ? 'Simpler' : 'Another example'}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <SectionBody s={s} variant={variant} lesson={lesson} sources={sources} />
          </section>
        );
      })}

      <footer className="glass surface-native sticky bottom-3 z-20 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-line/80 px-4 py-2.5 shadow-lg">
        <div className="flex items-center gap-2">
          {mode === 'slides' && <Button onClick={() => go(cur - 1)} disabled={cur === 0}><ArrowLeft size={14} /> Previous</Button>}
        </div>
        {mode === 'slides' && sections.length > 0 && (
          <span className="hidden text-xs tabular-nums text-muted sm:inline">Page {cur + 1} of {sections.length}</span>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {mode === 'slides' && !atEnd && <Button variant="primary" onClick={() => go(cur + 1)}>Next <ArrowRight size={14} /></Button>}
          {(atEnd || mode === 'scroll') && (
            <>
              <Button variant="primary" onClick={onFinish}><Check size={14} /> {row.done ? 'Done. Next lesson' : p.nextTitle ? 'Finish and go to the next lesson' : 'Finish the lesson'}</Button>
              <Link to="/study/$courseId/quiz" params={{ courseId: course.id }} search={{ lesson: row.id }} className="inline-flex h-9 items-center rounded-lg border border-line px-3.5 text-sm font-medium text-fg no-underline hover:border-accent">Quiz me on this</Link>
            </>
          )}
        </div>
      </footer>

      {sel && (
        <button type="button" className="fixed z-50 flex cursor-pointer items-center gap-1.5 rounded-full bg-accent px-3 py-1.5 text-xs font-medium text-accent-fg shadow-xl ring-1 ring-white/20 transition-transform hover:scale-105" style={{ left: sel.x, top: sel.y }}
          onMouseDown={(e) => e.preventDefault()} onClick={() => { onAsk(sel.text); setSel(null); window.getSelection()?.removeAllRanges(); }}>
          <MessageSquareQuote size={13} /> Ask about this
        </button>
      )}
      {!sections.length && <Empty title="This lesson has no sections." />}
    </div>
  );
}
