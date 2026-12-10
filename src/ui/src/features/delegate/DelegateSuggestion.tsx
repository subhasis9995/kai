import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useDelegateSettings, useStartDelegate } from '@/api/delegateHooks';
import { Button } from '@/components/ui/button';
import { Select } from '@/components/ui/input';

/** "Run this in Claude Code?" under a heavy chat request (X-D8). Never starts anything by itself: the user picks an allowed
 * folder and presses the button; the job card then appears in the chat. */
export function DelegateSuggestion({ sessionId, suggestion }: { sessionId: string; suggestion: { prompt: string; category: string; est_usd: number } }) {
  const settings = useDelegateSettings();
  const start = useStartDelegate();
  const [cwd, setCwd] = useState('');
  const [started, setStarted] = useState(false);
  const roots = settings.data?.roots ?? [];
  const folder = cwd || roots[0] || '';
  if (started) return <p className="mt-1 text-xs text-muted">Started in Claude Code - the job card follows below.</p>;
  return (
    <div className="mt-2 space-y-2 rounded-xl border border-line p-2 text-sm" data-testid="delegate-suggestion">
      {settings.data && !roots.length && <p className="text-xs text-warn">Allow a folder first: Settings &gt; Delegate.</p>}
      {settings.data && !settings.data.available && <p className="text-xs text-warn">Claude Code CLI not found on this PC.</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Select aria-label="Folder" value={folder} onChange={(e) => setCwd(e.target.value)} className="max-w-xs" disabled={!roots.length}>
          {roots.map((r) => (
            <option key={r} value={r}>{r}</option>
          ))}
        </Select>
        <Button
          size="sm"
          variant="primary"
          disabled={!folder || start.isPending || settings.data?.available === false}
          onClick={() => start.mutate({ prompt: suggestion.prompt, cwd: folder, session: sessionId }, { onSuccess: () => setStarted(true) })}
        >
          Run in Claude Code
        </Button>
        <span className="text-xs text-muted">about ${suggestion.est_usd.toFixed(2)}, read-only unless you change the default mode</span>
      </div>
      {start.isError && <p className="text-xs text-bad">{errorMessage(start.error)}</p>}
    </div>
  );
}
