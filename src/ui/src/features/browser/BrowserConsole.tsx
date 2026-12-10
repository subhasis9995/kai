import { useEffect, useRef, useState } from 'react';
import { errorMessage } from '@/api/client';
import { navigateSession, screenshotUrl, sendInput, useTakeover } from '@/api/browserHooks';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useUi } from '@/store/ui';

/** Native size of the browser viewport the server captures (see manager.py). Clicks are mapped to this frame. */
export const NATIVE_W = 1280;
export const NATIVE_H = 800;

export function toNative(clientX: number, clientY: number, rect: { left: number; top: number; width: number; height: number }) {
  return { x: Math.round(((clientX - rect.left) / rect.width) * NATIVE_W), y: Math.round(((clientY - rect.top) / rect.height) * NATIVE_H) };
}

const KEYMAP: Record<string, string> = {
  Enter: 'Enter',
  Tab: 'Tab',
  Escape: 'Escape',
  Backspace: 'Backspace',
  Delete: 'Delete',
  ArrowUp: 'ArrowUp',
  ArrowDown: 'ArrowDown',
  ArrowLeft: 'ArrowLeft',
  ArrowRight: 'ArrowRight',
  Home: 'Home',
  End: 'End',
  PageUp: 'PageUp',
  PageDown: 'PageDown',
};

/** Live view of an agent browser session. While `control` is on the agent is paused and the human's input goes to the page. */
export function BrowserConsole({ sessionId, control, url }: { sessionId: string; control: boolean; url: string }) {
  const [tick, setTick] = useState(0);
  const [addr, setAddr] = useState(url);
  const [broken, setBroken] = useState(false);
  const img = useRef<HTMLImageElement>(null);
  const takeover = useTakeover();
  const toast = useUi((s) => s.toast);

  useEffect(() => {
    if (document.hidden) return;
    const t = setInterval(() => !document.hidden && setTick((n) => n + 1), 700);
    return () => clearInterval(t);
  }, [sessionId]);
  useEffect(() => setAddr(url), [url]);

  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  const send = (body: Record<string, unknown>) => void sendInput(sessionId, body).catch(fail('Could not send input'));

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant={control ? 'danger' : 'primary'} size="sm" disabled={takeover.isPending} onClick={() => takeover.mutate({ id: sessionId, active: !control }, { onError: fail('Could not change control') })}>
          {control ? 'Give control back to the agent' : 'Take control'}
        </Button>
        <form
          className="flex min-w-0 flex-1 gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (control && addr.trim()) void navigateSession(sessionId, /^https?:\/\//.test(addr) ? addr : `https://${addr}`).catch(fail('Could not open the address'));
          }}
        >
          <Input aria-label="Address" value={addr} disabled={!control} onChange={(e) => setAddr(e.target.value)} className="min-w-0 flex-1" />
        </form>
        <span className="text-xs text-muted" role="status">
          {control ? 'You are in control. The agent is paused.' : 'Watching. Take control to click and type.'}
        </span>
      </div>
      <div
        tabIndex={0}
        role="application"
        aria-label="Browser view"
        className="overflow-hidden rounded-xl border border-line bg-black/5 outline-none focus-visible:ring-2 focus-visible:ring-accent"
        onKeyDown={(e) => {
          if (!control) return;
          if (e.ctrlKey || e.metaKey) return;
          const k = KEYMAP[e.key];
          if (k) {
            e.preventDefault();
            send({ kind: 'key', key: k });
          } else if (e.key === ' ') {
            e.preventDefault();
            send({ kind: 'key', key: 'Space' });
          } else if (e.key.length === 1) {
            e.preventDefault();
            send({ kind: 'text', text: e.key });
          }
        }}
        onWheel={(e) => control && send({ kind: 'scroll', dy: Math.sign(e.deltaY) * 400 })}
      >
        {broken ? (
          <div className="p-6 text-center text-sm text-muted">This browser session is not available (closed or restarting).</div>
        ) : (
          <img
            ref={img}
            alt="Live view of the agent's browser"
            src={screenshotUrl(sessionId, tick)}
            className={control ? 'block w-full cursor-crosshair' : 'block w-full'}
            draggable={false}
            onError={() => setBroken(true)}
            onLoad={() => setBroken(false)}
            onClick={(e) => {
              if (!control || !img.current) return;
              const { x, y } = toNative(e.clientX, e.clientY, img.current.getBoundingClientRect());
              send({ kind: 'click', x, y });
            }}
          />
        )}
      </div>
    </div>
  );
}
