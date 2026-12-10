import { Link } from '@tanstack/react-router';
import { CalendarDays } from 'lucide-react';
import { useMemo } from 'react';
import { MiniSection } from './MiniSection';
import { useEvents, useGoogleStatus } from '@/api/googleHooks';
import { eventDay, eventTime } from '@/routes/Calendar';

/** Compact "next few events" block for Today's Day tile (E-CAL1); reuses the same /api/google/calendar hook the
 * full Calendar page uses - no new backend endpoint. Links out to /calendar for the week view. */
export function AgendaWidget() {
  const g = useGoogleStatus();
  const ok = !!g.data?.connected && !!g.data.scopes.includes('calendar.read');
  const { start, end } = useMemo(() => {
    const now = new Date();
    const later = new Date(now);
    later.setDate(later.getDate() + 3);
    return { start: now.toISOString(), end: later.toISOString() };
  }, []);
  const ev = useEvents(start, end, ok);

  if (g.isLoading) return null;
  if (!ok)
    return (
      <p className="flex items-center gap-1.5 px-1 text-xs text-muted">
        <CalendarDays size={13} /> Connect Google Calendar to see your agenda.
        <Link to="/settings/connections" className="font-medium underline">
          Connect
        </Link>
      </p>
    );

  const upcoming = (ev.data?.events ?? [])
    .slice()
    .sort((a, b) => eventDay(a).localeCompare(eventDay(b)) || eventTime(a).localeCompare(eventTime(b)))
    .slice(0, 3);

  return (
    <MiniSection icon={<CalendarDays size={13} />} title="Agenda" count={upcoming.length} to="/calendar" linkLabel="Open calendar">
      {ev.isLoading ? (
        <div className="text-xs text-muted">Loading…</div>
      ) : upcoming.length ? (
        <ul className="space-y-1">
          {upcoming.map((e) => (
            <li key={e.id} className="flex items-baseline gap-2 text-xs">
              <span className="w-20 shrink-0 truncate text-muted tabular-nums">{eventTime(e)}</span>
              <span className="truncate font-medium text-fg">{e.summary}</span>
            </li>
          ))}
        </ul>
      ) : (
        <div className="text-xs text-muted">Nothing in the next 3 days.</div>
      )}
    </MiniSection>
  );
}
