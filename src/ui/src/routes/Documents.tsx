import { Trash2, Upload } from 'lucide-react';
import { useRef, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useDeleteDoc, useDocs, useFillDoc, useInspect, usePdfJobs, useUploadDoc, type Doc } from '@/api/docHooks';
import { FormPanel } from '@/features/documents/FormPanel';
import { JobPanel } from '@/features/documents/JobPanel';
import { PdfViewer } from '@/features/documents/PdfViewer';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton, Spinner } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

const kb = (n: number) => (n < 1024 ? `${n} B` : n < 1024 ** 2 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1024 ** 2).toFixed(1)} MB`);

function Viewer({ doc, onOpen }: { doc: Doc; onOpen: (id: string) => void }) {
  const isPdf = doc.name.toLowerCase().endsWith('.pdf');
  const info = useInspect(doc.id, isPdf);
  const fill = useFillDoc();
  const toast = useUi((s) => s.toast);
  if (!isPdf)
    return (
      <Card>
        <b className="text-sm">{doc.name}</b>
        <p className="mt-1 text-sm text-muted">Only PDFs can be previewed. <a className="underline" href={`/api/documents/${doc.id}/file`} download>Download</a></p>
      </Card>
    );
  const fields = info.data?.fields ?? [];
  return (
    <div className="grid gap-3 xl:grid-cols-[1fr_20rem]">
      <PdfViewer key={doc.id} id={doc.id} name={doc.name} info={info.data} />
      <aside aria-label="Form" className="space-y-2">
        <CardTitle>Form fields</CardTitle>
        {info.isLoading ? (
          <Spinner />
        ) : info.error ? (
          <p className="text-sm text-warn">{errorMessage(info.error)}</p>
        ) : fields.length ? (
          <FormPanel
            key={doc.id}
            fields={fields}
            submitLabel="Fill a copy"
            busy={fill.isPending}
            onSubmit={(v) =>
              fill.mutate(
                { id: doc.id, values: v },
                {
                  onSuccess: (r) => {
                    toast({ title: 'Filled copy saved', body: r.document.name, kind: 'info' });
                    onOpen(r.document.id);
                  },
                  onError: (e) => toast({ title: 'Could not fill the form', body: errorMessage(e), kind: 'error' }),
                },
              )
            }
          />
        ) : (
          <p className="text-sm text-muted">{info.data?.scanned ? 'This looks like a scan with no fillable fields.' : 'This PDF has no fillable fields.'}</p>
        )}
      </aside>
    </div>
  );
}

export function DocumentsPage() {
  const [q, setQ] = useState('');
  const docs = useDocs(q);
  const jobs = usePdfJobs();
  const upload = useUploadDoc();
  const del = useDeleteDoc();
  const toast = useUi((s) => s.toast);
  const [sel, setSel] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<Doc | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  if (docs.isLoading)
    return (
      <Page title="Documents">
        <Skeleton variant="line" count={6} />
      </Page>
    );
  if (docs.error || !docs.data) return <ErrorState error={docs.error} retry={() => void docs.refetch()} />;
  const list = docs.data.documents;
  const current = list.find((d) => d.id === sel) ?? null;
  const activeJobs = (jobs.data?.jobs ?? []).filter((j) => j.status !== 'sent' && j.status !== 'rejected').slice(0, 3);
  return (
    <Page
      title="Documents"
      bodyClassName="space-y-4"
      actions={
        <>
        <Input aria-label="Search documents" placeholder="Search names and text" className="w-56 max-w-full" value={q} onChange={(e) => setQ(e.target.value)} />
        <Button onClick={() => input.current?.click()} disabled={upload.isPending}>
          <Upload size={14} /> Upload
        </Button>
        <input ref={input} type="file" hidden aria-label="Upload a document" accept=".pdf,.csv,.txt,.md,.json,.png,.jpg,.jpeg" onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f, { onSuccess: (d) => setSel(d.id), onError: fail('Upload failed') }); e.target.value = ''; }} />
        </>
      }
    >
      {activeJobs.map((j) => (
        <JobPanel key={j.id} job={j} onOpen={setSel} />
      ))}
      <div className="grid gap-4 lg:grid-cols-[20rem_1fr]">
        <section aria-label="Documents" className="space-y-2">
          {list.length ? (
            <ul className="divide-y divide-line rounded-xl border border-line bg-panel text-sm">
              {list.map((d) => (
                <li key={d.id} className="flex items-center gap-2 px-2.5 py-2">
                  <button className={cn('min-w-0 flex-1 cursor-pointer rounded text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent', d.id === sel && 'font-semibold')} onClick={() => setSel(d.id)}>
                    <div className="truncate">{d.name}</div>
                    <div className="truncate text-xs text-muted">{d.snippet ? d.snippet : `${kb(d.size)}${d.pages ? ` · ${d.pages} pages` : ''}`}</div>
                  </button>
                  <Badge>{d.source}</Badge>
                  <button aria-label={`Delete ${d.name}`} className="cursor-pointer text-muted hover:text-bad" onClick={() => setConfirm(d)}>
                    <Trash2 size={14} />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <Empty title={q ? 'No matching documents' : 'No documents yet'} hint="Upload a PDF or CSV, or ask the assistant to save an email attachment or a download here." />
          )}
        </section>
        <section aria-label="Viewer" className="min-w-0">{current ? <Viewer doc={current} onOpen={setSel} /> : <Empty title="Select a document" />}</section>
      </div>
      <Dialog open={!!confirm} onOpenChange={(v) => !v && setConfirm(null)} title={`Delete ${confirm?.name ?? ''}?`} description="The file is removed from Kai. Copies you sent or downloaded are not affected.">
        <div className="flex justify-end gap-2">
          <Button onClick={() => setConfirm(null)}>Cancel</Button>
          <Button variant="danger" onClick={() => confirm && del.mutate(confirm.id, { onSuccess: () => { if (sel === confirm.id) setSel(null); setConfirm(null); }, onError: fail('Could not delete') })}>
            Delete
          </Button>
        </div>
      </Dialog>
    </Page>
  );
}
