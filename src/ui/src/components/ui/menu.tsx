import * as Dropdown from '@radix-ui/react-dropdown-menu';
import { MoreHorizontal } from 'lucide-react';
import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export interface MenuItem {
  label: string;
  onSelect: () => void;
  danger?: boolean;
  icon?: ReactNode;
  disabled?: boolean;
}

/** Overflow ("…") menu that works with mouse, keyboard and touch (Radix dropdown: arrow keys, Esc,
 * focus return). Items are at least 32 px tall for touch. `label` names the trigger for screen readers. */
export function Menu({
  label,
  items,
  trigger,
  align = 'end',
  className,
}: {
  label: string;
  items: MenuItem[];
  trigger?: ReactNode;
  align?: 'start' | 'center' | 'end';
  className?: string;
}) {
  return (
    <Dropdown.Root modal={false}>
      <Dropdown.Trigger asChild>
        {trigger ?? (
          <button
            type="button"
            aria-label={label}
            title={label}
            className={cn(
              'inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg text-muted hover:bg-fg/[0.06] hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent data-[state=open]:bg-fg/[0.06] data-[state=open]:text-fg',
              className,
            )}
          >
            <MoreHorizontal size={16} />
          </button>
        )}
      </Dropdown.Trigger>
      <Dropdown.Portal>
        <Dropdown.Content
          align={align}
          sideOffset={4}
          aria-label={label}
          className="z-[120] min-w-44 rounded-xl border border-line bg-panel p-1 text-sm text-fg shadow-[0_8px_24px_-8px_rgb(0_0_0/0.35)]"
        >
          {items.map((it) => (
            <Dropdown.Item
              key={it.label}
              disabled={it.disabled}
              onSelect={() => it.onSelect()}
              className={cn(
                'flex min-h-8 cursor-pointer select-none items-center gap-2 rounded-lg px-2.5 py-1.5 outline-none data-[disabled]:pointer-events-none data-[disabled]:opacity-50 data-[highlighted]:bg-fg/[0.06]',
                it.danger && 'text-bad-fg data-[highlighted]:bg-bad/10',
              )}
            >
              {it.icon && <span className="flex w-4 shrink-0 justify-center text-muted">{it.icon}</span>}
              {it.label}
            </Dropdown.Item>
          ))}
        </Dropdown.Content>
      </Dropdown.Portal>
    </Dropdown.Root>
  );
}
