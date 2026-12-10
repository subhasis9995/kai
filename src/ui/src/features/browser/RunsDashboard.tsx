import { Activity, Hand, Pause, Play, Square } from 'lucide-react';
import { Link } from '@tanstack/react-router';
import { errorMessage } from '@/api/client';
import { type BrowserRun, lastUrl, useBrowserRun, useBrowserRuns, useBrowserSessions, useCancelRun, usePauseRun, useResumeRun, useTakeover } from '@/api/browserHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { useUi } from '@/store/ui';

const LIVE = ['running', 'paused', 'needs_user', 'awaiting_review'];
const TONE: Record<string, Tone> = { running: 'accent', paused: 'warn', needs_user: 'warn', awaiting_review: 'warn' };

const hostOf = (url: string | null | undefined) => {
  try {
    return url ? new URL(url).hostname : '';
  } catch {
    return '';
  }
};

function currentStep(r: Pick<BrowserRun, 'trace' | 'steps'>): string {
  const t = r.trace?.[r.trace.length - 1];
  if (!t) return 'starting';
  const what = t.tool.replace(/^browser_/, '');
  return `step ${r.steps || t.step}: ${what}${t.target ? ` ${t.target.role} "${t.target.name}"` : ''}`;
}

/** The runs LIST carries no `history` or `trace` (RunStore._summary drops them), so the site and current step come from the single
 * run, which polls while it runs. Until it arrives, whatever the list row has (nothing, from the real server) is used. */
function LiveDetail({ run, sessionUrl }: { run: BrowserRun; sessionUrl?: string }) {
  const full = useBrowserRun(run.id).data;
  const r = { ...run, ...(full ?? {}) };
  const site = hostOf(sessionUrl) || hostOf(lastUrl(r.history));
  return (
    <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted">
      {site && <span>{site}</span>}
      <span>{currentStep(r)}</span>
    </div>
  );
}

/** Live runs of the browser agent (X-B7): site, current step, status, and per-run Take control / Pause / Cancel. Taking
 * control holds only that run's session, so parallel runs on other sessions keep going. */
export function RunsDashboard() {
  const runs = useBrowserRuns();
  const sessions = useBrowserSessions();
  const pause = usePauseRun();
  const resume = useResumeRun();
  const cancel = useCancelRun();
  const takeover = useTakeover();
  const toast = useUi((s) => s.toast);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  const live = (runs.data?.runs ?? []).filter((r) => LIVE.includes(r.status));
  if (!live.length) return null;
  const byId = new Map((sessions.data?.sessions ?? []).map((s) => [s.id, s]));
  const held = new Set(sessions.data?.takeover ?? []);
  return (
    <Card className="shrink-0">
      <CardTitle>
        <span className="inline-flex items-center gap-1.5">
          <Activity size={15} /> Live runs
        </span>
      </CardTitle>
      <ul className="mt-2 space-y-2">
        {live.map((r) => {
          const sess = r.session_id ? byId.get(r.session_id) : undefined;
          const holding = !!r.session_id && held.has(r.session_id);
          return (
            <li key={r.id} data-testid={`live-run-${r.id}`} className="flex flex-wrap items-center gap-2 rounded-xl border border-line p-2 text-sm">
              <div className="min-w-0 flex-1">
                <div className="truncate font-medium" title={r.goal}>{r.goal}</div>
                <LiveDetail run={r} sessionUrl={sess?.url} />
              </div>
              <Badge tone={TONE[r.status] ?? 'neutral'}>{r.status}</Badge>
              <div className="flex gap-1.5">
                {r.session_id && (
                  <>
                    <Button size="sm" variant="outline" onClick={() => takeover.mutate({ id: r.session_id as string, active: !holding }, { onError: fail('Could not change control') })}>
                      <Hand size={14} /> {holding ? 'Release control' : 'Take control'}
                    </Button>
                    <Link to="/browser" search={{ session: r.session_id } as never} className="inline-flex items-center px-1 text-xs text-accent no-underline hover:underline">
                      Watch
                    </Link>
                  </>
                )}
                {r.status === 'running' && (
                  <Button size="sm" variant="outline" disabled={pause.isPending} onClick={() => pause.mutate(r.id, { onError: fail('Could not pause') })}>
                    <Pause size={14} /> Pause
                  </Button>
                )}
                {r.status === 'paused' && (
                  <Button size="sm" variant="outline" disabled={resume.isPending} onClick={() => resume.mutate({ id: r.id }, { onError: fail('Could not resume') })}>
                    <Play size={14} /> Resume
                  </Button>
                )}
                <Button size="sm" variant="danger" disabled={cancel.isPending} onClick={() => cancel.mutate(r.id, { onError: fail('Could not cancel') })}>
                  <Square size={14} /> Cancel
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
    </Card>
  );
}
