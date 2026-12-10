import { AlertTriangle, Check, Copy, Inbox, Loader2 } from 'lucide-react';
import { Component, useState, type ErrorInfo, type ReactNode } from 'react';
import { ApiError } from '@/api/client';
import { cn } from '@/lib/cn';
import { Button } from './button';

export function Spinner({ label = 'Loading…' }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 p-4 text-sm text-muted">
      <Loader2 size={16} className="animate-spin" /> {label}
    </div>
  );
}

/** Placeholder shapes while a list or tile loads, so the layout does not jump (UI-11).
 * The pulse is dropped under reduced motion (`motion-safe:`), leaving a static block. */
export function Skeleton({ variant = 'line', count = 3, className, label = 'Loading…' }: { variant?: 'line' | 'card' | 'tile'; count?: number; className?: string; label?: string }) {
  const block = 'rounded-lg bg-fg/[0.07] motion-safe:animate-pulse';
  const items = Array.from({ length: Math.max(1, count) }, (_, i) => i);
  return (
    <div role="status" aria-label={label} aria-busy="true" className={cn(variant === 'tile' ? 'grid gap-3 sm:grid-cols-2 lg:grid-cols-3' : 'space-y-2', className)}>
      <span className="sr-only">{label}</span>
      {items.map((i) =>
        variant === 'line' ? (
          <div key={i} className="flex items-center gap-3 py-1.5">
            <div className={cn(block, 'h-8 w-8 shrink-0 rounded-full')} />
            <div className="flex-1 space-y-1.5">
              <div className={cn(block, 'h-3.5')} style={{ width: `${70 - ((i * 13) % 30)}%` }} />
              <div className={cn(block, 'h-3 w-2/5')} />
            </div>
          </div>
        ) : variant === 'card' ? (
          <div key={i} className="rounded-xl border border-line p-4">
            <div className={cn(block, 'h-4 w-1/3')} />
            <div className={cn(block, 'mt-3 h-3')} />
            <div className={cn(block, 'mt-2 h-3 w-4/5')} />
          </div>
        ) : (
          <div key={i} className="h-40 rounded-xl border border-line p-4">
            <div className={cn(block, 'h-4 w-1/2')} />
            <div className={cn(block, 'mt-4 h-3')} />
            <div className={cn(block, 'mt-2 h-3 w-3/4')} />
            <div className={cn(block, 'mt-2 h-3 w-2/3')} />
          </div>
        ),
      )}
    </div>
  );
}

/** Empty state: icon in a tinted circle, a title, one sentence and one primary action, plus an
 * optional secondary link (modelled on Mail's connect state). `title`/`hint`/`action` keep working as before. */
export function Empty({ title, hint, action, icon, secondary, className }: { title: string; hint?: ReactNode; action?: ReactNode; icon?: ReactNode; secondary?: ReactNode; className?: string }) {
  return (
    <div className={cn('flex flex-col items-center px-4 py-10 text-center text-muted', className)}>
      {icon !== null && (
        <div className="mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-accent/10 text-accent" aria-hidden>
          {icon ?? <Inbox size={20} />}
        </div>
      )}
      <div className="text-sm font-medium text-fg">{title}</div>
      {hint && <div className="mt-1 max-w-md text-sm">{hint}</div>}
      {action && <div className="mt-4">{action}</div>}
      {secondary && <div className="mt-2 text-xs">{secondary}</div>}
    </div>
  );
}

function errorDetails(error: unknown): string {
  const e = error instanceof ApiError ? error : null;
  const msg = e?.message ?? (error instanceof Error ? error.message : String(error));
  return [msg, e?.hint && `hint: ${e.hint}`, e?.cid && `ref: ${e.cid}`, error instanceof Error && !e && error.stack].filter(Boolean).join('\n');
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const e = error instanceof ApiError ? error : null;
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void navigator.clipboard?.writeText(errorDetails(error)).then(
      () => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      },
      () => {},
    );
  };
  return (
    <div role="alert" className="m-3 rounded-xl border border-bad/40 p-4 text-sm">
      <div className="flex items-center gap-2 font-medium text-bad-fg">
        <AlertTriangle size={16} /> {e?.message ?? (error instanceof Error ? error.message : 'Something went wrong.')}
      </div>
      {e?.hint && <div className="mt-1 text-muted">{e.hint}</div>}
      {e?.cid && (
        <div className="mt-1 font-mono text-xs text-muted">
          ref {e.cid}{' '}
          <a href="/activity" className="font-sans underline hover:text-fg">
            see Activity
          </a>
        </div>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        {retry && (
          <Button size="sm" onClick={retry}>
            Try again
          </Button>
        )}
        <Button size="sm" variant="ghost" onClick={copy}>
          {copied ? <Check size={12} /> : <Copy size={12} />} {copied ? 'Copied' : 'Copy details'}
        </Button>
      </div>
    </div>
  );
}

/** One broken widget must never blank the whole app. */
export class ErrorBoundary extends Component<{ children: ReactNode; name?: string }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`[${this.props.name ?? 'ui'}]`, error, info.componentStack);
  }
  render() {
    if (this.state.error) return <ErrorState error={this.state.error} retry={() => this.setState({ error: null })} />;
    return this.props.children;
  }
}
