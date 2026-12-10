import { Link, useNavigate, useSearch as useRouteSearch } from '@tanstack/react-router';
import { useEffect, useState } from 'react';
import { useSearch } from '@/api/hooks';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, Skeleton } from '@/components/ui/states';

function Section({ title, count, children }: { title: string; count: number; children: React.ReactNode }) {
  if (!count) return null;
  return (
    <section className="mt-4">
      <h2 className="mb-1 text-xs uppercase tracking-wider text-muted">
        {title} ({count})
      </h2>
      <div className="space-y-1.5">{children}</div>
    </section>
  );
}
const row = 'block rounded-xl border border-line bg-panel px-3 py-2 text-sm';

/** One hit from the newer sources (goals, notes, research, study, blog, documents): the backend gives the route to open. */
interface SearchHit {
  kind: string;
  id: string | number;
  title: string;
  snippet: string;
  open: string;
}
const KIND_LABEL: Record<string, string> = {
  goal: 'Goal',
  note: 'Note',
  research: 'Research',
  study: 'Course',
  blog: 'Blog',
  document: 'Document',
};
const KIND_ORDER = ['goal', 'note', 'research', 'study', 'blog', 'document'];

function KindBadge({ kind }: { kind: string }) {
  return (
    <span className="mr-2 inline-block rounded-full border border-line px-2 py-0.5 text-xs text-muted">
      {KIND_LABEL[kind] ?? kind}
    </span>
  );
}

function HitRow({ h }: { h: SearchHit }) {
  return (
    // `open` comes from the server as an app path ('/research/r1'); the router's basepath is added by Link
    <Link to={h.open} className={row} data-kind={h.kind}>
      <KindBadge kind={h.kind} />
      <b>{h.title || '(untitled)'}</b>
      {h.snippet && <div className="text-muted">{h.snippet}</div>}
    </Link>
  );
}

export function SearchPage() {
  const { q: initial = '' } = useRouteSearch({ strict: false }) as { q?: string };
  const navigate = useNavigate();
  const [q, setQ] = useState(initial);
  const [dq, setDq] = useState(initial);
  useEffect(() => {
    const t = setTimeout(() => {
      setDq(q.trim());
      void navigate({ to: '/search', search: q.trim() ? { q: q.trim() } : {}, replace: true });
    }, 250);
    return () => clearTimeout(t);
  }, [q, navigate]);
  const r = useSearch(dq);
  const d = r.data;
  const hits = ((d?.results as SearchHit[] | undefined) ?? [])
    .slice()
    .sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind));
  return (
    <Page title="Search" width="read">
      <Input autoFocus aria-label="Search" placeholder="Search goals, notes, research, courses, blogs, documents, chats…" value={q} onChange={(e) => setQ(e.target.value)} />
      {r.isLoading && dq && <Skeleton variant="line" count={4} className="mt-4" />}
      {d && d.total === 0 && <Empty title="No matches." hint="Try fewer or different words." />}
      {d && (
        <>
          <Section title="Goals, notes and work" count={hits.length}>
            {hits.map((h) => (
              <HitRow key={`${h.kind}:${String(h.id)}`} h={h} />
            ))}
          </Section>
          <Section title="Cards" count={d.cards.length}>
            {d.cards.map((c) => (
              <Link key={String(c.id)} to="/archive" className={row}>
                <b>{String(c.title)}</b> <span className="text-xs text-muted">{String(c.day)} · {String(c.kind)}</span>
                <div className="text-muted">{String(c.snippet)}</div>
              </Link>
            ))}
          </Section>
          <Section title="Memory" count={d.memories.length}>
            {d.memories.map((m) => (
              <Link key={String(m.id)} to="/settings/memory" className={row}>
                {String(m.text)} <span className="text-xs text-muted">{String(m.kind)}</span>
              </Link>
            ))}
          </Section>
          <Section title="Chats" count={d.chats.length}>
            {d.chats.map((c) => (
              <Link key={String(c.id)} to="/chat/$sid" params={{ sid: String(c.session) }} className={row}>
                <b>{String(c.title)}</b> <span className="text-xs text-muted">{String(c.role)}</span>
                <div className="text-muted">{String(c.snippet)}</div>
              </Link>
            ))}
          </Section>
          <Section title="Tasks" count={d.tasks.length}>
            {d.tasks.map((t) => (
              <Link key={String(t.id)} to="/tasks/$id" params={{ id: String(t.id) }} className={row}>
                <b>#{String(t.id)}</b> <span className="text-xs text-muted">{String(t.status)}</span>
                <div className="text-muted">{String(t.message)}</div>
              </Link>
            ))}
          </Section>
        </>
      )}
    </Page>
  );
}
