import * as Dropdown from '@radix-ui/react-dropdown-menu';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { LayoutGrid } from 'lucide-react';
import { post } from '@/api/client';
import type { ChatMessage } from '@/api/schema';

const FORMATS = [
  ['auto', 'Best layout'],
  ['table', 'Table'],
  ['chart', 'Chart'],
  ['points', 'Key points'],
  ['steps', 'Steps'],
  ['compare', 'Comparison'],
  ['story', 'Story'],
  ['text', 'Plain text'],
] as const;

/** ADR-013 D8 "Show as...": lay this one reply out again in the format the user picks. */
export function ShowAs({ m }: { m: ChatMessage }) {
  const qc = useQueryClient();
  const run = useMutation({
    mutationFn: (as: string) => post<ChatMessage>(`/api/chat/messages/${m.id}/view`, { as }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ['messages', m.session] }),
  });
  return (
    <Dropdown.Root>
      <Dropdown.Trigger asChild>
        <button className="flex cursor-pointer items-center gap-1 hover:text-fg" title="Show this answer as..." disabled={run.isPending}>
          <LayoutGrid size={11} /> {run.isPending ? 'Laying out…' : 'Show as'}
        </button>
      </Dropdown.Trigger>
      <Dropdown.Portal>
        <Dropdown.Content sideOffset={4} className="z-50 min-w-36 rounded-lg border border-line bg-panel p-1 text-xs shadow-lg">
          {FORMATS.map(([k, label]) => (
            <Dropdown.Item key={k} onSelect={() => run.mutate(k)} className="cursor-pointer rounded px-2 py-1.5 outline-none data-[highlighted]:bg-fg/[0.06] data-[highlighted]:ring-1 data-[highlighted]:ring-accent/40">
              {label}
            </Dropdown.Item>
          ))}
        </Dropdown.Content>
      </Dropdown.Portal>
    </Dropdown.Root>
  );
}
