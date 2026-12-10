import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export type PageWidth = 'read' | 'wide' | 'full';

/** Column widths for the three page kinds (analysis 1.4 "Layout patterns"):
 * read = long-form text (~72ch), wide = dashboards and lists, full = edge to edge (chat). */
const WIDTH: Record<PageWidth, string> = {
  read: 'max-w-3xl',
  wide: 'max-w-6xl',
  full: 'max-w-none',
};

/** One page header and container for every route (UI-10). The Shell's `<main data-testid="page-scroll">`
 * stays the scroll container; a `full` page fills it as a flex column so its own panes can scroll. */
export function Page({
  title,
  subtitle,
  actions,
  width = 'wide',
  className,
  bodyClassName,
  hideHeader,
  children,
}: {
  title: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  width?: PageWidth;
  className?: string;
  bodyClassName?: string;
  /** Keep the h1 for screen readers but do not draw the header row (chat draws its own). */
  hideHeader?: boolean;
  children: ReactNode;
}) {
  const full = width === 'full';
  return (
    <div
      className={cn(
        'mx-auto w-full px-4 py-4 sm:px-6 sm:py-6 lg:px-8',
        WIDTH[width],
        full && 'flex h-full min-h-0 flex-col p-0 sm:p-0 lg:p-0',
        className,
      )}
    >
      {hideHeader ? (
        <h1 className="sr-only">{title}</h1>
      ) : (
        <header className={cn('mb-5 flex flex-wrap items-start justify-between gap-3', full && 'mb-0 px-4 pt-4 sm:px-6')}>
          <div className="min-w-0">
            <h1 className="text-2xl font-semibold tracking-[-0.01em] text-fg">{title}</h1>
            {subtitle && <div className="mt-1 text-sm text-muted">{subtitle}</div>}
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
        </header>
      )}
      <div className={cn(full && 'flex min-h-0 flex-1 flex-col', bodyClassName)}>{children}</div>
    </div>
  );
}

/** A section heading inside a page: one size everywhere (16 semibold). */
export function PageSection({ title, actions, children, className }: { title: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={cn('mt-6 first:mt-0', className)}>
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="text-base font-semibold text-fg">{title}</h2>
        {actions}
      </div>
      {children}
    </section>
  );
}
