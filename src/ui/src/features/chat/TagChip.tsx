import { Sprout } from 'lucide-react';
import type { Tag } from './tags';

/** The agent or skill a message was sent to (PG-02). */
export function TagChip({ tag }: { tag: Tag }) {
  return (
    <span className="mr-1.5 inline-flex items-center gap-1 rounded-full border border-accent/40 bg-panel px-2 py-px align-baseline text-xs font-medium text-accent" title={`Sent to the ${tag.kind} ${tag.name}`}>
      <Sprout size={12} aria-hidden /> {tag.name}
    </span>
  );
}
