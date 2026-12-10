import { useEffect, useState } from 'react';

/** Live step line while Kai works (replaces the bouncing dots): the current `chat.status` text, how many
 * steps so far and the seconds elapsed, over a thin progress rule. The rule shimmers only when motion is allowed. */
export function LiveStep({ status }: { status: string }) {
  const [started] = useState(() => Date.now());
  const [now, setNow] = useState(started);
  const [steps, setSteps] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  // Each new status text is one more step.
  useEffect(() => {
    if (status.trim()) setSteps((n) => n + 1);
  }, [status]);
  const text = status.trim() || 'Thinking…';
  const secs = Math.max(0, Math.round((now - started) / 1000));
  return (
    <div role="status" aria-live="polite" className="min-w-56">
      <div className="flex items-center gap-2 text-sm text-muted">
        <span className="h-2 w-2 shrink-0 rounded-full bg-accent" aria-hidden />
        <span className="min-w-0 flex-1 truncate">{text}</span>
        <span className="shrink-0 text-xs tabular-nums">
          {steps > 1 ? `step ${steps} · ` : ''}
          {secs} s
        </span>
      </div>
      <div className="relative mt-2 h-0.5 overflow-hidden rounded-full bg-fg/[0.08]" aria-hidden>
        <div className="absolute inset-y-0 left-0 w-1/3 rounded-full bg-accent/60 motion-safe:animate-[kai-step_1.6s_ease-in-out_infinite]" />
      </div>
      <style>{'@keyframes kai-step{0%{transform:translateX(-100%)}100%{transform:translateX(300%)}}'}</style>
    </div>
  );
}
