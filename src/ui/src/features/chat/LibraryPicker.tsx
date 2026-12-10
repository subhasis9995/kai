import { Loader2 } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useBlogPosts } from '@/api/blogHooks';
import { errorMessage } from '@/api/client';
import { useNotes } from '@/api/noteHooks';
import { useResearchReports } from '@/api/researchHooks';
import { type ShareKind, useShareToChat } from '@/api/shareHooks';
import { useStudyCourses } from '@/api/studyHooks';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';
import { LIBRARY_KINDS, kindInfo } from './libraryItems';

interface Item {
  kind: ShareKind;
  id: string;
  title: string;
  status: string;
  updated: string;
}

/**
 * "From Kai…": pick a research report, study course, blog post or note and attach its full text to this chat.
 * With no chat yet the share endpoint creates one, and `onShared` hands its id back so the page can open it.
 */
export function LibraryPicker({ open, onOpenChange, sessionId, onShared }: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  sessionId: string | null;
  onShared?: (sid: string) => void;
}) {
  const research = useResearchReports();
  const courses = useStudyCourses();
  const blog = useBlogPosts();
  const notes = useNotes();
  const share = useShareToChat();
  const toast = useUi((s) => s.toast);
  const [q, setQ] = useState('');
  const [kind, setKind] = useState<ShareKind | 'all'>('all');
  const [active, setActive] = useState(0);

  const all = useMemo<Item[]>(() => {
    const out: Item[] = [];
    research.data?.reports.forEach((r) => out.push({ kind: 'research', id: r.id, title: r.title || r.topic, status: r.status, updated: r.updated_at }));
    courses.data?.courses.forEach((c) => out.push({ kind: 'study', id: c.id, title: c.title || c.topic, status: c.status, updated: c.updated }));
    blog.data?.posts.forEach((p) => out.push({ kind: 'blog', id: p.id, title: p.title || p.topic, status: p.status, updated: p.updated_at }));
    notes.data?.notes.forEach((n) => out.push({ kind: 'note', id: n.id, title: n.title, status: n.status, updated: n.updated_at }));
    return out.sort((a, b) => (b.updated || '').localeCompare(a.updated || ''));
  }, [research.data, courses.data, blog.data, notes.data]);

  const needle = q.trim().toLowerCase();
  const items = all.filter((i) => (kind === 'all' || i.kind === kind) && (!needle || i.title.toLowerCase().includes(needle))).slice(0, 50);
  const cur = Math.min(active, Math.max(items.length - 1, 0));
  const loading = research.isLoading || courses.isLoading || blog.isLoading || notes.isLoading;

  const pick = (it: Item) => {
    if (share.isPending) return;
    share.mutate(
      { kind: it.kind, ref: it.id, ...(sessionId ? { session: sessionId } : {}) },
      {
        onSuccess: (d) => {
          toast({ title: d.duplicate ? 'Already attached' : 'Attached to chat', body: it.title, kind: d.duplicate ? 'info' : 'success' });
          onShared?.(d.session_id);
          onOpenChange(false);
        },
        onError: (e) => toast({ title: 'Could not attach', body: errorMessage(e), kind: 'error' }),
      },
    );
  };

  const filters: { kind: ShareKind | 'all'; label: string }[] = [{ kind: 'all', label: 'All' }, ...LIBRARY_KINDS.map((k) => ({ kind: k.kind, label: k.plural }))];

  return (
    <Dialog open={open} onOpenChange={onOpenChange} title="Attach from Kai" description="Add a research report, course, blog post or note to this chat. Its full text grounds the answers.">
      <Input
        autoFocus
        role="combobox"
        aria-expanded
        aria-controls="library-list"
        aria-activedescendant={items[cur] ? `lib-${items[cur].kind}-${items[cur].id}` : undefined}
        aria-label="Search your library"
        placeholder="Search research, courses, posts and notes…"
        value={q}
        onChange={(e) => {
          setQ(e.target.value);
          setActive(0);
        }}
        onKeyDown={(e) => {
          if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && items.length) {
            e.preventDefault();
            setActive((i) => (e.key === 'ArrowDown' ? (i + 1) % items.length : (i - 1 + items.length) % items.length));
          } else if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
            e.preventDefault();
            const it = items[cur];
            if (it) pick(it);
          }
        }}
      />
      <div role="group" aria-label="Filter by kind" className="mt-2 flex flex-wrap gap-1.5">
        {filters.map((f) => (
          <button
            key={f.kind}
            type="button"
            aria-pressed={kind === f.kind}
            onClick={() => {
              setKind(f.kind);
              setActive(0);
            }}
            className={cn('cursor-pointer rounded-full border px-3 py-0.5 text-xs', kind === f.kind ? 'border-accent bg-accent text-accent-fg' : 'border-line bg-panel text-fg hover:bg-bg')}
          >
            {f.label}
          </button>
        ))}
      </div>
      <ul id="library-list" role="listbox" aria-label="Library items" className="mt-2 max-h-[45vh] overflow-auto">
        {loading && !all.length && (
          <li className="flex items-center gap-2 p-3 text-sm text-muted">
            <Loader2 size={14} className="animate-spin" aria-hidden /> Loading…
          </li>
        )}
        {!loading && !items.length && <li className="p-3 text-sm text-muted">{all.length ? 'No matches' : 'Nothing in your library yet'}</li>}
        {items.map((it, i) => {
          const k = kindInfo(it.kind);
          const Icon = k.icon;
          return (
            <li key={`${it.kind}-${it.id}`} id={`lib-${it.kind}-${it.id}`} role="option" aria-selected={i === cur} aria-label={`${k.label}: ${it.title}`}>
              <button
                type="button"
                tabIndex={-1}
                disabled={share.isPending}
                onMouseEnter={() => setActive(i)}
                onClick={() => pick(it)}
                className={cn('flex w-full cursor-pointer items-center gap-2 rounded-lg px-3 py-2 text-left text-sm disabled:cursor-wait', i === cur ? 'bg-accent/15' : 'hover:bg-accent/10')}
              >
                <Icon size={14} className="shrink-0 text-accent" aria-hidden />
                <span className="w-20 shrink-0 text-xs uppercase text-muted">{k.label}</span>
                <span className="min-w-0 flex-1 truncate">{it.title}</span>
                {it.status && <span className="shrink-0 text-xs text-muted">{it.status.replace(/_/g, ' ')}</span>}
                {share.isPending && share.variables?.ref === it.id && <Loader2 size={13} className="shrink-0 animate-spin" aria-label="Attaching" />}
              </button>
            </li>
          );
        })}
      </ul>
    </Dialog>
  );
}
