import { MonitorX } from 'lucide-react';
import { usePause, useDesktopOverlay } from '@/api/agentHooks';
import { errorMessage } from '@/api/client';
import { Button } from '@/components/ui/button';
import { useUi } from '@/store/ui';

/** Always-on-top "controlling" indicator (PC-34, C-D4): a web-rendered floating banner rather than a
 * native OS-level always-on-top window - this is a web app (FastAPI + React), so a native overlay
 * would need a whole separate windowing framework this project doesn't have. Visible whenever
 * `DesktopManager.overlay_status()['controlling']` is true (polled via `useDesktopOverlay`); the Stop
 * button is bound to the SAME kill-switch endpoint (`usePause`) the rest of the agent-hands UI already
 * uses (mirrors `AgentDock`'s Pause/Resume control). */
export function DesktopOverlay() {
  const overlay = useDesktopOverlay();
  const pause = usePause();
  const toast = useUi((s) => s.toast);
  if (!overlay.data?.controlling) return null;
  return (
    <div
      role="alert"
      className="fixed inset-x-0 top-0 z-50 flex items-center justify-center gap-3 bg-warn/95 px-3 py-2 text-sm font-medium text-black shadow-lg"
    >
      <MonitorX size={16} aria-hidden />
      <span>
        Kai is controlling <b>{overlay.data.target ?? 'your desktop'}</b>
      </span>
      <Button
        size="sm"
        variant="danger"
        disabled={pause.isPending || overlay.data.paused}
        onClick={() => pause.mutate(true, { onError: (e) => toast({ title: 'Could not stop', body: errorMessage(e), kind: 'error' }) })}
      >
        {overlay.data.paused ? 'Stopped' : 'Stop'}
      </Button>
    </div>
  );
}
