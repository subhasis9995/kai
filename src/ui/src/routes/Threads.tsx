import { Link, useNavigate, useParams } from '@tanstack/react-router';
import { GraduationCap, Layers, MessageSquare, Pause, PenLine, Play, RotateCcw, Search, Target, Undo2 } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useStartBlog } from '@/api/blogHooks';
import { useStartResearch } from '@/api/researchHooks';
import { useStartCourse } from '@/api/studyHooks';
import {
  useAnswerAsk,
  useCaptureThread,
  useDecideProposal,
  useDiscussThread,
  useEraseEntry,
  useProposals,
  useProposeDone,
  usePursue,
  usePursueDraft,
  useRenameThread,
  useThread,
  useThreadState,
  useThreads,
  useUndoThread,
  type PursueDraft,
  type ThreadAction,
  type ThreadItem,
  type ThreadStage,
  type ThreadState,
} from '@/api/threadHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

type View = 'active' | 'needs' | 'pursued' | 'parked' | 'resolved';
const VIEWS: { id: View; label: string }[] = [
  { id: 'active', label: 'Open' },
  { id: 'needs', label: 'Needs you' },
  { id: 'pursued', label: 'Pursued' },
  { id: 'parked', label: 'Parked' },
  { id: 'resolved', label: 'Resolved' },
];
const HEALTH_TONE: Record<string, Tone> = { needs_you: 'warn', blocked: 'bad', locked: 'bad', drifting: 'warn', moving: 'ok' };
const HEALTH_LABEL: Record<string, string> = { needs_you: 'Needs you', blocked: 'Blocked', locked: 'Locked', drifting: 'Drifting', moving: 'Moving' };

export function ThreadBadges({ t }: { t: ThreadItem }) {
  return (
    <>
      <Badge tone={t.stage === 'pursued' ? 'accent' : 'neutral'}>{t.stage}</Badge>
      {t.state !== 'open' && <Badge>{t.state === 'resolved' && t.resolution ? `resolved: ${t.resolution}` : t.state}</Badge>}
      {t.health && <Badge tone={HEALTH_TONE[t.health] ?? 'neutral'}>{HEALTH_LABEL[t.health] ?? t.health}</Badge>}
    </>
  );
}

function ThreadRow({ t }: { t: ThreadItem }) {
  return (
    <li>
      <Link to="/threads/$ref" params={{ ref: t.ref }} className="block space-y-1 rounded-xl border border-line bg-panel p-3 no-underline hover:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent" aria-label={`Thread ${t.ref} ${t.title}`}>
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-muted">{t.ref}</span>
          <span className="min-w-0 flex-1 truncate font-medium text-fg">{t.title}</span>
          <ThreadBadges t={t} />
        </div>
        {(t.next || t.reason || t.ask) && (
          <div className="text-xs text-muted">
            {t.ask ? `Waiting for you: ${t.ask.question}` : t.next ? `Next: ${t.next}` : t.reason}
            {t.stage === 'pursued' && t.progress > 0 ? ` · ${Math.round(t.progress * 100)}%` : ''}
          </div>
        )}
      </Link>
    </li>
  );
}

export function ThreadsPage() {
  const [view, setView] = useState<View>('active');
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  const toast = useUi((s) => s.toast);
  const capture = useCaptureThread();
  const filter = view === 'resolved' ? { state: 'resolved' as ThreadState } : view === 'parked' ? { state: 'parked' as ThreadState } : view === 'pursued' ? { stage: 'pursued' as ThreadStage } : {};
  const q = useThreads({ ...filter, query });
  const all = q.data?.threads ?? [];
  const rows = view === 'needs' ? all.filter((t) => ['needs_you', 'blocked', 'locked'].includes(t.health)) : all;
  const c = q.data?.counts;
  const proposals = useProposals();
  const decide = useDecideProposal();
  return (
    <Page title="Threads" width="read" bodyClassName="space-y-4">
      {(proposals.data?.proposals ?? []).map((p) => (
        <section key={p.id} aria-label="Proposal" className="space-y-2 rounded-xl border border-accent/40 bg-accent/10 p-3">
          <div className="text-sm font-medium">{p.title}</div>
          <div className="text-xs text-muted">{p.refs.join(', ')}</div>
          <div className="flex gap-2">
            <Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, accept: true }, { onError: (e) => toast({ title: 'Could not start', body: errorMessage(e), kind: 'error' }) })}>Pursue it</Button>
            <Button size="sm" variant="ghost" disabled={decide.isPending} onClick={() => decide.mutate({ id: p.id, accept: false })}>Not now</Button>
          </div>
        </section>
      ))}
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          capture.mutate({ text: text.trim() }, { onSuccess: () => setText(''), onError: (er) => toast({ title: 'Could not save', body: errorMessage(er), kind: 'error' }) });
        }}
      >
        <Input aria-label="Capture a thread" placeholder="A note, a link or something you want to achieve" value={text} onChange={(e) => setText(e.target.value)} />
        <Button type="submit" disabled={capture.isPending || !text.trim()}>Keep</Button>
      </form>
      <div className="flex flex-wrap items-center gap-1.5" role="tablist" aria-label="Thread views">
        {VIEWS.map((v) => (
          <button key={v.id} type="button" role="tab" aria-selected={view === v.id} onClick={() => setView(v.id)}
            className={`rounded-full border px-3 py-1 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${view === v.id ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:text-fg'}`}>
            {v.label}{c && v.id === 'parked' ? ` (${c.state.parked})` : c && v.id === 'resolved' ? ` (${c.state.resolved})` : c && v.id === 'pursued' ? ` (${c.stage.pursued})` : ''}
          </button>
        ))}
        <Input aria-label="Search threads" className="ml-auto h-8 max-w-[200px]" placeholder="Search" value={query} onChange={(e) => setQuery(e.target.value)} />
      </div>
      {q.isLoading ? <Skeleton variant="card" count={3} /> : q.error ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : rows.length === 0 ? (
        <Empty icon={<Layers size={20} />} title={view === 'needs' ? 'Nothing needs you.' : 'No threads here.'} hint="Say 'remember ...' or 'my goal is ...' in any chat, or keep one above." />
      ) : (
        <ul className="space-y-2" aria-label="Threads">{rows.map((t) => <ThreadRow key={t.id} t={t} />)}</ul>
      )}
    </Page>
  );
}

const STATE_BUTTONS = (t: ThreadItem): { action: ThreadAction; label: string; resolution?: string; icon?: typeof Play }[] => {
  if (t.state === 'resolved') return [{ action: 'reopen', label: 'Reopen', icon: RotateCcw }];
  const out: { action: ThreadAction; label: string; resolution?: string; icon?: typeof Play }[] = [];
  out.push(t.state === 'parked' ? { action: 'unpark', label: 'Resume', icon: Play } : { action: 'park', label: 'Park', icon: Pause });
  out.push({ action: 'resolve', label: 'Done', resolution: 'done' }, { action: 'resolve', label: 'Keep', resolution: 'kept' }, { action: 'resolve', label: 'Drop', resolution: 'dropped' });
  return out;
};

const AUTONOMY = ['Only ask me', 'Read and suggest', 'Research and draft (default)', 'Act through review cards', 'Act inside my budget and rules'];

/** The mandate Kai would work under: the user edits it, then confirms. */
function PursueForm({ threadRef, onDone }: { threadRef: string; onDone: () => void }) {
  const toast = useUi((s) => s.toast);
  const draft = usePursueDraft(threadRef, true);
  const pursue = usePursue();
  const [edit, setEdit] = useState<Partial<PursueDraft>>({});
  if (!draft.data) return <Skeleton variant="card" count={1} />;
  const d = { ...draft.data, ...edit };
  return (
    <section aria-label="Pursue this" className="space-y-2 rounded-xl border border-accent/40 bg-panel p-3 text-sm">
      <div className="font-medium">How should I pursue it?</div>
      <label className="block text-xs text-muted">Outcome<Input aria-label="Outcome" value={d.outcome} onChange={(e) => setEdit({ ...edit, outcome: e.target.value })} /></label>
      <label className="block text-xs text-muted">Why it matters<Input aria-label="Why" value={d.why} onChange={(e) => setEdit({ ...edit, why: e.target.value })} /></label>
      <label className="block text-xs text-muted">Done when (one per line)
        <textarea aria-label="Done when" className="mt-1 w-full rounded-lg border border-line bg-bg p-2 text-sm text-fg" rows={2}
          value={d.done_when.map((c) => c.text).join('\n')}
          onChange={(e) => setEdit({ ...edit, done_when: e.target.value.split('\n').filter(Boolean).map((text) => ({ text, kind: d.done_when.find((c) => c.text === text)?.kind ?? 'user' })) })} />
      </label>
      <label className="block text-xs text-muted">How much I may do alone
        <select aria-label="Autonomy" className="mt-1 h-8 w-full rounded-lg border border-line bg-bg px-2 text-sm text-fg" value={d.autonomy} onChange={(e) => setEdit({ ...edit, autonomy: Number(e.target.value) })}>
          {AUTONOMY.map((l, i) => <option key={l} value={i}>{i} - {l}</option>)}
        </select>
      </label>
      <div className="text-xs text-muted">First moves: {d.first_moves.join(' · ')}</div>
      <div className="flex gap-2">
        <Button size="sm" disabled={pursue.isPending} onClick={() => pursue.mutate({ ref: threadRef, draft: d }, { onSuccess: onDone, onError: (e) => toast({ title: 'Could not start', body: errorMessage(e), kind: 'error' }) })}>Start pursuing</Button>
        <Button size="sm" variant="ghost" onClick={onDone}>Cancel</Button>
      </div>
    </section>
  );
}

/** One-click promotion of a thread into an autonomous job (blog post, study course, deep research). */
function TurnInto({ thread, text }: { thread: ThreadItem; text: string }) {
  const nav = useNavigate();
  const toast = useUi((s) => s.toast);
  const blog = useStartBlog();
  const research = useStartResearch();
  const study = useStartCourse();
  const topic = [thread.title, text].filter(Boolean).join('\n').slice(0, 600);
  const go = (to: '/blog' | '/research' | '/study', what: string) => () => { toast({ title: `${what} started`, body: thread.title, kind: 'info' }); void nav({ to }); };
  const fail = (e: unknown) => toast({ title: 'Could not start', body: errorMessage(e), kind: 'error' });
  const chip = 'inline-flex h-7 cursor-pointer items-center gap-1 rounded-full border border-line px-2.5 text-xs text-fg hover:border-accent hover:bg-accent/10 disabled:opacity-50';
  const busy = blog.isPending || research.isPending || study.isPending;
  return (
    <div className="flex flex-wrap items-center gap-1.5" aria-label="Turn into">
      <span className="text-xs text-muted">Turn into:</span>
      <button type="button" className={chip} disabled={busy} onClick={() => blog.mutate(topic, { onSuccess: go('/blog', 'Blog post'), onError: fail })}><PenLine size={12} /> Blog</button>
      <button type="button" className={chip} disabled={busy} onClick={() => study.mutate({ text: topic }, { onSuccess: go('/study', 'Course'), onError: fail })}><GraduationCap size={12} /> Study</button>
      <button type="button" className={chip} disabled={busy} onClick={() => research.mutate({ topic }, { onSuccess: go('/research', 'Research'), onError: fail })}><Search size={12} /> Research</button>
    </div>
  );
}

type Tab = 'timeline' | 'mandate' | 'evidence' | 'chats' | 'audit';
const TABS: { id: Tab; label: string }[] = [
  { id: 'timeline', label: 'Timeline' },
  { id: 'mandate', label: 'Mandate' },
  { id: 'evidence', label: 'Evidence' },
  { id: 'chats', label: 'Chats' },
  { id: 'audit', label: 'Audit' },
];

export function ThreadDetailPage({ threadRef }: { threadRef: string }) {
  const nav = useNavigate();
  const toast = useUi((s) => s.toast);
  const q = useThread(threadRef);
  const move = useThreadState();
  const rename = useRenameThread();
  const answer = useAnswerAsk();
  const discuss = useDiscussThread();
  const undo = useUndoThread();
  const done = useProposeDone();
  const erase = useEraseEntry();
  const [title, setTitle] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('timeline');
  const [pursuing, setPursuing] = useState(false);
  const [kind, setKind] = useState('');
  const fail = (t: string) => (e: unknown) => toast({ title: t, body: errorMessage(e), kind: 'error' });
  if (q.isLoading) return <Page title="Thread"><Skeleton variant="card" count={2} /></Page>;
  if (q.error || !q.data) return <Page title="Thread"><ErrorState error={q.error ?? new Error('Not found')} retry={() => void q.refetch()} /></Page>;
  const { thread: t, note, mandate, entries, conversations, chain, cost } = q.data;
  const open = mandate?.asks.find((a) => a.state === 'open');
  const receipt = [...entries].reverse().find((e) => e.kind === 'read' && e.author === 'kai');
  const evidence = entries.filter((e) => e.kind === 'link' || e.kind === 'result' || (e.kind === 'summary' && e.refs['evidence']));
  const shown = kind ? entries.filter((e) => e.kind === kind) : entries;
  return (
    <Page title={`${t.ref} ${t.title}`} width="read" bodyClassName="space-y-4"
      actions={<Link to="/threads" className={buttonClass('ghost', 'sm', 'no-underline')}>All threads</Link>}>
      <div className="flex flex-wrap items-center gap-2"><ThreadBadges t={t} />
        {!chain.ok && <Badge tone="bad">Timeline check failed</Badge>}
      </div>
      {receipt && (
        <section aria-label="What Kai did" className="flex flex-wrap items-center gap-2 rounded-xl border border-line bg-panel p-2.5 text-xs text-muted">
          <span>Kai read it as <b className="text-fg">{String(receipt.refs['intent'] ?? 'a note')}</b>{receipt.text ? ` - ${receipt.text}` : ''}</span>
          <Button size="sm" variant="ghost" disabled={undo.isPending} onClick={() => undo.mutate(t.ref, { onSuccess: (r) => toast({ title: r.message, kind: 'success' }), onError: fail('Could not undo') })}><Undo2 size={12} /> Undo</Button>
        </section>
      )}
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (title?.trim()) rename.mutate({ ref: t.ref, title: title.trim() }, { onSuccess: () => setTitle(null), onError: fail('Could not rename') }); }}>
        <Input aria-label="Title" value={title ?? t.title} onChange={(e) => setTitle(e.target.value)} />
        <Button type="submit" variant="outline" disabled={title === null || rename.isPending}>Rename</Button>
      </form>
      <div className="flex flex-wrap gap-2" aria-label="Actions">
        {t.stage !== 'pursued' && t.state !== 'resolved' && <Button size="sm" onClick={() => setPursuing(true)}><Target size={13} /> Pursue</Button>}
        {t.stage === 'pursued' && t.state === 'open' && <Button size="sm" variant="outline" disabled={done.isPending} onClick={() => done.mutate(t.ref, { onError: fail('Could not ask') })}>Is it done?</Button>}
        {STATE_BUTTONS(t).map((b) => (
          <Button key={b.label} size="sm" variant="outline" disabled={move.isPending}
            onClick={() => move.mutate({ ref: t.ref, action: b.action, resolution: b.resolution }, { onError: fail(`Could not ${b.label.toLowerCase()}`) })}>
            {b.icon ? <b.icon size={13} /> : null} {b.label}
          </Button>
        ))}
        <Button size="sm" variant="outline" disabled={discuss.isPending}
          onClick={() => discuss.mutate(t.ref, { onSuccess: (r) => void nav({ to: '/chat/$sid', params: { sid: r.session_id } }), onError: fail('Could not open the chat') })}>
          <MessageSquare size={13} /> Discuss in chat
        </Button>
      </div>
      {pursuing && <PursueForm threadRef={t.ref} onDone={() => setPursuing(false)} />}
      {t.state !== 'resolved' && <TurnInto thread={t} text={note.body} />}
      {open && (
        <section aria-label="Waiting for you" className="space-y-2 rounded-xl border border-warn/50 bg-warn/10 p-3">
          <div className="text-sm font-medium">{open.question}</div>
          <div className="flex flex-wrap gap-2">
            {(open.options.length ? open.options : ['Yes', 'No']).map((o) => (
              <Button key={o} size="sm" variant="outline" disabled={answer.isPending} onClick={() => answer.mutate({ ref: t.ref, askId: open.id, answer: o }, { onError: fail('Could not answer') })}>{o}</Button>
            ))}
          </div>
        </section>
      )}
      {(note.body || note.urls.length > 0) && (
        <section aria-label="Text" className="space-y-1 text-sm">
          {note.body && <p className="whitespace-pre-wrap">{note.body}</p>}
          {note.urls.map((u) => <a key={u} href={u} target="_blank" rel="noreferrer" className="block truncate text-accent hover:underline">{u}</a>)}
        </section>
      )}
      <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Thread sections">
        {TABS.map((x) => (
          <button key={x.id} type="button" role="tab" aria-selected={tab === x.id} onClick={() => setTab(x.id)}
            className={`rounded-full border px-3 py-1 text-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent ${tab === x.id ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:text-fg'}`}>{x.label}</button>
        ))}
      </div>
      {tab === 'timeline' && (
        <section aria-label="Timeline" className="space-y-2">
          <select aria-label="Filter timeline" className="h-8 rounded-lg border border-line bg-bg px-2 text-xs text-fg" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="">All entries</option>
            {[...new Set(entries.map((e) => e.kind))].map((k) => <option key={k} value={k}>{k}</option>)}
          </select>
          <ol className="space-y-1 border-l border-line pl-3 text-sm">
            {[...shown].reverse().map((e) => (
              <li key={e.id}>
                <span className="text-xs text-muted">{e.ts.slice(0, 16).replace('T', ' ')} · {e.kind} · {e.author}</span>
                {e.session && <Link to="/chat/$sid" params={{ sid: e.session }} className="ml-2 text-xs underline">chat</Link>}
                {e.text ? <div className="whitespace-pre-wrap">{e.text}</div> : null}
              </li>
            ))}
          </ol>
        </section>
      )}
      {tab === 'mandate' && (
        <section aria-label="Mandate" className="space-y-1 rounded-xl border border-line bg-panel p-3 text-sm">
          {!mandate ? <div className="text-muted">Not pursued yet. Press Pursue to say what done looks like and how much I may do alone.</div> : (
            <>
              <div className="text-xs text-muted">Autonomy {mandate.autonomy} - {AUTONOMY[mandate.autonomy]} · {mandate.cadence} · done when {mandate.criteria_progress}{mandate.due ? ` · due ${mandate.due}` : ''}</div>
              {mandate.health.reason && <div className="text-xs">{mandate.health.reason}</div>}
              <ul className="space-y-0.5">{mandate.criteria.map((c) => <li key={c.id}>{c.met ? '[x]' : '[ ]'} {c.text} <span className="text-xs text-muted">({c.kind})</span></li>)}</ul>
              <ul className="space-y-0.5">{mandate.steps.map((s) => <li key={s.id}>[{s.state}] {s.title}</li>)}</ul>
            </>
          )}
        </section>
      )}
      {tab === 'evidence' && (
        <section aria-label="Evidence" className="space-y-1 text-sm">
          {note.urls.map((u) => <a key={u} href={u} target="_blank" rel="noreferrer" className="block truncate text-accent hover:underline">{u}</a>)}
          {evidence.length === 0 && note.urls.length === 0 ? <div className="text-muted">No links, runs or documents yet.</div> : evidence.map((e) => <div key={e.id}><span className="text-xs text-muted">{e.kind}</span> {e.text}</div>)}
        </section>
      )}
      {tab === 'chats' && (
        <section aria-label="Chats" className="space-y-1 text-sm">
          {conversations.length === 0 ? <div className="text-muted">No chats yet.</div> : conversations.map((c) => (
            <div key={`${c.session}${c.role}`}><Link to="/chat/$sid" params={{ sid: c.session }} className="underline">{c.role}{c.is_primary ? ' (main)' : ''}</Link> <span className="text-xs text-muted">since {c.since.slice(0, 10)}{c.until ? `, left ${c.until.slice(0, 10)}` : ''}</span></div>
          ))}
        </section>
      )}
      {tab === 'audit' && (
        <section aria-label="Audit" className="space-y-2 text-sm">
          <div>Timeline check: {chain.ok ? 'every entry verifies' : 'a broken entry was found'} ({chain.count ?? entries.length} entries). This week: {cost.calls} model calls, ${cost.cost_usd.toFixed(2)}.</div>
          <a className={buttonClass('outline', 'sm', 'no-underline')} href={`/api/threads/${t.ref}/export?fmt=markdown`} target="_blank" rel="noreferrer">Export (Markdown)</a>
          <ul className="space-y-1">
            {entries.filter((e) => e.kind === 'capture' && e.text !== '[erased]').map((e) => (
              <li key={e.id} className="flex items-center gap-2"><span className="min-w-0 flex-1 truncate text-xs text-muted">#{e.id} {e.text}</span>
                <Button size="sm" variant="ghost" aria-label={`Erase entry ${e.id}`} disabled={erase.isPending} onClick={() => erase.mutate({ ref: t.ref, id: e.id }, { onError: fail('Could not erase') })}>Erase</Button></li>
            ))}
          </ul>
        </section>
      )}
    </Page>
  );
}

export function ThreadRoute() {
  const { ref } = useParams({ strict: false }) as { ref?: string };
  return ref ? <ThreadDetailPage threadRef={ref} /> : null;
}
