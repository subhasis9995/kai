import { Link, useNavigate } from '@tanstack/react-router';
import { AppWindow, Archive, Cloud, CloudOff, ExternalLink, GraduationCap, LineChart, type LucideIcon, MessageSquare, PenLine, Play, RotateCcw, Search, StickyNote, Target } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useGoals } from '@/api/autoHooks';
import { useStartBlog } from '@/api/blogHooks';
import { useStartResearch } from '@/api/researchHooks';
import { useStartCourse } from '@/api/studyHooks';
import {
  useAddNote,
  useNoteCounts,
  useNotes,
  useSetNoteGoal,
  useSetNoteStatus,
  useStartNote,
  useSyncNotes,
  useUpdateNote,
  type NoteItem,
  type NoteKind,
  type NoteStatus,
} from '@/api/noteHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';
import { AddToChatButton } from '@/features/share/AddToChatButton';

type Tab = 'open' | 'in_progress' | 'done' | 'all';
const TABS: { id: Tab; label: string; count: (c: { open: number; in_progress: number; done: number }) => number | null }[] = [
  { id: 'open', label: 'Pending', count: (c) => c.open },
  { id: 'in_progress', label: 'In progress', count: (c) => c.in_progress },
  { id: 'done', label: 'Done', count: (c) => c.done },
  { id: 'all', label: 'All', count: () => null },
];
const KINDS: NoteKind[] = ['blog', 'study', 'stock', 'research', 'app', 'other'];
const STATUS_LABEL: Record<NoteStatus, string> = { open: 'Pending', in_progress: 'Started', done: 'Done', archived: 'Archived' };
const STATUS_TONE: Record<NoteStatus, Tone> = { open: 'neutral', in_progress: 'accent', done: 'ok', archived: 'neutral' };

/** Kind icon and category colour, so a list of notes scans by what each one is for. */
const KIND_STYLE: Record<NoteKind, { icon: LucideIcon; tile: string }> = {
  blog: { icon: PenLine, tile: 'bg-cat-1/15 text-cat-1' },
  study: { icon: GraduationCap, tile: 'bg-cat-2/15 text-cat-2' },
  stock: { icon: LineChart, tile: 'bg-cat-3/15 text-cat-3' },
  research: { icon: Search, tile: 'bg-cat-4/15 text-cat-4' },
  app: { icon: AppWindow, tile: 'bg-cat-5/15 text-cat-5' },
  other: { icon: StickyNote, tile: 'bg-cat-7/15 text-cat-7' },
};

/** One-click promotion of a note into an autonomous job (blog post, study course, deep research). */
function PromoteChips({ note }: { note: NoteItem }) {
  const nav = useNavigate();
  const toast = useUi((s) => s.toast);
  const setStatus = useSetNoteStatus();
  const blog = useStartBlog();
  const research = useStartResearch();
  const study = useStartCourse();
  const topic = [note.title, note.body].filter(Boolean).join('\n').slice(0, 600);
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  const started = (to: '/blog' | '/research' | '/study', what: string) => () => {
    setStatus.mutate({ id: note.id, status: 'in_progress' });
    toast({ title: `${what} started`, body: note.title, kind: 'info' });
    void nav({ to });
  };
  const chip = 'inline-flex h-7 cursor-pointer items-center gap-1 rounded-full border border-line px-2.5 text-xs text-fg hover:border-accent hover:bg-accent/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:opacity-50';
  const busy = blog.isPending || research.isPending || study.isPending;
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label={`Turn ${note.title} into`}>
      <span className="text-xs text-muted">Turn into:</span>
      <button type="button" className={chip} disabled={busy} aria-label={`Write a blog post from ${note.title}`} onClick={() => blog.mutate(topic, { onSuccess: started('/blog', 'Blog post'), onError: fail('Could not start the blog') })}>
        <PenLine size={12} /> Blog
      </button>
      <button type="button" className={chip} disabled={busy} aria-label={`Make a study course from ${note.title}`} onClick={() => study.mutate({ text: topic }, { onSuccess: started('/study', 'Course'), onError: fail('Could not start the course') })}>
        <GraduationCap size={12} /> Study
      </button>
      <button type="button" className={chip} disabled={busy} aria-label={`Research ${note.title}`} onClick={() => research.mutate({ topic }, { onSuccess: started('/research', 'Research'), onError: fail('Could not start the research') })}>
        <Search size={12} /> Research
      </button>
    </div>
  );
}

const dayKey = (iso: string) => iso.slice(0, 10);
function group(iso: string, today = new Date()): string {
  const d = dayKey(iso);
  const t = dayKey(today.toISOString());
  const y = dayKey(new Date(today.getTime() - 86_400_000).toISOString());
  return d === t ? 'Today' : d === y ? 'Yesterday' : d;
}

export function NoteCard({ note }: { note: NoteItem }) {
  const nav = useNavigate();
  const toast = useUi((s) => s.toast);
  const start = useStartNote();
  const setStatus = useSetNoteStatus();
  const update = useUpdateNote();
  const setGoal = useSetNoteGoal();
  const goals = useGoals();
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  const running = note.job && ['queued', 'running', 'waiting'].includes(note.job.status);
  const label = note.job && running ? `${note.job.step || note.job.status}` : '';
  return (
    <article className="space-y-2 rounded-xl border border-line bg-panel p-4" aria-label={`Note ${note.title}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={cn('grid h-8 w-8 shrink-0 place-items-center rounded-lg', KIND_STYLE[note.kind]?.tile ?? KIND_STYLE.other.tile)} title={note.kind} aria-hidden>
          {(() => {
            const Icon = KIND_STYLE[note.kind]?.icon ?? StickyNote;
            return <Icon size={15} />;
          })()}
        </span>
        <h2 className="min-w-0 flex-1 truncate text-base font-semibold text-fg" title={note.title}>{note.title}</h2>
        <Badge tone={STATUS_TONE[note.status]}>{STATUS_LABEL[note.status]}</Badge>
        <Badge>{note.kind}</Badge>
        <Badge tone={note.sync === 'synced' ? 'ok' : 'neutral'} title={note.sync === 'synced' ? 'Synced to Google Tasks' : 'Not synced to Google Tasks'}>
          {note.sync === 'synced' ? <Cloud size={11} className="mr-1" /> : <CloudOff size={11} className="mr-1" />}
          {note.sync === 'synced' ? 'Google: synced' : 'Google: not synced'}
        </Badge>
      </div>
      {note.urls.length > 0 && (
        <div className="flex flex-wrap gap-1.5 text-xs">
          {note.urls.map((u) => (
            <a key={u} href={u} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 rounded border border-line bg-panel px-2 py-0.5 text-accent hover:underline">
              <ExternalLink size={11} /><span className="max-w-[220px] truncate">{u}</span>
            </a>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted">
        <span>Taken {new Date(note.created_at).toLocaleString()}</span>
        {note.do_on ? <span>Do on {note.do_on}</span> : null}
        {note.done_at ? <span>Finished {new Date(note.done_at).toLocaleString()}</span> : null}
        {note.goal ? <span className="inline-flex items-center gap-1"><Target size={11} /> {note.goal.title}</span> : null}
        {label ? <span className="text-accent">{label}</span> : null}
        {note.job?.status === 'failed' ? <span className="text-bad-fg">The job stopped - open the chat to resume it.</span> : null}
      </div>
      {note.status === 'open' && <PromoteChips note={note} />}
      <div className="flex flex-wrap items-center gap-2 border-t border-line pt-2">
        {note.status === 'open' && (
          <Button
            size="sm"
            disabled={start.isPending}
            aria-label={`Start ${note.title}`}
            onClick={() => start.mutate(note.id, { onSuccess: (r) => void nav({ to: '/chat/$sid', params: { sid: r.session } }), onError: fail('Could not start') })}
          >
            <Play size={13} /> Start
          </Button>
        )}
        {note.session && note.status !== 'open' && (
          <Link to="/chat/$sid" params={{ sid: note.session }} className={buttonClass('outline', 'sm', 'no-underline')}>
            <MessageSquare size={13} /> Open chat
          </Link>
        )}
        {note.status === 'in_progress' && (
          <Button size="sm" variant="ghost" onClick={() => setStatus.mutate({ id: note.id, status: 'done' }, { onError: fail('Could not update') })}>Mark done</Button>
        )}
        {(note.status === 'done' || note.status === 'archived') && (
          <Button size="sm" variant="ghost" onClick={() => setStatus.mutate({ id: note.id, status: 'open' }, { onError: fail('Could not reopen') })}><RotateCcw size={13} /> Reopen</Button>
        )}
        <AddToChatButton kind="note" refId={note.id} label="Add to chat" />
        {note.status !== 'archived' && (
          <Button size="sm" variant="ghost" aria-label={`Archive ${note.title}`} onClick={() => setStatus.mutate({ id: note.id, status: 'archived' }, { onError: fail('Could not archive') })}><Archive size={13} /></Button>
        )}
        {note.status === 'open' && (
          <label className="flex items-center gap-1 text-xs text-muted">
            Do on
            <input
              type="date"
              aria-label={`Do ${note.title} on`}
              className="h-8 rounded-lg border border-line bg-bg px-2 text-xs text-fg"
              value={note.do_on}
              onChange={(e) => update.mutate({ id: note.id, do_on: e.target.value }, { onError: fail('Could not set the day') })}
            />
          </label>
        )}
        <label className="flex items-center gap-1 text-xs text-muted">
          Goal
          <select
            aria-label={`Goal for ${note.title}`}
            className="h-8 rounded-lg border border-line bg-bg px-2 text-xs text-fg"
            value={note.goal?.id ?? ''}
            onChange={(e) => setGoal.mutate({ id: note.id, goalId: e.target.value ? Number(e.target.value) : null }, { onError: fail('Could not attach to the goal') })}
          >
            <option value="">none</option>
            {(goals.data?.goals ?? []).filter((g) => g.status !== 'archived').map((g) => <option key={g.id} value={g.id}>{g.title}</option>)}
          </select>
        </label>
      </div>
    </article>
  );
}

export function NotesPage() {
  const [tab, setTab] = useState<Tab>('open');
  const [kind, setKind] = useState<NoteKind | ''>('');
  const [dueToday, setDueToday] = useState(false);
  const [text, setText] = useState('');
  const counts = useNoteCounts();
  const q = useNotes({ status: tab === 'all' ? '' : tab, kind, due: dueToday ? 'today' : '' });
  const add = useAddNote();
  const sync = useSyncNotes();
  const toast = useUi((s) => s.toast);
  const c = counts.data ?? { open: 0, in_progress: 0, done: 0, archived: 0, due: 0 };
  const notes = q.data?.notes ?? [];
  const groups = notes.reduce<Record<string, NoteItem[]>>((acc, n) => { (acc[group(n.created_at)] ??= []).push(n); return acc; }, {});
  return (
    <Page
      title="Notes"
      width="read"
      bodyClassName="space-y-4"
      actions={
        <Button size="sm" variant="ghost" disabled={sync.isPending} onClick={() => sync.mutate(undefined, { onSuccess: () => toast({ title: 'Synced to Google Tasks', kind: 'success' }), onError: (e) => toast({ title: 'Could not sync', body: errorMessage(e), kind: 'error' }) })}>
          <Cloud size={14} /> Sync to Google
        </Button>
      }
    >
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          add.mutate({ title: text.trim() }, { onSuccess: () => setText(''), onError: (er) => toast({ title: 'Could not save', body: errorMessage(er), kind: 'error' }) });
        }}
      >
        <Input aria-label="Capture a note" placeholder="Write a blog on AI agents https://..." value={text} onChange={(e) => setText(e.target.value)} />
        <Button type="submit" disabled={add.isPending || !text.trim()}>Save</Button>
      </form>
      <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Note status">
        {TABS.map((t) => {
          const n = t.count(c);
          return (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
              className={`rounded-full border px-3 py-1 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${tab === t.id ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:text-fg'}`}>
              {t.label}{n === null ? '' : ` (${n})`}
            </button>
          );
        })}
      </div>
      <div className="flex flex-wrap items-center gap-1.5 text-xs">
        <button type="button" aria-pressed={dueToday} onClick={() => setDueToday((v) => !v)} className={`rounded-full border px-2.5 py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${dueToday ? 'border-warn bg-warn/10 text-warn-fg' : 'border-line text-muted'}`}>Due today{c.due ? ` (${c.due})` : ''}</button>
        {KINDS.map((k) => (
          <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(kind === k ? '' : k)} className={`rounded-full border px-2.5 py-0.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${kind === k ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted'}`}>{k}</button>
        ))}
      </div>
      {q.isLoading ? <Skeleton variant="card" count={3} /> : q.error ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : notes.length === 0 ? (
        <Empty icon={<StickyNote size={20} />} title={tab === 'open' ? 'Nothing pending.' : 'No notes here.'} hint="Say 'take a note: ...' in any chat, or capture one above." />
      ) : (
        Object.entries(groups).map(([day, list]) => (
          <section key={day} aria-label={day} className="space-y-2">
            <h2 className="text-xs font-medium text-muted">{day}</h2>
            {list.map((n) => <NoteCard key={n.id} note={n} />)}
          </section>
        ))
      )}
    </Page>
  );
}
