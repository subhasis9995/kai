import { BookOpen, GraduationCap, PenLine, StickyNote, Telescope } from 'lucide-react';
import type { ComponentType } from 'react';
import type { ShareKind } from '@/api/shareHooks';

type Icon = ComponentType<{ size?: number; className?: string; 'aria-hidden'?: boolean }>;

/** Kinds Kai can attach from its own library, with the label the backend (chat_share.LABEL) puts in front of the file name. */
export const LIBRARY_KINDS: { kind: ShareKind; label: string; plural: string; prefix: string; icon: Icon }[] = [
  { kind: 'research', label: 'Research', plural: 'Research', prefix: 'Research - ', icon: Telescope },
  { kind: 'study', label: 'Study course', plural: 'Courses', prefix: 'Study course - ', icon: GraduationCap },
  { kind: 'blog', label: 'Blog post', plural: 'Blog posts', prefix: 'Blog post - ', icon: PenLine },
  { kind: 'note', label: 'Note', plural: 'Notes', prefix: 'Note - ', icon: StickyNote },
];

export const kindInfo = (k: ShareKind) => LIBRARY_KINDS.find((x) => x.kind === k) ?? { kind: k, label: k, plural: k, prefix: '', icon: BookOpen as Icon };

/** An attachment that came from Kai's library (not an uploaded file): its kind and a clean title, else null. */
export function sharedAttachment(name: string): { kind: ShareKind; label: string; title: string; icon: Icon } | null {
  const k = LIBRARY_KINDS.find((x) => name.startsWith(x.prefix));
  if (!k) return null;
  return { kind: k.kind, label: k.label, title: name.slice(k.prefix.length).replace(/\.md$/i, ''), icon: k.icon };
}
