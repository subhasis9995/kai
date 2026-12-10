import { FilePlus, Folder, FolderPlus, Trash2, Upload } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { errorMessage } from '@/api/client';
import { downloadUrl, fmtBytes, readFile, useDeletePath, useFiles, useMkdir, useUpload, useWriteFile } from '@/api/computerHooks';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Textarea } from '@/components/ui/input';
import { Empty, ErrorState, Spinner } from '@/components/ui/states';
import { PromptDialog } from '@/features/common/ConfirmDialog';
import { useUi } from '@/store/ui';

export function Files() {
  const [dir, setDir] = useState('');
  const files = useFiles(dir);
  const write = useWriteFile();
  const mkdir = useMkdir();
  const del = useDeletePath();
  const upload = useUpload();
  const toast = useUi((s) => s.toast);
  const [open, setOpen] = useState<string | null>(null);
  const [text, setText] = useState('');
  const [dirty, setDirty] = useState(false);
  const [confirm, setConfirm] = useState<{ path: string; dir: boolean } | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const loading = useRef('');
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });

  // Late responses must never overwrite a newer editor buffer: only the latest requested path may apply.
  useEffect(() => {
    if (open === null) return;
    loading.current = open;
    readFile(open)
      .then((f) => {
        if (loading.current === open) {
          setText(f.content);
          setDirty(false);
        }
      })
      .catch(fail('Could not open the file'));
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  const crumbs = dir ? dir.split('/') : [];
  const [asking, setAsking] = useState<'file' | 'folder' | null>(null);
  const newName = (kind: 'file' | 'folder') => setAsking(kind);
  const create = (kind: 'file' | 'folder', name: string) => {
    setAsking(null);
    const path = dir ? `${dir}/${name}` : name;
    if (kind === 'folder') mkdir.mutate(path, { onError: fail('Could not create the folder') });
    else write.mutate({ path, content: '' }, { onSuccess: () => setOpen(path), onError: fail('Could not create the file') });
  };

  if (files.isLoading) return <Spinner />;
  if (files.error || !files.data) return <ErrorState error={files.error} retry={() => void files.refetch()} />;
  const { used_bytes, quota_bytes } = files.data;
  const pct = quota_bytes ? Math.min(100, Math.round((used_bytes / quota_bytes) * 100)) : 0;
  return (
    <div className="grid gap-3 lg:grid-cols-[18rem_1fr]">
      <section aria-label="Workspace files" className="space-y-2">
        <nav aria-label="Path" className="flex flex-wrap items-center gap-1 text-sm">
          <button className="cursor-pointer underline" onClick={() => setDir('')}>
            workspace
          </button>
          {crumbs.map((c, i) => (
            <span key={i} className="flex items-center gap-1">
              /
              <button className="cursor-pointer underline" onClick={() => setDir(crumbs.slice(0, i + 1).join('/'))}>
                {c}
              </button>
            </span>
          ))}
        </nav>
        <div className="flex gap-1.5">
          <Button size="sm" onClick={() => newName('file')}>
            <FilePlus size={14} /> File
          </Button>
          <Button size="sm" onClick={() => newName('folder')}>
            <FolderPlus size={14} /> Folder
          </Button>
          <Button size="sm" onClick={() => fileInput.current?.click()}>
            <Upload size={14} /> Upload
          </Button>
          <input
            ref={fileInput}
            type="file"
            hidden
            aria-label="Upload a file"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) upload.mutate({ dir, file: f }, { onError: fail('Upload failed') });
              e.target.value = '';
            }}
          />
        </div>
        <div className="h-1.5 overflow-hidden rounded bg-fg/10" role="progressbar" aria-label="Workspace usage" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
          <div className={pct > 85 ? 'h-full bg-warn' : 'h-full bg-ok'} style={{ width: `${pct}%` }} />
        </div>
        <div className="text-xs text-muted">
          {fmtBytes(used_bytes)} of {fmtBytes(quota_bytes)}
        </div>
        {files.data.entries.length ? (
          <ul className="divide-y divide-line rounded-xl border border-line bg-panel text-sm">
            {files.data.entries.map((e) => (
              <li key={e.path} className="flex items-center gap-2 px-2.5 py-1.5">
                <button className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left" onClick={() => (e.dir ? setDir(e.path) : setOpen(e.path))}>
                  {e.dir && <Folder size={14} className="shrink-0 text-accent" />}
                  <span className="truncate">{e.name}</span>
                </button>
                {!e.dir && <span className="text-xs text-muted">{fmtBytes(e.size)}</span>}
                <button aria-label={`Delete ${e.name}`} className="cursor-pointer text-muted hover:text-bad" onClick={() => setConfirm({ path: e.path, dir: e.dir })}>
                  <Trash2 size={14} />
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <Empty title="This folder is empty" hint="Create a file, upload one, or let the agent write here." />
        )}
      </section>
      <section aria-label="Editor" className="min-w-0 space-y-2">
        {open === null ? (
          <Empty title="Select a file to view or edit it" />
        ) : (
          <>
            <div className="flex items-center gap-2 text-sm">
              <b className="truncate">{open}</b>
              {dirty && <span className="text-xs text-warn">unsaved</span>}
              <a className="ml-auto text-xs underline" href={downloadUrl(open)} download>
                Download
              </a>
              <Button size="sm" variant="primary" disabled={!dirty || write.isPending} onClick={() => write.mutate({ path: open, content: text }, { onSuccess: () => setDirty(false), onError: fail('Could not save') })}>
                Save
              </Button>
            </div>
            <Textarea aria-label="File contents" className="h-80 font-mono text-xs" value={text} onChange={(e) => { setText(e.target.value); setDirty(true); }} />
          </>
        )}
      </section>
      <Dialog open={!!confirm} onOpenChange={(v) => !v && setConfirm(null)} title={`Delete ${confirm?.path ?? ''}?`} description={confirm?.dir ? 'This folder and everything in it will be removed from the workspace.' : 'This file will be removed from the workspace.'}>
        <div className="flex justify-end gap-2">
          <Button onClick={() => setConfirm(null)}>Cancel</Button>
          <Button
            variant="danger"
            onClick={() => {
              if (!confirm) return;
              del.mutate({ path: confirm.path, recursive: confirm.dir }, { onSuccess: () => { if (open === confirm.path || open?.startsWith(confirm.path + '/')) setOpen(null); setConfirm(null); }, onError: fail('Could not delete') });
            }}
          >
            Delete
          </Button>
        </div>
      </Dialog>
      <PromptDialog
        open={!!asking}
        title={`New ${asking ?? 'file'}`}
        label={`New ${asking ?? 'file'} name`}
        confirmLabel="Create"
        onCancel={() => setAsking(null)}
        onSubmit={(name) => asking && create(asking, name)}
      />
    </div>
  );
}

