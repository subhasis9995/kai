import * as RSwitch from '@radix-ui/react-switch';
import { cn } from '@/lib/cn';

export function Switch({ checked, onCheckedChange, label, disabled }: { checked: boolean; onCheckedChange: (v: boolean) => void; label: string; disabled?: boolean }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-sm">
      <RSwitch.Root
        checked={checked}
        onCheckedChange={onCheckedChange}
        disabled={disabled}
        aria-label={label}
        className={cn('relative h-5 w-9 shrink-0 cursor-pointer rounded-full border border-line transition-colors duration-150 ease-out', checked ? 'bg-accent' : 'bg-fg/15', disabled && 'opacity-50')}
      >
        <RSwitch.Thumb className={cn('block h-4 w-4 rounded-full bg-white shadow-sm transition-transform duration-150 ease-out', checked ? 'translate-x-[18px]' : 'translate-x-0.5')} />
      </RSwitch.Root>
      <span>{label}</span>
    </label>
  );
}
