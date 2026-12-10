import { Link } from '@tanstack/react-router';
import type { ReactNode } from 'react';

/** A small labelled block inside the Day tile on Today (agenda, to-do): one header line, a short list, no card chrome. */
export function MiniSection({ icon, title, count, to, linkLabel, children }: { icon: ReactNode; title: string; count?: number; to: string; linkLabel: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="rounded-lg border border-line bg-panel/90 px-3 py-2 shadow-[2px_2px_0_0_var(--color-edge)] dark:bg-panel/60">
      <div className="mb-1.5 flex items-center gap-1.5 text-xs">
        <span className="text-accent">{icon}</span>
        <h3 className="flex-1 font-semibold tracking-tight">{title}</h3>
        {!!count && <span className="rounded-full bg-accent/12 px-1.5 py-0.2 font-mono text-xs font-semibold text-accent tabular-nums">{count}</span>}
        <Link to={to} className="text-xs font-medium text-muted no-underline transition-colors hover:text-accent">
          {linkLabel} →
        </Link>
      </div>
      {children}
    </section>
  );
}
