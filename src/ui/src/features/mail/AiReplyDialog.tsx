import { RefreshCw, Send, Sparkles } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { type CategorizedMailItem, useMailAccounts, useSendReply, useSuggestReply } from '@/api/googleHooks';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input, Label, Select, Textarea } from '@/components/ui/input';
import { MicButton } from '@/components/MicButton';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

// -------------------------------------------------------------------------------------
// AI Reply Composer Modal
// -------------------------------------------------------------------------------------
export function AiReplyDialog({
  item,
  open,
  onOpenChange,
  accountId,
}: {
  item: CategorizedMailItem | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  accountId: string;
}) {
  const [tone, setTone] = useState('confirming');
  const [instruction, setInstruction] = useState('');
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [selectedFrom, setSelectedFrom] = useState('');
  const accountsQuery = useMailAccounts();
  const accounts = accountsQuery.data?.accounts || [];
  const defaultSender = accounts.find((a) => a.is_default_sender)?.id || accountId;
  const arrivalAccount = item?.account || accountId;
  const fromAccountId = selectedFrom || arrivalAccount || defaultSender;
  const isCrossMailbox = Boolean(item?.account && fromAccountId && fromAccountId !== item.account);
  const suggest = useSuggestReply();
  const send = useSendReply();
  const toast = useUi((s) => s.toast);

  // Generate initial draft when dialog opens
  const generateDraft = (selectedTone = tone, promptInstruction = instruction, acct = fromAccountId) => {
    if (!item) return;
    suggest.mutate(
      {
        account_id: acct,
        message_id: item.id,
        subject: item.subject,
        from_addr: item.from,
        body: item.body || item.snippet,
        instruction: promptInstruction,
        tone: selectedTone,
      },
      {
        onSuccess: (res) => {
          setSubject(res.draft_subject);
          setBody(res.draft_body);
        },
        onError: (err) =>
          toast({
            title: 'Could not generate draft',
            body: errorMessage(err),
            kind: 'error',
          }),
      },
    );
  };

  const handleOpen = (val: boolean) => {
    if (val && item) {
      const initialFrom = item.account || accountId || defaultSender;
      setSelectedFrom(initialFrom);
      setInstruction('');
      setTone('confirming');
      generateDraft('confirming', '', initialFrom);
    }
    onOpenChange(val);
  };

  if (!item) return null;

  return (
    <Dialog
      open={open}
      onOpenChange={handleOpen}
      title="AI-Assisted Reply"
      description={`Replying to ${item.from}`}
    >
      <div className="space-y-4">
        {/* From Mailbox Picker */}
        {accounts.length > 0 && (
          <div>
            <Label htmlFor="reply-from-mailbox">From Mailbox</Label>
            <Select
              id="reply-from-mailbox"
              aria-label="From Mailbox"
              value={fromAccountId}
              onChange={(e) => setSelectedFrom(e.target.value)}
            >
              {accounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.label ? `${a.label} (${a.email})` : a.email}
                </option>
              ))}
            </Select>
            {isCrossMailbox && (
              <p className="mt-1 text-xs text-warn-fg">
                Warning: this thread arrived in a different mailbox than the selected From address.
              </p>
            )}
          </div>
        )}
        {/* Email Context Callout */}
        <div className="rounded-xl border border-line bg-fg/5 p-3 text-xs space-y-1">
          <div className="font-semibold text-fg flex items-center gap-1.5">
            <Sparkles size={13} className="text-accent" />
            Original Email Summary:
          </div>
          <div className="text-muted leading-relaxed">{item.summary}</div>
        </div>

        {/* Tone Selector */}
        <div>
          <Label>Response Tone</Label>
          <div className="flex flex-wrap gap-1.5">
            {[
              { id: 'confirming', label: 'Confirm & Proceed' },
              { id: 'brief', label: 'Brief / Noted' },
              { id: 'polite_decline', label: 'Polite Decline' },
              { id: 'request_info', label: 'Request Details' },
            ].map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => {
                  setTone(t.id);
                  generateDraft(t.id, instruction);
                }}
                className={cn(
                  'rounded-lg px-2.5 py-1 text-xs font-medium border transition-colors cursor-pointer',
                  tone === t.id
                    ? 'border-accent bg-accent/15 text-accent'
                    : 'border-line bg-panel text-muted hover:border-fg/20 hover:text-fg',
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        {/* Custom AI Instruction */}
        <div>
          <Label htmlFor="ai-instruct">Custom Instruction for AI (Optional)</Label>
          <div className="flex gap-2">
            <Input
              id="ai-instruct"
              placeholder="e.g. Tell them I will send the slides before Thursday 3 PM"
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  generateDraft(tone, instruction);
                }
              }}
              className="text-xs"
            />
            <MicButton
              label="Speak reply instruction"
              onTranscript={(text) => {
                setInstruction(text);
                generateDraft(tone, text);
              }}
            />
            <Button
              size="sm"
              variant="outline"
              onClick={() => generateDraft(tone, instruction)}
              disabled={suggest.isPending}
            >
              {suggest.isPending ? <RefreshCw size={12} className="animate-spin" /> : 'Refine'}
            </Button>
          </div>
        </div>

        {/* Draft Fields */}
        <div className="space-y-2">
          <div>
            <Label htmlFor="reply-sub">Subject</Label>
            <Input
              id="reply-sub"
              value={subject}
              onChange={(e) => setSubject(e.target.value)}
              className="text-xs"
            />
          </div>
          <div>
            <Label htmlFor="reply-body">Reply Body</Label>
            <Textarea
              id="reply-body"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              rows={7}
              className="font-sans text-xs leading-relaxed"
            />
          </div>
        </div>

        {/* Modal Actions */}
        <div className="flex justify-end gap-2 pt-2 border-t border-line">
          <Button
            size="sm"
            variant="ghost"
            disabled={send.isPending}
            onClick={() =>
              send.mutate(
                {
                  account_id: fromAccountId,
                  to: [item.from],
                  subject,
                  body,
                  thread_id: item.thread_id,
                  save_draft_only: true,
                },
                {
                  onSuccess: () => {
                    toast({
                      title: 'Draft Saved',
                      body: 'Saved to your drafts folder.',
                      kind: 'info',
                    });
                    onOpenChange(false);
                  },
                  onError: (e) =>
                    toast({
                      title: 'Save Draft Failed',
                      body: errorMessage(e),
                      kind: 'error',
                    }),
                },
              )
            }
          >
            Save Draft
          </Button>
          <Button
            size="sm"
            variant="primary"
            disabled={send.isPending || !body.trim()}
            onClick={() =>
              send.mutate(
                {
                  account_id: fromAccountId,
                  to: [item.from],
                  subject,
                  body,
                  thread_id: item.thread_id,
                  save_draft_only: false,
                },
                {
                  onSuccess: () => {
                    toast({
                      title: 'Reply Sent',
                      body: `Sent reply to ${item.from}`,
                      kind: 'info',
                    });
                    onOpenChange(false);
                  },
                  onError: (e) =>
                    toast({
                      title: 'Send Reply Failed',
                      body: errorMessage(e),
                      kind: 'error',
                    }),
                },
              )
            }
          >
            <Send size={13} className="mr-1.5" />
            Send Reply
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
