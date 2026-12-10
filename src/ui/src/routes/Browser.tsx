import { useNavigate, useSearch } from '@tanstack/react-router';
import { Globe, History, Plus, X } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useAttach, useBrowserRuns, useBrowserSessions, useCloseSession, useOpenSession } from '@/api/browserHooks';
import { saveDraft } from '@/features/chat/draft';
import { BrowserCard } from '@/features/browser/BrowserCard';
import { BrowserConsole } from '@/features/browser/BrowserConsole';
import { Drawer } from '@/features/browser/Drawer';
import { Replay } from '@/features/browser/Replay';
import { RunsDashboard } from '@/features/browser/RunsDashboard';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Collapsible } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

/** Browser tab (BF-F5): live view, take-control and run history. Starting a task, its questions and its approvals happen in chat;
 * a goal typed here is handed to chat. Browser in a browser-chrome layout (PRF-14): slim tab strip and address bar over the live view, the goal as a
 * command bar under it, runs in a right drawer. The page scrolls on small screens instead of squeezing the view. */
export function BrowserPage() {
  const { session } = useSearch({ strict: false }) as { session?: string };
  const nav = useNavigate();
  const sessions = useBrowserSessions();
  const runs = useBrowserRuns();
  const open = useOpenSession();
  const close = useCloseSession();
  const attach = useAttach();
  const [cdp, setCdp] = useState('http://127.0.0.1:9222');
  const toast = useUi((s) => s.toast);
  const [goal, setGoal] = useState('');
  const [url, setUrl] = useState('');
  const [replayRun, setReplayRun] = useState<string | null>(null);
  const [drawer, setDrawer] = useState(false);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  if (sessions.isLoading)
    return (
      <Page title="Browser">
        <Skeleton variant="card" count={2} />
      </Page>
    );
  if (sessions.error || !sessions.data) return <ErrorState error={sessions.error} retry={() => void sessions.refetch()} />;
  const list = sessions.data.sessions;
  const current = list.find((s) => s.id === session) ?? list[0];
  const control = !!current && sessions.data.takeover.includes(current.id);
  const runCount = runs.data?.runs.length ?? 0;
  const go = (id: string) => void nav({ to: '/browser', search: { session: id } as never });
  return (
    <Page
      title="Browser"
      actions={
        <Button size="sm" onClick={() => setDrawer(true)} aria-haspopup="dialog">
          <History size={14} /> Runs{runCount ? ` (${runCount})` : ''}
        </Button>
      }
    >
      <div className="overflow-hidden rounded-xl border border-line bg-panel">
        {/* Tab strip */}
        <div className="flex items-center gap-1 border-b border-line bg-fg/[0.02] px-2 pt-2">
          <div role="tablist" aria-label="Browser sessions" className="flex min-w-0 flex-1 gap-1 overflow-x-auto [scrollbar-width:none]">
            {list.map((s) => {
              const on = s.id === current?.id;
              return (
                <div key={s.id} className={cn('group flex max-w-[14rem] shrink-0 items-center rounded-t-lg border border-b-0', on ? 'border-line bg-panel' : 'border-transparent hover:bg-fg/[0.04]')}>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={on}
                    onClick={() => go(s.id)}
                    title={s.url || undefined}
                    className="flex min-w-0 cursor-pointer items-center gap-1.5 rounded-t-lg py-1.5 pl-2.5 pr-1 text-xs focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
                  >
                    <Globe size={12} className="shrink-0 text-muted" />
                    <span className={cn('truncate', on ? 'font-medium text-fg' : 'text-muted')}>{s.title || s.url || 'blank'}</span>
                  </button>
                  <button
                    type="button"
                    aria-label={`Close session ${s.title || s.url || 'blank'}`}
                    onClick={() => close.mutate(s.id, { onError: fail('Could not close') })}
                    className="mr-1 grid h-6 w-6 shrink-0 cursor-pointer place-items-center rounded text-muted hover:bg-fg/[0.08] hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent"
                  >
                    <X size={12} />
                  </button>
                </div>
              );
            })}
          </div>
          <form
            className="mb-1.5 flex shrink-0 items-center gap-1"
            onSubmit={(e) => {
              e.preventDefault();
              open.mutate(/^https?:\/\//.test(url) || !url ? url : `https://${url}`, { onSuccess: (s) => { setUrl(''); go(s.id); }, onError: fail('Could not open') });
            }}
          >
            <Input aria-label="Open a page" placeholder="Open a page" value={url} onChange={(e) => setUrl(e.target.value)} className="h-7 w-36 py-1 text-xs sm:w-48" />
            <Button type="submit" size="sm" variant="ghost" aria-label="Open in a new session" disabled={open.isPending}>
              <Plus size={14} />
            </Button>
          </form>
        </div>

        <div className="space-y-2 p-3">
          {current?.attached && (
            <div role="status" className="rounded-lg border border-warn/40 p-2 text-sm text-warn-fg">
              Driving your own browser (attached). The agent only uses its own tab, never your other tabs. Close the session to disconnect.
            </div>
          )}
          {current ? (
            <BrowserConsole key={current.id} sessionId={current.id} control={control} url={current.url} />
          ) : (
            <Empty icon={<Globe size={20} />} title="No browser session is open" hint="Start a task from chat (or below) or open a page. Logins and cookies are kept between sessions." />
          )}
        </div>

        {/* Command bar: the conversation (questions, plan, approvals) lives in chat, so a goal typed here continues there */}
        <form
          className="flex flex-wrap gap-2 border-t border-line bg-fg/[0.02] p-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!goal.trim()) return;
            saveDraft(null, `/browse ${goal.trim()}`);
            setGoal('');
            void nav({ to: '/chat' });
          }}
        >
          <Input aria-label="What should the agent do?" placeholder="Describe what to do in the browser; the chat asks anything it needs and shows approvals" className="min-w-[14rem] flex-1" value={goal} onChange={(e) => setGoal(e.target.value)} />
          <Button type="submit" variant="primary">
            Continue in chat
          </Button>
        </form>
      </div>

      <Drawer open={drawer} onOpenChange={setDrawer} title="Runs">
        <RunsDashboard />
        <Collapsible variant="card" title="Use my own logged-in browser">
          <p className="mb-2 text-xs text-muted">Start Chrome or Edge with <code>--remote-debugging-port=9222</code>, then attach. You stay in control; the agent gets one new tab.</p>
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              attach.mutate(cdp, { onSuccess: (s) => { setDrawer(false); go(s.id); }, onError: fail('Could not attach') });
            }}
          >
            <Input aria-label="Debugging address" value={cdp} onChange={(e) => setCdp(e.target.value)} />
            <Button type="submit" disabled={attach.isPending}>
              Attach
            </Button>
          </form>
        </Collapsible>
        <h3 className="text-sm font-semibold">Recent runs</h3>
        {runs.isLoading ? (
          <Skeleton variant="card" count={2} />
        ) : runs.data?.runs.length ? (
          runs.data.runs.slice(0, 8).map((r) => (
            <div key={r.id} className="rounded-xl border border-line p-1.5">
              <BrowserCard runId={r.id} />
              <Button size="sm" variant="outline" className="mt-1" onClick={() => setReplayRun(r.id)}>
                Replay
              </Button>
            </div>
          ))
        ) : (
          <Empty icon={<History size={20} />} title="No runs yet" hint="Runs you start from chat show up here." />
        )}
      </Drawer>
      <Dialog open={!!replayRun} onOpenChange={(v) => !v && setReplayRun(null)} title="Run replay">
        {replayRun && <Replay runId={replayRun} onDeleted={() => setReplayRun(null)} />}
      </Dialog>
    </Page>
  );
}
