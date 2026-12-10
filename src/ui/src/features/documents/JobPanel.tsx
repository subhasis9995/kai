import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { fileUrl, useJobReply, useJobValues, type PdfJob } from '@/api/docHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Textarea } from '@/components/ui/input';
import { useUi } from '@/store/ui';
import { FormPanel } from './FormPanel';

const LABEL: Record<PdfJob['status'], string> = {
  needs_input: 'needs your answers',
  needs_ocr: 'scanned form',
  preview: 'check the filled copy',
  awaiting_review: 'waiting for your approval',
  sent: 'sent',
  rejected: 'not sent',
  failed: 'failed',
};
const tone = (s: PdfJob['status']): Tone => (s === 'sent' ? 'ok' : s === 'failed' || s === 'rejected' ? 'bad' : s === 'preview' || s === 'awaiting_review' ? 'accent' : 'warn');

/** One PDF job: answers -> filled copy -> preview -> reply -> approval in Activity. */
export function JobPanel({ job, onOpen }: { job: PdfJob; onOpen: (docId: string) => void }) {
  const values = useJobValues();
  const reply = useJobReply();
  const toast = useUi((s) => s.toast);
  const [body, setBody] = useState('Hello, please find the completed form attached.\n\nThank you.');
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  return (
    <Card className="space-y-3" aria-label="PDF job">
      <div className="flex flex-wrap items-center gap-2">
        <b className="text-sm">{job.subject || 'Form'}</b>
        <Badge tone={tone(job.status)}>{LABEL[job.status]}</Badge>
        {job.reply_to && <span className="text-xs text-muted">reply to {job.reply_to}</span>}
      </div>
      {job.error && <p role="alert" className="text-sm text-warn">{job.error}</p>}
      {job.status === 'needs_input' && <FormPanel fields={job.fields} submitLabel="Fill a copy" busy={values.isPending} onSubmit={(v) => values.mutate({ id: job.id, values: v }, { onError: fail('Could not fill the form') })} />}
      {job.status === 'needs_ocr' && <p className="text-sm text-muted">This looks like a scan. Open it in the viewer and use the scanned-form tools; text recognition must be installed.</p>}
      {(job.status === 'preview' || job.status === 'awaiting_review' || job.status === 'sent') && job.filled_doc && (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <Button size="sm" onClick={() => onOpen(job.filled_doc!)}>
            Open filled copy
          </Button>
          <a className="underline" href={fileUrl(job.filled_doc)} download>
            Download
          </a>
        </div>
      )}
      {job.status === 'preview' && (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            reply.mutate({ id: job.id, body }, { onError: fail('Could not prepare the reply') });
          }}
        >
          <label htmlFor={`body-${job.id}`} className="text-sm">
            Reply to {job.reply_to || 'the sender'} (you will approve it before it is sent)
          </label>
          <Textarea id={`body-${job.id}`} className="h-24" value={body} onChange={(e) => setBody(e.target.value)} />
          <Button type="submit" variant="primary" disabled={reply.isPending}>
            Prepare reply for approval
          </Button>
        </form>
      )}
      {job.status === 'awaiting_review' && (
        <p className="text-sm">
          The reply with the filled form is waiting for you. <Link to="/activity" className="underline">Review and approve it</Link>.
        </p>
      )}
    </Card>
  );
}
