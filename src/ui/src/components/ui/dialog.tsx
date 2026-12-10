import * as RDialog from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import type { ReactNode } from 'react';

export function Dialog({ open, onOpenChange, title, description, children }: { open: boolean; onOpenChange: (v: boolean) => void; title: string; description?: string; children: ReactNode }) {
  return (
    <RDialog.Root open={open} onOpenChange={onOpenChange}>
      <RDialog.Portal>
        <RDialog.Overlay className="fixed inset-0 z-[100] bg-black/55 backdrop-blur-md" />
        <RDialog.Content className="dialog-enter surface-native fixed left-1/2 top-[12vh] z-[101] max-h-[80vh] w-[min(560px,92vw)] overflow-y-auto rounded-2xl border border-line bg-surface-3/95 p-5 shadow-2xl backdrop-blur-xl">
          <RDialog.Title className="pr-8 text-base font-semibold">{title}</RDialog.Title>
          <RDialog.Description className={description ? 'mt-1 text-sm text-muted' : 'sr-only'}>{description ?? title}</RDialog.Description>
          <RDialog.Close aria-label="Close" className="absolute right-3 top-3 grid h-7 w-7 cursor-pointer place-items-center rounded-md text-muted transition-colors hover:bg-fg/[0.06] hover:text-fg">
            <X size={16} />
          </RDialog.Close>
          <div className="mt-3">{children}</div>
        </RDialog.Content>
      </RDialog.Portal>
    </RDialog.Root>
  );
}
