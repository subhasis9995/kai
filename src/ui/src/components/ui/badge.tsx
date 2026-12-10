import type { HTMLAttributes } from 'react';
import { cn } from '@/lib/cn';

export type Tone = 'neutral' | 'ok' | 'warn' | 'bad' | 'accent';
const tones: Record<Tone, string> = {
  neutral: 'border-line bg-fg/[0.04] text-muted',
  ok: 'border-ok/30 bg-ok-subtle text-ok-fg',
  warn: 'border-warn/30 bg-warn-subtle text-warn-fg',
  bad: 'border-bad/30 bg-bad-subtle text-bad-fg',
  accent: 'border-accent/30 bg-accent-subtle text-accent',
};

/** Status chip: sans, 12 px, medium, sentence case, text in the `*-fg` token so it passes 4.5:1.
 * Sentence case is CSS only (first letter upper-cased), so the DOM text stays exactly what the caller passed. */
export function Badge({ tone = 'neutral', className, children, ...p }: HTMLAttributes<HTMLSpanElement> & { tone?: Tone }) {
  return (
    <span className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-md border px-1.5 py-px font-sans text-xs font-medium leading-4 select-none', tones[tone], className)} {...p}>
      {typeof children === 'string' ? <span className="inline-block first-letter:uppercase">{children}</span> : children}
    </span>
  );
}

export function statusTone(status: string): Tone {
  if (status === 'Done') return 'ok';
  if (status === 'Failed') return 'bad';
  if (status === 'AwaitingApproval') return 'warn';
  if (status === 'Queued') return 'neutral';
  return 'accent';
}
