import { useNavigate } from '@tanstack/react-router';
import { BookOpen } from 'lucide-react';
import { useContext } from 'react';
import { AnswerSend } from '@/features/chat/answer/AnswerView';

export interface StudyAction { label: string; send: string }

/** Under a tutor reply: one-click follow-ups ("Explain simpler", "Quiz me on this") that are sent as ordinary chat messages, and a link to what the reply made. */
export function StudyActions({ actions, open }: { actions: StudyAction[]; open?: string | undefined }) {
  const send = useContext(AnswerSend);
  const nav = useNavigate();
  if (!actions.length && !open) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5" data-testid="study-actions">
      {open && /^\/study[\w\-/?=&]*$/.test(open) && (
        <button type="button" onClick={() => void nav({ to: open.replace(/\?.*$/, '') as '/study', search: Object.fromEntries(new URLSearchParams(open.split('?')[1] ?? '')) as never })}
          className="flex cursor-pointer items-center gap-1 rounded-full bg-accent px-3 py-1 text-xs font-medium text-accent-fg hover:brightness-110"><BookOpen size={12} /> Open</button>
      )}
      {send && actions.map((a) => (
        <button key={a.label} type="button" onClick={() => send(a.send)} className="cursor-pointer rounded-full border border-accent/40 bg-accent/[0.06] px-3 py-1 text-xs font-medium text-accent hover:bg-accent/15">{a.label}</button>
      ))}
    </div>
  );
}
