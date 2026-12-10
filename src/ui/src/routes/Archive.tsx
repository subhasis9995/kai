import { useEffect, useState } from 'react';
import { useCardDays, useCards } from '@/api/hooks';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { CardGroups } from '@/features/cards/CardItem';
import { cn } from '@/lib/cn';
import { prettyDay } from '@/lib/format';

export function Archive() {
  const days = useCardDays();
  const [day, setDay] = useState<string | null>(null);
  const [q, setQ] = useState('');
  const [dq, setDq] = useState('');
  useEffect(() => {
    const t = setTimeout(() => setDq(q.trim()), 250);
    return () => clearTimeout(t);
  }, [q]);
  const first = days.data?.days[0]?.day ?? null;
  const active = day ?? first;
  const cards = useCards(dq ? { q: dq } : { day: active ?? undefined });
  const enabled = dq || active;

  return (
    <Page title="Archive" actions={<Input aria-label="Search all days" className="w-64 max-w-full" placeholder="Search all days…" value={q} onChange={(e) => setQ(e.target.value)} />}>
      <div className="grid grid-cols-[220px_minmax(0,1fr)] gap-4 max-md:grid-cols-1">
        <nav aria-label="Days" className="max-h-[75vh] overflow-auto">
          {days.isLoading && <Skeleton variant="line" count={6} />}
          {days.data?.days.length === 0 && <p className="p-2 text-sm text-muted">No saved days yet. Your daily cards will collect here.</p>}
          {days.data?.days.map((d) => (
            <button
              key={d.day}
              aria-current={d.day === active && !dq ? 'date' : undefined}
              onClick={() => {
                setQ('');
                setDay(d.day);
              }}
              className={cn('mb-1 flex w-full cursor-pointer items-center justify-between rounded-lg border border-transparent px-2.5 py-2 text-left text-sm hover:border-line focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent', d.day === active && !dq && 'border-accent bg-panel')}
            >
              <span>{d.day}</span>
              {d.unread > 0 ? <b className="rounded-full bg-accent px-1.5 text-xs text-accent-fg">{d.unread}</b> : <span className="text-xs text-muted">{d.count}</span>}
            </button>
          ))}
        </nav>
        <div>
          {enabled && (
            <h2 className="mb-2 text-base font-semibold">
              {dq ? `${cards.data?.cards.length ?? 0} result(s) for “${dq}”` : prettyDay(active as string)}
            </h2>
          )}
          {cards.isLoading && enabled ? <Skeleton variant="card" count={4} /> : cards.error ? <ErrorState error={cards.error} /> : <CardGroups cards={cards.data?.cards ?? []} empty={dq ? 'No matches.' : 'Pick a day.'} />}
        </div>
      </div>
    </Page>
  );
}
