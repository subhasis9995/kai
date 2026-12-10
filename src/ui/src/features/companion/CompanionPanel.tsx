import { Activity, Globe, Terminal as TerminalIcon, X } from 'lucide-react';
import { useBrowserSessions } from '@/api/browserHooks';
import { Button } from '@/components/ui/button';
import { Empty, Spinner } from '@/components/ui/states';
import { BrowserConsole } from '@/features/browser/BrowserConsole';
import { Terminal } from '@/features/computer/Terminal';
import { RunTheatre } from '@/features/companion/RunTheatre';
import { TaskPanel } from '@/features/tasks/TaskPanel';
import { useUi } from '@/store/ui';

function BrowserCompanion({ sessionId, fallbackUrl }: { sessionId?: string; fallbackUrl?: string }) {
  const sessions = useBrowserSessions();
  if (sessions.isLoading) return <Spinner />;
  const list = sessions.data?.sessions ?? [];
  const current = sessionId ? list.find((s) => s.id === sessionId) ?? list[0] : list[0];

  if (!current) {
    return (
      <div className="p-4">
        <Empty
          title="No active browser session"
          hint="When Kai navigates to a website, the live interactive stream will appear here."
        />
      </div>
    );
  }

  const control = !!sessions.data?.takeover.includes(current.id);
  const url = current.url || fallbackUrl || 'about:blank';

  return (
    <div className="flex h-full min-h-0 flex-col space-y-3 p-3 overflow-auto">
      <div className="rounded-lg border border-line bg-panel p-2.5 text-xs text-muted">
        <strong className="text-fg">Co-Working Takeover:</strong> If the site requires a CAPTCHA, MFA code, or manual login, click <em>Take control</em> to interact directly with the page. Once done, hand control back to the agent or tell Kai in Chat.
      </div>
      <BrowserConsole sessionId={current.id} control={control} url={url} />
    </div>
  );
}

export function CompanionPanel() {
  const companion = useUi((s) => s.companion);
  const taskPanel = useUi((s) => s.taskPanel);
  const openCompanion = useUi((s) => s.openCompanion);
  const openTask = useUi((s) => s.openTask);

  const close = () => {
    openCompanion(null);
    openTask(null);
  };

  if (!companion && taskPanel === null) {
    return null;
  }

  // If opened via legacy openTask or kind is task
  if ((companion?.kind === 'task' || !companion) && taskPanel !== null) {
    return <TaskPanel />;
  }

  if (companion?.kind === 'browser') {
    return (
      <aside aria-label="Live Browser Companion" className="flex h-full min-h-0 min-w-0 flex-col border-l border-line bg-panel">
        <div className="flex items-center gap-2 border-b border-line px-3 py-2">
          <Globe size={15} className="text-accent" />
          <b className="text-sm">Live Browser Companion</b>
          {companion.title && <span className="min-w-0 flex-1 truncate text-xs text-muted">{companion.title}</span>}
          <Button size="icon" variant="ghost" className="ml-auto h-7 w-7" aria-label="Close companion" onClick={close}>
            <X size={16} />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto">
          <BrowserCompanion sessionId={typeof companion.id === 'string' ? companion.id : undefined} fallbackUrl={companion.url ?? undefined} />
        </div>
      </aside>
    );
  }

  if (companion?.kind === 'run') {
    return (
      <aside aria-label="Run Theatre" className="flex h-full min-h-0 min-w-0 flex-col border-l border-line bg-panel">
        <div className="flex items-center gap-2 border-b border-line px-3 py-2">
          <Activity size={15} className="text-accent" />
          <b className="text-sm">Run Theatre</b>
          {companion.title && <span className="min-w-0 flex-1 truncate text-xs text-muted">{companion.title}</span>}
          <Button size="icon" variant="ghost" className="ml-auto h-7 w-7" aria-label="Close companion" onClick={close}>
            <X size={16} />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto">
          {typeof companion.id === 'string' ? <RunTheatre id={companion.id} /> : <Empty title="No run selected" />}
        </div>
      </aside>
    );
  }

  if (companion?.kind === 'terminal') {
    return (
      <aside aria-label="Terminal Companion" className="flex h-full min-h-0 min-w-0 flex-col border-l border-line bg-panel">
        <div className="flex items-center gap-2 border-b border-line px-3 py-2">
          <TerminalIcon size={15} className="text-accent" />
          <b className="text-sm">Terminal & Shell</b>
          <Button size="icon" variant="ghost" className="ml-auto h-7 w-7" aria-label="Close companion" onClick={close}>
            <X size={16} />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-3">
          <Terminal />
        </div>
      </aside>
    );
  }

  return <TaskPanel />;
}
