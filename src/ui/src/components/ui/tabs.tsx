import * as RTabs from '@radix-ui/react-tabs';
import type { ComponentProps } from 'react';
import { cn } from '@/lib/cn';

export const Tabs = RTabs.Root;
export function TabsList({ className, ...p }: ComponentProps<typeof RTabs.List>) {
  return <RTabs.List className={cn('flex flex-wrap gap-1.5', className)} {...p} />;
}
export function TabsTrigger({ className, ...p }: ComponentProps<typeof RTabs.Trigger>) {
  return (
    <RTabs.Trigger
      className={cn('cursor-pointer rounded-full border border-line bg-panel px-3.5 py-1 text-sm text-muted transition-[color,background-color,border-color,box-shadow] duration-150 ease-out hover:border-fg/20 hover:text-fg data-[state=active]:border-accent/45 data-[state=active]:bg-accent-subtle data-[state=active]:font-medium data-[state=active]:text-accent data-[state=active]:shadow-xs', className)}
      {...p}
    />
  );
}
export function TabsContent({ className, ...p }: ComponentProps<typeof RTabs.Content>) {
  return <RTabs.Content className={cn('data-[state=active]:animate-[pageSlideIn_120ms_ease-out_both]', className)} {...p} />;
}
