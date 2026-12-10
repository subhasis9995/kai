import * as RDialog from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import type { ReactNode } from 'react';

/** Right-hand sheet (runs list on the Browser page). Radix dialog underneath: focus trap, Esc, focus return. */
export function Drawer({ open, onOpenChange, title, children }: { open: boolean; onOpenChange: (v: boolean) => void; title: string; children: ReactNode }) {
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      <RDialog.Portal>
        <RDialog.Overlay className="fixed inset-0 z-[100] bg-black/40" />
        <RDialog.Content className="fixed inset-y-0 right-0 z-[101] flex w-[min(28rem,100vw)] flex-col border-l border-line bg-panel shadow-[0_8px_24px_-8px_rgb(0_0_0/0.35)]">
          <div className="flex shrink-0 items-center gap-2 border-b border-line px-4 py-3">
            <RDialog.Title className="flex-1 text-base font-semibold">{title}</RDialog.Title>
            <RDialog.Description className="sr-only">{title}</RDialog.Description>
            <RDialog.Close aria-label="Close" className="grid h-8 w-8 cursor-pointer place-items-center rounded-lg text-muted hover:bg-fg/[0.06] hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent">
              <X size={16} />
            </RDialog.Close>
          </div>
          <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">{children}</div>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}
