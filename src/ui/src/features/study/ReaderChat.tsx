import { MessageSquareQuote, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { post } from '@/api/client';
import { clearFocus, setFocus, useCourseSession, type StudyCourse } from '@/api/studyHooks';
import { ChatPanel } from '@/features/chat/ChatPanel';
import { cn } from '@/lib/cn';

/** The chat beside the lesson: the same chat as everywhere else, but the server is told which lesson, section and selected text is open, so a typed question is answered from it. */
export function ReaderChat({ course, lessonId, lessonLabel, sectionId, selection, onClearSelection, onClose, className }: {
  course: StudyCourse;
  lessonId: string | undefined;
  lessonLabel: string;
  sectionId: string | null;
  selection: string;
  onClearSelection: () => void;
  onClose?: () => void;
  className?: string;
}) {
  const make = useCourseSession();
  const [sid, setSid] = useState<string | null>(course.session);
  const asked = useRef(false);
  const failedSids = useRef(new Set<string>());

  useEffect(() => {
    if (sid || asked.current) return;
    asked.current = true;
    make.mutate(course.id, {
      onSuccess: (r) => {
        if (!failedSids.current.has(r.session)) {
          setSid(r.session);
          return;
        }
        // Fallback if the server returned a stale/deleted session ID: create a fresh chat session so we never loop on 404.
        void post<{ id: string }>('/api/chat/sessions', { title: `Study: ${course.subject}`.slice(0, 80) })
          .then((s) => setSid(s.id))
          .catch(() => undefined);
      },
    });
  }, [sid, course.id, course.subject, make]);

  useEffect(() => {
    if (!sid) return;
    const t = setTimeout(() => void setFocus(sid, { course: course.id, lesson: lessonId ?? null, section: sectionId, selection }).catch(() => undefined), 250);
    return () => clearTimeout(t);
  }, [sid, course.id, lessonId, sectionId, selection]);

  useEffect(() => {
    if (!sid) return;
    return () => void clearFocus(sid).catch(() => undefined);
  }, [sid]);

  return (
    <aside aria-label="Ask about this lesson" className={cn('flex min-h-0 flex-col border-line bg-bg', className)}>
      <div className="flex items-center gap-2 border-b border-line px-3 py-2 text-xs">
        <MessageSquareQuote size={14} className="shrink-0 text-accent" />
        <span className="min-w-0 flex-1 truncate font-medium" data-testid="focus-chip">{lessonLabel || 'This course'}</span>
        {onClose && (
          <button type="button" aria-label="Close chat" onClick={onClose} className="hidden lg:inline-flex xl:hidden cursor-pointer rounded p-0.5 text-muted hover:bg-fg/[0.06] hover:text-fg">
            <X size={14} />
          </button>
        )}
      </div>
      {selection && (
        <div className="flex items-start gap-2 border-b border-line bg-accent/[0.06] px-3 py-1.5 text-xs" data-testid="selection-chip">
          <span className="min-w-0 flex-1 italic text-muted">“{selection.length > 140 ? selection.slice(0, 140) + '…' : selection}”</span>
          <button type="button" aria-label="Remove the selected text" onClick={onClearSelection} className="cursor-pointer text-muted hover:text-fg"><X size={13} /></button>
        </div>
      )}
      {sid ? (
        <ChatPanel
          sessionId={sid}
          onSession={(id) => {
            if (!id) {
              if (sid) failedSids.current.add(sid);
              asked.current = false;
              setSid(null);
            } else {
              setSid(id);
            }
          }}
          className="min-h-0 flex-1"
          placeholder="Ask about this lesson…"
          emptyState={
            <div className="px-3 py-6 text-center text-sm text-muted">
              <p className="font-medium text-fg">Stuck on something?</p>
              <p className="mt-1">Ask here, or select text in the lesson and press “Ask about this”. I answer from this lesson. Try “explain this part simpler”, “give me another example” or “quiz me on this lesson”.</p>
            </div>
          }
        />
      ) : (
        <div className="p-4 text-sm text-muted" role="status">Opening the chat…</div>
      )}
    </aside>
  );
}
