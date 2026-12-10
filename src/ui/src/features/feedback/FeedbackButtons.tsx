import { ThumbsDown, ThumbsUp, XCircle } from 'lucide-react';
import { useFeedback, useSendFeedback, type FeedbackContext, type FeedbackSignal, type FeedbackTarget } from '@/api/feedbackHooks';
import { cn } from '@/lib/cn';

const BTNS: { signal: FeedbackSignal; label: string; Icon: typeof ThumbsUp }[] = [
  { signal: 'up', label: 'Good answer', Icon: ThumbsUp },
  { signal: 'down', label: 'Bad answer', Icon: ThumbsDown },
  { signal: 'wrong', label: 'Wrong', Icon: XCircle },
];

/** Thumbs up / down / "wrong" for a chat answer or a run result (DB-L1). The server keeps the signal with the run id,
 *  tier and tools so later learning can tell what earned it. */
export function FeedbackButtons({ target, id, runId, tier, tools }: { target: FeedbackTarget; id: string; runId?: string; tier?: string; tools?: string[] }) {
  const current = useFeedback(target, id);
  const send = useSendFeedback(target, id);
  const chosen = (current.data as { signal?: string } | undefined)?.signal;
  const ctx: FeedbackContext = { ...(runId ? { run_id: runId } : {}), ...(tier ? { tier } : {}), ...(tools?.length ? { tools } : {}) };
  return (
    <span className="inline-flex items-center gap-1" role="group" aria-label="Feedback">
      {BTNS.map(({ signal, label, Icon }) => (
        <button
          key={signal}
          type="button"
          title={label}
          aria-label={label}
          aria-pressed={chosen === signal}
          disabled={send.isPending}
          className={cn('cursor-pointer rounded p-0.5 hover:text-fg', chosen === signal ? 'text-accent' : 'text-muted')}
          onClick={() => send.mutate({ signal, ...ctx })}
        >
          <Icon size={12} />
        </button>
      ))}
    </span>
  );
}
