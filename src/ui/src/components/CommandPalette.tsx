import { useNavigate } from '@tanstack/react-router';
import { useEffect, useState } from 'react';
import { streamChat } from '@/api/chatStream';
import { errorMessage, post } from '@/api/client';
import { useSearch } from '@/api/hooks';
import { useAddNote } from '@/api/noteHooks';
import { useStartResearch } from '@/api/researchHooks';
import { useStartCourse } from '@/api/studyHooks';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

const GO: Record<string, string> = { gt: '/today', gc: '/chat', ga: '/archive', gm: '/memory', gs: '/search', gu: '/usage' };

/** Every page the palette can open, including the ones that are not in the sidebar (reachable from here or Apps). */
const PAGES: { to: string; label: string; keywords?: string }[] = [
  { to: '/today', label: 'Today', keywords: 'home dashboard' },
  { to: '/chat', label: 'Chat', keywords: 'ask conversation' },
  { to: '/activity', label: 'Activity', keywords: 'approvals needs you reviews inbox log history' },
  { to: '/threads', label: 'Threads', keywords: 'notes goals plans capture' },
  { to: '/study', label: 'Study', keywords: 'course learn' },
  { to: '/research', label: 'Research', keywords: 'report deep' },
  { to: '/build', label: 'Build', keywords: 'app develop bmad' },
  { to: '/blog', label: 'Blog', keywords: 'post write' },
  { to: '/mail', label: 'Mail', keywords: 'email' },
  { to: '/calendar', label: 'Calendar', keywords: 'agenda events' },
  { to: '/documents', label: 'Documents', keywords: 'docs files' },
  { to: '/todo', label: 'To-do', keywords: 'todo tasks list' },
  { to: '/tasks', label: 'Tasks', keywords: 'jobs runs' },
  { to: '/routines', label: 'Routines', keywords: 'schedule automation' },
  { to: '/watches', label: 'Watches', keywords: 'monitor alerts' },
  { to: '/computer', label: 'Computer', keywords: 'desktop terminal' },
  { to: '/apps', label: 'Apps & Tools', keywords: 'connectors integrations' },
  { to: '/archive', label: 'Archive', keywords: 'cards' },
  { to: '/search', label: 'Search', keywords: 'find' },
  { to: '/settings/memory', label: 'Memory', keywords: 'settings remember' },
  { to: '/settings/skills', label: 'Skills', keywords: 'settings' },
  { to: '/settings/lessons', label: 'Lessons', keywords: 'settings' },
  { to: '/usage', label: 'Usage', keywords: 'tokens cost budget audit health' },
  { to: '/settings', label: 'Settings', keywords: 'preferences' },
];

/** The title of the page at `pathname` (longest matching route), for the phone top bar. */
export function pageTitle(pathname: string): string {
  let best: { to: string; label: string } | undefined;
  for (const p of PAGES) {
    if ((pathname === p.to || pathname.startsWith(`${p.to}/`)) && (!best || p.to.length > best.to.length)) best = p;
  }
  if (best) return best.label;
  if (pathname.startsWith('/reviews') || pathname.startsWith('/inbox')) return 'Activity';
  const seg = pathname.split('/').filter(Boolean)[0] ?? '';
  return seg ? seg.charAt(0).toUpperCase() + seg.slice(1).replace(/-/g, ' ') : 'Kai';
}

interface Row {
  key: string;
  label: string;
  text: string;
  action: () => void;
}

const uuid = () => (typeof crypto !== 'undefined' && 'randomUUID' in crypto ? crypto.randomUUID() : `c${Date.now()}${Math.random().toString(16).slice(2)}`);

/** Ctrl+K / "/": go to any page, search, or capture (note, ask Kai, research, study) straight from the typed text. */
export function CommandPalette() {
  const open = useUi((s) => s.paletteOpen);
  const setOpen = useUi((s) => s.setPaletteOpen);
  const toast = useUi((s) => s.toast);
  const navigate = useNavigate();
  const [q, setQ] = useState('');
  const [debounced, setDebounced] = useState('');
  const [active, setActive] = useState(0);
  const { data } = useSearch(debounced);
  const addNote = useAddNote();
  const startResearch = useStartResearch();
  const startCourse = useStartCourse();

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 200);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => setActive(0), [q, data]);

  useEffect(() => {
    let seq = '';
    let timer: ReturnType<typeof setTimeout> | undefined;
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement | null;
      const typing = !!el && (['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.isContentEditable);
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen(!useUi.getState().paletteOpen);
        return;
      }
      if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === '/') {
        e.preventDefault();
        setOpen(true);
        return;
      }
      seq += e.key;
      clearTimeout(timer);
      timer = setTimeout(() => (seq = ''), 900);
      const to = GO[seq];
      if (to) {
        seq = '';
        void navigate({ to });
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [navigate, setOpen]);

  const close = () => {
    setOpen(false);
    setQ('');
  };
  const go = (to: string, params?: Record<string, string>) => {
    close();
    void navigate({ to, params } as never);
  };
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });

  const askKai = async (text: string) => {
    close();
    try {
      const { id } = await post<{ id: string }>('/api/chat/sessions');
      let opened = false;
      const openChat = () => {
        if (opened) return;
        opened = true;
        void navigate({ to: '/chat/$sid', params: { sid: id } });
      };
      // The turn runs on the server; open the chat once it has the message so the page re-attaches to the live reply.
      const fallback = setTimeout(openChat, 1500);
      void streamChat(id, text, uuid(), () => {
        clearTimeout(fallback);
        openChat();
      }).catch((e: unknown) => {
        clearTimeout(fallback);
        fail('Could not ask Kai')(e);
      });
      toast({ title: 'Asked Kai', body: text, kind: 'success' });
    } catch (e) {
      fail('Could not start a chat')(e);
    }
  };

  const t = q.trim();
  const rows: Row[] = [];
  const needle = t.toLowerCase();
  const pages = needle ? PAGES.filter((p) => `${p.label} ${p.keywords ?? ''}`.toLowerCase().includes(needle)) : PAGES;
  if (t) {
    pages.slice(0, 5).forEach((p) => rows.push({ key: `go${p.to}`, label: 'Go to', text: p.label, action: () => go(p.to) }));
    rows.push({ key: 'ask', label: 'Ask Kai', text: t, action: () => void askKai(t) });
    rows.push({
      key: 'note',
      label: 'New note',
      text: t,
      action: () => {
        close();
        addNote.mutate({ title: t }, { onSuccess: () => toast({ title: 'Note saved', body: t, kind: 'success' }), onError: fail('Could not save the note') });
      },
    });
    rows.push({
      key: 'research',
      label: 'Research',
      text: t,
      action: () => {
        close();
        startResearch.mutate(
          { topic: t },
          {
            onSuccess: (r) => {
              toast({ title: 'Research started', body: r.title || t, kind: 'success' });
              void navigate({ to: '/research/$reportId', params: { reportId: r.id } });
            },
            onError: fail('Could not start research'),
          },
        );
      },
    });
    rows.push({
      key: 'study',
      label: 'Study',
      text: t,
      action: () => {
        close();
        startCourse.mutate(
          { text: t },
          {
            onSuccess: (o) => {
              const started = (o.outcome === 'started' || o.outcome === 'existing') && o.id;
              toast({ title: started ? 'Course started' : 'Study needs a reply', body: o.message || o.title || t, kind: started ? 'success' : 'info' });
              if (started) void navigate({ to: '/study/$courseId', params: { courseId: o.id! } });
              else void navigate({ to: '/study' });
            },
            onError: fail('Could not start the course'),
          },
        );
      },
    });
    rows.push({ key: 'search', label: 'Search', text: `Everything for “${t}”`, action: () => {
        close();
        void navigate({ to: '/search', search: { q: t } });
      },
    });
  } else {
    pages.forEach((p) => rows.push({ key: `go${p.to}`, label: 'Go to', text: p.label, action: () => go(p.to) }));
  }
  if (debounced) {
    data?.cards.slice(0, 4).forEach((c, i) => rows.push({ key: `card${i}`, label: 'Card', text: String(c.title), action: () => go('/archive') }));
    data?.memories.slice(0, 4).forEach((m, i) => rows.push({ key: `mem${i}`, label: 'Memory', text: String(m.text), action: () => go('/memory') }));
    data?.chats.slice(0, 4).forEach((c, i) => rows.push({ key: `chat${i}`, label: 'Chat', text: String(c.snippet), action: () => go('/chat/$sid', { sid: String(c.session) }) }));
    data?.tasks.slice(0, 4).forEach((k, i) => rows.push({ key: `task${i}`, label: 'Task', text: `#${String(k.id)} ${String(k.message)}`, action: () => go('/tasks/$id', { id: String(k.id) }) }));
  }
  const cur = Math.min(active, Math.max(rows.length - 1, 0));

  return (
    <Dialog open={open} onOpenChange={setOpen} title="Go, search or capture">
      <Input
        autoFocus
        role="combobox"
        aria-expanded
        aria-controls="palette-list"
        aria-activedescendant={rows[cur] ? `palette-${rows[cur].key}` : undefined}
        aria-label="Search pages, cards, memory, chats and tasks, or type to capture"
        placeholder="Go to a page, search, or type a note / question…"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            if (rows.length) setActive((i) => (e.key === 'ArrowDown' ? (i + 1) % rows.length : (i - 1 + rows.length) % rows.length));
          } else if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
            e.preventDefault();
            rows[cur]?.action();
          }
        }}
      />
      <ul id="palette-list" role="listbox" aria-label="Results" className="mt-2.5 max-h-[50vh] space-y-0.5 overflow-auto pr-0.5">
        {rows.map((r, i) => (
          <li key={r.key} id={`palette-${r.key}`} role="option" aria-selected={i === cur} aria-label={`${r.label}: ${r.text}`}>
            <button
              type="button"
              tabIndex={-1}
              className={cn(
                'relative flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-3 py-2 text-left text-sm transition-colors duration-100',
                i === cur
                  ? 'bg-accent-subtle text-fg font-medium before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full before:bg-accent'
                  : 'hover:bg-fg/[0.05]',
              )}
              onMouseEnter={() => setActive(i)}
              onClick={r.action}
            >
              <em className={cn('w-16 shrink-0 text-xs font-medium not-italic', i === cur ? 'text-accent' : 'text-muted')}>{r.label}</em>
              <span className="truncate">{r.text}</span>
            </button>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex items-center justify-between border-t border-line/70 pt-2.5 text-xs text-muted">
        <div className="flex items-center gap-3">
          <span className="flex items-center gap-1"><kbd className="kbd">↑</kbd><kbd className="kbd">↓</kbd> navigate</span>
          <span className="flex items-center gap-1"><kbd className="kbd">↵</kbd> select</span>
        </div>
        <span className="flex items-center gap-1"><kbd className="kbd">esc</kbd> close</span>
      </div>
    </Dialog>
  );
}
