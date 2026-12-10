import { useMutation, useQueryClient } from '@tanstack/react-query';
import { post } from './client';

/** Things that can be sent into a chat as grounded context (PR-02). */
export type ShareKind = 'research' | 'study' | 'blog' | 'note';

export interface ShareResult {
  session_id: string;
  attachment: string;
  duplicate: boolean;
}

export const useShareToChat = () => {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (b: { kind: ShareKind; ref: string; session?: string }) => post<ShareResult>('/api/chat/share', b),
    onSuccess: (d) => {
      void qc.invalidateQueries({ queryKey: ['attachments', d.session_id] });
      void qc.invalidateQueries({ queryKey: ['sessions'] });
    },
  });
};
