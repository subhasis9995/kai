import { Link } from '@tanstack/react-router';
import { Pause, Play } from 'lucide-react';
import { useState } from 'react';
import { usePause } from '@/api/agentHooks';
import { elapsedSeconds, formatSeconds, useCancelWork } from '@/api/workHooks';
import { useTick } from '@/features/work/WorkCard';
import { AVATAR_COLORS, useActivity, useIdentity, type ActivityItem } from '@/api/uxHooks';
import { errorMessage } from '@/api/client';
import { ReviewCard } from '@/features/reviews/ReviewCard';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

/* Motion means work: the dot is still unless something is running (UI-7). Only "working" pulses and glows. */
const TONE: Record<string, string> = {
  idle: 'bg-ok',
  working: 'bg-accent animate-pulse shadow-[0_0_8px_2px_var(--color-accent-glow)]',
  needs_you: 'bg-warn',
  paused: 'bg-bad',
};

/** One running job in the dock: title, step, live elapsed time, progress bar and a Cancel that goes to whichever service owns it. */
function RunningRow({ r, close }: { r: ActivityItem; close: () => void }) {
  const cancel = useCancelWork();
  const now = useTick(true);
  const secs = elapsedSeconds(r.started, null, now);
  return (
    <div className="mb-1 rounded-lg border border-line px-2.5 py-1.5 text-sm" data-testid={`dock-run-${r.source ?? r.kind}-${r.id}`}>
      <div className="flex items-center gap-2">
        <Link to={r.link} onClick={close} className="min-w-0 flex-1 truncate no-underline">{r.title}</Link>
        <Badge tone="accent">{r.kind}</Badge>
        {secs !== null && <span className="font-mono text-xs tabular-nums text-muted">{formatSeconds(secs)}</span>}
      </div>
      {r.step && <div className="truncate text-xs text-muted">{r.step}</div>}
      {r.progress != null && <div className="mt-1 h-1 overflow-hidden rounded-full bg-fg/10"><div className="h-full rounded-full bg-accent transition-[width] duration-700" style={{ width: `${Math.max(4, Math.round(r.progress * 100))}%` }} /></div>}
      {r.cancel && r.source && (
        <Button size="sm" variant="ghost" className="mt-1" disabled={cancel.isPending} onClick={() => cancel.mutate({ source: r.source ?? '', id: r.id })}>Cancel</Button>
      )}
    </div>
  );
}

/** Always-visible status: what the assistant is doing right now, or what it needs from you. Click for the Activity sheet.
 * `inline` = the card in the desktop sidebar footer; otherwise the compact pill in the phone top bar. */
export function AgentDock({ inline = false }: { inline?: boolean }) {
  const a = useActivity();
  const id = useIdentity();
  const pause = usePause();
  const toast = useUi((s) => s.toast);
  const [open, setOpen] = useState(false);
  // The dock must never break a page: ignore any answer that is not the expected shape.
  const act = a.data && Array.isArray(a.data.running) && Array.isArray(a.data.reviews) && Array.isArray(a.data.needs_you) && Array.isArray(a.data.receipts) ? a.data : undefined;
  const name = typeof id.data?.name === 'string' ? id.data.name : 'Kai';
  const status = act?.status ?? 'idle';
  return (
    <>
      <button
        aria-label={`${name}: ${act?.headline ?? 'Ready'}. Open activity`}
        className={cn(
          'group flex cursor-pointer items-center gap-2.5 border text-sm transition-[color,background-color,border-color,box-shadow] duration-150 ease-out',
          inline
            ? 'w-full rounded-lg border-side-border bg-side-hi/65 px-2.5 py-2 text-side-strong shadow-[inset_0_1px_0_rgb(255_255_255/0.04)] hover:border-side-accent/45 hover:bg-side-hi max-md:hidden'   // desktop: lives in the sidebar, never covers the composer
            : 'glass h-9 max-w-[13rem] rounded-full border-line py-1 pl-1 pr-3 text-fg shadow-xs hover:border-accent/50',   // phone: in the top bar
        )}
        onClick={() => setOpen(true)}
      >
        <span
          className={cn(
            'grid shrink-0 place-items-center rounded-md text-base ring-1 transition-transform duration-150 group-hover:scale-105',
            inline ? 'h-7 w-7 ring-side-border' : 'h-7 w-7 rounded-full ring-line',
            status === 'working' && 'ring-side-accent/60',
          )}
          style={{ background: AVATAR_COLORS[(id.data?.color as string) ?? 'sky'] ?? AVATAR_COLORS['sky'] }}
          aria-hidden
        >
          {typeof id.data?.avatar === 'string' ? id.data.avatar : '🪁'}
        </span>
        <span className="min-w-0 flex-1 truncate text-left text-xs font-medium">{act?.headline ?? 'Ready'}</span>
        <span className={cn('h-2 w-2 shrink-0 rounded-full', TONE[status] ?? TONE.idle)} aria-hidden data-testid="dock-dot" data-status={status} />
      </button>
      <Dialog open={open} onOpenChange={setOpen} title={`${name}'s activity`} description={act?.paused ? `Paused${act.reason ? `: ${act.reason}` : ''}` : undefined}>
        <div className="max-h-[70vh] space-y-3 overflow-auto pr-1" aria-label="Activity sheet">
          <div className="flex items-center gap-2">
            <Badge tone={status === 'needs_you' ? 'warn' : status === 'paused' ? 'bad' : status === 'working' ? 'accent' : 'ok'}>{status.replace('_', ' ')}</Badge>
            <Button
              size="sm"
              className="ml-auto"
              variant={act?.paused ? 'primary' : 'danger'}
              disabled={pause.isPending}
              onClick={() => pause.mutate(!act?.paused, { onError: (e) => toast({ title: 'Failed', body: errorMessage(e), kind: 'error' }) })}
            >
              {act?.paused ? <Play size={13} /> : <Pause size={13} />} {act?.paused ? 'Resume' : 'Pause'}
            </Button>
          </div>
          <section aria-label="Needs you">
            <h3 className="mb-1 text-sm font-semibold">Needs you</h3>
            {act?.reviews.length ? act.reviews.map((r) => <ReviewCard key={r.id} review={r} compact />) : null}
            {act?.needs_you.filter((n) => n.kind !== 'review').map((n) => (
              <Link key={`${n.kind}-${n.id}`} to={n.link} onClick={() => setOpen(false)} className="mb-1 block rounded-lg border border-warn/40 px-2.5 py-1.5 text-sm no-underline">
                {n.title} <span className="text-xs text-muted">({n.kind})</span>
              </Link>
            ))}
            {!act?.needs_you.length && <p className="text-sm text-muted">Nothing is waiting for you.</p>}
          </section>
          <section aria-label="Running now">
            <h3 className="mb-1 text-sm font-semibold">Running now</h3>
            {act?.running.length ? act.running.map((r) => <RunningRow key={`${r.kind}-${r.id}`} r={r} close={() => setOpen(false)} />) : <p className="text-sm text-muted">Idle.</p>}
            {act?.recent?.length ? (
              <div className="mt-2" aria-label="Just finished">
                <h4 className="mb-1 text-xs font-medium text-muted">Just finished</h4>
                {act.recent.map((r) => (
                  <Link key={`${r.kind}-${r.id}`} to={r.link} onClick={() => setOpen(false)} className="mb-1 flex items-center gap-2 rounded-lg border border-line px-2.5 py-1 text-xs no-underline">
                    <Badge tone={r.status === 'done' ? 'ok' : r.status === 'failed' ? 'bad' : 'neutral'}>{r.status}</Badge>
                    <span className="min-w-0 flex-1 truncate">{r.title}</span>
                  </Link>
                ))}
              </div>
            ) : null}
          </section>
          <section aria-label="Recent actions">
            <h3 className="mb-1 text-sm font-semibold">Recent actions</h3>
            {act?.receipts.length ? (
              <ul className="space-y-1 text-sm">
                {act.receipts.map((r) => (
                  <li key={r.id} className="flex items-center gap-2">
                    <Badge tone={r.outcome === 'ok' ? 'ok' : r.outcome === 'uncertain' ? 'warn' : 'bad'}>{r.outcome}</Badge>
                    <b>{r.tool}</b>
                    <span className="truncate text-muted">{r.summary}</span>
                  </li>
                ))}
              </ul>
            ) : <p className="text-sm text-muted">Nothing yet.</p>}
            <Link to="/activity" onClick={() => setOpen(false)} className="mt-1 inline-block text-xs underline">
              All activity and receipts
            </Link>
          </section>
        </div>
      </Dialog>
    </>
  );
}
