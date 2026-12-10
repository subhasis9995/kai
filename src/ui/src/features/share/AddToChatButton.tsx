import { useNavigate } from '@tanstack/react-router';
import { MessageSquarePlus } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { type ShareKind, useShareToChat } from '@/api/shareHooks';
import { Button } from '@/components/ui/button';
import { useUi } from '@/store/ui';

/** "Add to chat": attaches the item's full text to a new chat (or `session`) and opens it, so follow-ups are grounded in it. */
export function AddToChatButton({ kind, refId, session, label = 'Add to chat', size = 'sm' }: {
  kind: ShareKind;
  refId: string;
  session?: string;
  label?: string;
  size?: 'sm' | 'md';
}) {
  const share = useShareToChat();
  const navigate = useNavigate();
  const toast = useUi((s) => s.toast);
  return (
    <Button
      size={size}
      variant="primary"
      className="print:hidden"
      disabled={share.isPending}
      aria-label={`${label}: ${kind}`}
      onClick={() =>
        share.mutate(
          { kind, ref: refId, session },
          {
            onSuccess: (d) => void navigate({ to: '/chat/$sid', params: { sid: d.session_id } }),
            onError: (e) => toast({ title: 'Could not add to chat', body: errorMessage(e), kind: 'error' }),
          },
        )
      }
    >
      <MessageSquarePlus size={14} /> {share.isPending ? 'Adding…' : label}
    </Button>
  );
}
