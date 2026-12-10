import { Check } from 'lucide-react';
import { cn } from '@/lib/cn';

export type StepState = 'done' | 'current' | 'todo' | 'failed';

/** Horizontal run timeline (plan -> evidence -> sections -> review). The current step is marked for screen readers
 * with `aria-current="step"`; its dot pulses only when motion is allowed. */
export function Stepper({ steps, label = 'Progress' }: { steps: { label: string; state: StepState; detail?: string }[]; label?: string }) {
  return (
    <ol aria-label={label} className="flex flex-wrap items-start gap-x-2 gap-y-3 print:hidden">
      {steps.map((s, i) => (
        <li key={s.label} aria-current={s.state === 'current' ? 'step' : undefined} className="flex min-w-0 items-center gap-2">
          <span
            className={cn(
              'grid h-6 w-6 shrink-0 place-items-center rounded-full border text-xs font-semibold',
              s.state === 'done' && 'border-ok bg-ok/15 text-ok-fg',
              s.state === 'current' && 'border-accent bg-accent/15 text-accent motion-safe:animate-pulse',
              s.state === 'todo' && 'border-line text-muted',
              s.state === 'failed' && 'border-bad bg-bad/10 text-bad-fg',
            )}
            aria-hidden
          >
            {s.state === 'done' ? <Check size={12} /> : i + 1}
          </span>
          <span className="min-w-0">
            <span className={cn('block text-sm', s.state === 'todo' ? 'text-muted' : 'font-medium text-fg')}>
              {s.label}
              <span className="sr-only"> ({s.state})</span>
            </span>
            {s.detail && <span className="block truncate text-xs text-muted">{s.detail}</span>}
          </span>
          {i < steps.length - 1 && <span aria-hidden className={cn('mx-1 hidden h-px w-8 sm:block', s.state === 'done' ? 'bg-ok/60' : 'bg-line')} />}
        </li>
      ))}
    </ol>
  );
}
