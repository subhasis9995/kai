import { Link } from '@tanstack/react-router';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';
import { useMemo, useState } from 'react';
import { useEvents, useGoogleStatus, type CalEvent } from '@/api/googleHooks';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';

export function startOfWeek(d: Date): Date {
  const x = new Date(d);
  x.setHours(0, 0, 0, 0);
  x.setDate(x.getDate() - ((x.getDay() + 6) % 7)); // Monday
  return x;
}
const addDays = (d: Date, n: number) => {
  const x = new Date(d);
  x.setDate(x.getDate() + n);
  return x;
};
export const dayKey = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export function eventDay(e: CalEvent): string {
  return (e.start.dateTime ?? e.start.date ?? '').slice(0, 10);
}
export function eventTime(e: CalEvent): string {
  if (!e.start.dateTime) return 'All day';
  const f = (s: string) => s.slice(11, 16);
  return `${f(e.start.dateTime)}–${f(e.end.dateTime ?? e.start.dateTime)}`;
}

export function CalendarPage() {
  const g = useGoogleStatus();
  const [week, setWeek] = useState(() => startOfWeek(new Date()));
  const start = week.toISOString();
  const end = addDays(week, 7).toISOString();
  const ok = !!g.data?.connected && !!g.data.scopes.includes('calendar.read');
  const ev = useEvents(start, end, ok);
  const days = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(week, i)), [week]);
  if (g.isLoading)
    return (
      <Page title="Calendar">
        <Skeleton variant="tile" count={3} />
      </Page>
    );
  if (!ok)
    return (
      <Page title="Calendar">
        <Empty icon={<CalendarDays size={20} />} title="Google Calendar is not connected" hint="Connect Google and allow reading your calendar." action={<Link to="/settings/connections" className={buttonClass('primary', 'sm', 'no-underline')}>Open connectors</Link>} />
      </Page>
    );
  const today = dayKey(new Date());
  return (
    <Page
      title="Calendar"
      subtitle={`${week.toLocaleDateString(undefined, { day: 'numeric', month: 'short' })} – ${addDays(week, 6).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}`}
      actions={
        <>
        <Button size="icon" aria-label="Previous week" onClick={() => setWeek(addDays(week, -7))}>
          <ChevronLeft size={16} />
        </Button>
        <Button size="sm" onClick={() => setWeek(startOfWeek(new Date()))}>
          This week
        </Button>
        <Button size="icon" aria-label="Next week" onClick={() => setWeek(addDays(week, 7))}>
          <ChevronRight size={16} />
        </Button>
        </>
      }
    >
      {ev.isLoading ? (
        <Skeleton variant="tile" count={6} />
      ) : ev.error ? (
        <ErrorState error={ev.error} retry={() => void ev.refetch()} />
      ) : (
        <div className="grid gap-2 md:grid-cols-7">
          {days.map((d) => {
            const k = dayKey(d);
            const items = (ev.data?.events ?? []).filter((e) => eventDay(e) === k);
            return (
              <Card key={k} className={k === today ? 'border-accent p-2' : 'p-2'} aria-label={d.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}>
                <div className="mb-1 text-xs font-semibold">{d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric' })}</div>
                {items.length ? (
                  <ul className="space-y-1">
                    {items.map((e) => (
                      <li key={e.id} className="rounded-lg bg-accent/10 px-1.5 py-1 text-xs">
                        <div className="text-muted">{eventTime(e)}</div>
                        <div className="font-medium">{e.summary}</div>
                        {e.location && <div className="text-muted">{e.location}</div>}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <div className="text-xs text-muted">Free</div>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </Page>
  );
}
