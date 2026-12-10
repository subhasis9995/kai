import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useEditReview, useReview } from '@/api/agentHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { ReviewCard } from '@/features/reviews/ReviewCard';

const RESOLVED: Record<string, { label: string; tone: Tone }> = {
  approved: { label: 'Approved', tone: 'ok' },
  executed: { label: 'Approved · done', tone: 'ok' },
  rejected: { label: 'Rejected', tone: 'bad' },
  expired: { label: 'Expired before you decided', tone: 'neutral' },
  superseded: { label: 'Superseded', tone: 'neutral' },
  uncertain: { label: 'Ran with an uncertain result', tone: 'warn' },
  failed: { label: 'Failed', tone: 'bad' },
};

/** Inline approval card for a `review` chat message (C-U1): a chat message that paused a Cognition
    run for review (`meta.status === 'awaiting_review'`) renders this instead of its plain text so
    Approve / Reject / Edit can happen without leaving the transcript. Approving calls the existing
    `/api/reviews/{id}/decide` endpoint - the server resumes the paused run in place and the run's
    continuation appears as the next chat message via the session's normal polling; this component
    only needs to reflect the review's own resolved status once useReview's poll picks it up. */
export function InlineReview({ reviewId }: { reviewId: string }) {
  const { data: review, isLoading, isError } = useReview(reviewId);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState('');
  const [editError, setEditError] = useState<string | null>(null);
  const editReview = useEditReview();

  if (isLoading) return <div className="text-sm text-muted">Loading review…</div>;
  if (isError || !review) return <div className="text-sm text-muted">This review is no longer available.</div>;

  if (review.status !== 'pending') {
    const r = RESOLVED[review.status] ?? { label: review.status, tone: 'neutral' as Tone };
    return (
      <div className="mt-1 flex items-center gap-2 rounded-xl border border-line bg-bg p-2.5 text-sm" data-testid="inline-review-resolved">
        <b>{review.tool}</b>
        <Badge tone={r.tone}>{r.label}</Badge>
      </div>
    );
  }

  const startEdit = () => {
    setDraft(JSON.stringify(review.args, null, 2));
    setEditError(null);
    setEditing(true);
  };

  const saveEdit = () => {
    let args: Record<string, unknown>;
    try {
      args = JSON.parse(draft);
    } catch {
      setEditError('Not valid JSON.');
      return;
    }
    editReview.mutate(
      { id: review.id, args },
      {
        onSuccess: () => setEditing(false),
        onError: (e) => setEditError(errorMessage(e)),
      },
    );
  };

  return (
    <div className="mt-1">
      <ReviewCard review={review} />
      {editing ? (
        <div className="mt-2 space-y-2 rounded-lg border border-line p-2">
          <textarea
            aria-label="Edit review arguments"
            className="w-full rounded-lg border border-line bg-panel p-2 font-mono text-xs"
            rows={6}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
          />
          {editError && <div className="text-xs text-bad">{editError}</div>}
          <div className="flex gap-2">
            <Button size="sm" variant="primary" disabled={editReview.isPending} onClick={saveEdit}>
              Save changes
            </Button>
            <Button size="sm" onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
          <div className="text-xs text-muted">Saving updates the args - it does not approve. Approve above once you&apos;re happy.</div>
        </div>
      ) : (
        <Button size="sm" className="mt-2" onClick={startEdit}>
          Edit
        </Button>
      )}
    </div>
  );
}
