import { Link } from '@tanstack/react-router';
import { History } from 'lucide-react';
import { useState } from 'react';
import { useBrowserRuns } from '@/api/browserHooks';
import { Dialog } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { CardTitle } from '@/components/ui/card';
import { Empty, Skeleton } from '@/components/ui/states';
import { BrowserCard } from './BrowserCard';
import { Replay } from './Replay';
import { RunsDashboard } from './RunsDashboard';

/** Activity > Browser: live runs (pause, take control, cancel) and the history of every browser run, with replay. Starting a browser task,
 * its questions and approvals happen in chat; the full live-view page is reached from here or from a run card. */
export function BrowserRunsTab() {
  const runs = useBrowserRuns();
  const [replayRun, setReplayRun] = useState<string | null>(null);
  return (
    <section aria-label="Browser runs" className="space-y-3">
      <div className="flex items-center justify-between gap-2">
        <CardTitle>Browser runs</CardTitle>
        <Link to="/browser" className="text-xs text-accent no-underline hover:underline">
          Open live browser
        </Link>
      </div>
      <RunsDashboard />
      {runs.isLoading ? (
        <Skeleton variant="card" count={2} />
      ) : runs.data?.runs.length ? (
        <div className="space-y-2">
          {runs.data.runs.slice(0, 20).map((r) => (
            <div key={r.id} className="rounded-xl border border-line p-1.5">
              <BrowserCard runId={r.id} />
              <Button size="sm" variant="outline" className="mt-1" onClick={() => setReplayRun(r.id)}>
                Replay
              </Button>
            </div>
          ))}
        </div>
      ) : (
        <Empty icon={<History size={20} />} title="No browser runs yet" hint="Ask in chat (for example /browse open example.com) and the run shows up here." />
      )}
      <Dialog open={!!replayRun} onOpenChange={(v) => !v && setReplayRun(null)} title="Run replay">
        {replayRun && <Replay runId={replayRun} onDeleted={() => setReplayRun(null)} />}
      </Dialog>
    </section>
  );
}
