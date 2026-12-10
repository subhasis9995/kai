import { useEffect, useState } from 'react';
import { cn } from '@/lib/cn';

export interface OutlineItem {
  id: string;
  title: string;
}

/** Sticky "contents" rail for long-form pages (research reports, lessons): click to jump, and the section in view
 * is marked (`aria-current`). Hidden below `lg` and in print. Scroll-spy uses IntersectionObserver when present. */
export function OutlineRail({ items, label = 'Contents', className }: { items: OutlineItem[]; label?: string; className?: string }) {
  const [active, setActive] = useState<string | null>(items[0]?.id ?? null);
  const key = items.map((i) => i.id).join('|');
  useEffect(() => {
    if (typeof IntersectionObserver === 'undefined') return;
    const els = items.map((i) => document.getElementById(i.id)).filter((e): e is HTMLElement => !!e);
    if (!els.length) return;
    const io = new IntersectionObserver(
      (entries) => {
        const top = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (top) setActive(top.target.id);
      },
      { rootMargin: '0px 0px -70% 0px' },
    );
    els.forEach((e) => io.observe(e));
    return () => io.disconnect();
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  const go = (id: string) => {
    document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    setActive(id);
  };
  return (
    <nav aria-label={label} className={cn('sticky top-4 hidden w-56 shrink-0 self-start text-sm lg:block print:hidden', className)}>
      <div className="mb-2 text-xs font-medium text-muted">On this page</div>
      <ul className="space-y-0.5 border-l border-line">
        {items.map((it) => {
          const on = it.id === active;
          return (
            <li key={it.id}>
              <button
                type="button"
                aria-current={on ? 'location' : undefined}
                onClick={() => go(it.id)}
                className={cn(
                  '-ml-px block w-full cursor-pointer truncate border-l-2 py-1 pl-3 pr-1 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
                  on ? 'border-accent font-medium text-fg' : 'border-transparent text-muted hover:text-fg',
                )}
              >
                {it.title}
              </button>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
