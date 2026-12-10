import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  backupUrl,
  useBackupNow,
  useBackups,
  useCancelRestore,
  useDeleteBackup,
  useRestoreBackup,
  useSaveBackupSettings,
  useSecurityStatus,
  type BackupRow,
  type BackupSettings,
} from '@/api/backupHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Dialog } from '@/components/ui/dialog';
import { Input, Label } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { Switch } from '@/components/ui/switch';
import { useUi } from '@/store/ui';

const KIND: Record<BackupRow['kind'], string> = { auto: 'Daily', manual: 'Manual', prerestore: 'Before restore' };

function size(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}

/** The security flag from /api/health/security: shown when the API token is off or the server is reachable from other machines. */
export function SecurityNotice() {
  const s = useSecurityStatus();
  if (!s.data || s.data.level === 'ok') return null;
  const danger = s.data.level === 'danger';
  return (
    <div role={danger ? 'alert' : 'status'} className={danger ? 'rounded-lg border border-bad/50 bg-bad/5 p-3 text-sm text-bad' : 'rounded-lg border border-line bg-panel p-3 text-xs text-muted'}>
      {s.data.warning}
    </div>
  );
}

export function BackupsSettings() {
  const q = useBackups();
  const now = useBackupNow();
  const remove = useDeleteBackup();
  const restore = useRestoreBackup();
  const cancel = useCancelRestore();
  const save = useSaveBackupSettings();
  const toast = useUi((s) => s.toast);
  const [d, setD] = useState<BackupSettings | null>(null);
  const [confirm, setConfirm] = useState<BackupRow | null>(null);
  const [passphrase, setPassphrase] = useState('');
  useEffect(() => {
    if (q.data) setD(q.data.settings);
  }, [q.data]);
  if (q.isLoading || !d) return q.isError ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : <Skeleton variant="card" count={2} />;
  const data = q.data!;
  const err = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  const bad = d.hour < 0 || d.hour > 23 || d.keep < 1 || d.keep > 60 || !Number.isInteger(d.hour) || !Number.isInteger(d.keep);
  const closeConfirm = () => {
    setConfirm(null);
    setPassphrase('');
  };
  return (
    <div className="space-y-4">
      <SecurityNotice />
      <Card className="space-y-3">
        <CardTitle>Automatic backups</CardTitle>
        <p className="text-xs text-muted">
          Once a day Kai saves its database, documents, notes and workspace to a backup file on this computer. It keeps the newest daily backups plus one from each of the last 4 weeks.
          {data.encryption ? ' Backups are encrypted with your backup passphrase.' : ' Backups are not encrypted. Set KAI_BACKUP_PASSPHRASE in .env to encrypt them.'}
        </p>
        <Switch checked={d.enabled} onCheckedChange={(v) => setD({ ...d, enabled: v })} label="Back up every day" />
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label htmlFor="bk-hour">Hour of the day (0-23)</Label>
            <Input id="bk-hour" type="number" min={0} max={23} value={d.hour} onChange={(e) => setD({ ...d, hour: Number(e.target.value) })} />
          </div>
          <div>
            <Label htmlFor="bk-keep">Daily backups to keep (1-60)</Label>
            <Input id="bk-keep" type="number" min={1} max={60} value={d.keep} onChange={(e) => setD({ ...d, keep: Number(e.target.value) })} />
          </div>
        </div>
        <div className="flex items-center gap-3">
          <Button variant="primary" disabled={save.isPending || bad} onClick={() => save.mutate(d, { onSuccess: () => toast({ title: 'Backup settings saved', kind: 'success' }), onError: err('Could not save') })}>
            Save
          </Button>
          {bad && <span className="text-xs text-bad">One of the numbers is outside its allowed range.</span>}
        </div>
      </Card>

      <Card className="space-y-3">
        <div className="flex items-center justify-between gap-2">
          <CardTitle>Backups on this computer</CardTitle>
          <Button disabled={now.isPending} onClick={() => now.mutate(undefined, { onSuccess: (r) => toast({ title: 'Backup made', body: `${r.name} (${size(r.size_bytes)})`, kind: 'success' }), onError: err('Backup failed') })}>
            {now.isPending ? 'Backing up…' : 'Back up now'}
          </Button>
        </div>
        {data.pending_restore && (
          <div role="status" className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-accent/50 bg-accent/5 p-3 text-sm">
            <span>A restore from {data.pending_restore.name ?? 'a backup'} is ready. Restart Kai to apply it; a copy of the current state is saved first.</span>
            <Button size="sm" variant="ghost" disabled={cancel.isPending} onClick={() => cancel.mutate(undefined, { onError: err('Could not cancel') })}>
              Cancel restore
            </Button>
          </div>
        )}
        {data.backups.length ? (
          <ul className="divide-y divide-line/60">
            {data.backups.map((b) => (
              <li key={b.name} className="flex flex-wrap items-center gap-2 py-2 text-sm">
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{new Date(b.created_at).toLocaleString()}</span>
                  <span className="block truncate text-xs text-muted">{b.name}</span>
                </span>
                <Badge>{KIND[b.kind]}</Badge>
                {b.encrypted && <Badge tone="accent">Encrypted</Badge>}
                <span className="w-20 text-right text-xs tabular-nums text-muted">{size(b.size_bytes)}</span>
                <a href={backupUrl(b.name)} download={b.name} className="inline-flex h-7 items-center rounded-lg border border-line bg-panel px-2.5 text-xs text-fg no-underline hover:border-accent">
                  Download
                </a>
                <Button size="sm" onClick={() => setConfirm(b)} aria-label={`Restore ${b.name}`}>
                  Restore
                </Button>
                <Button size="sm" variant="danger" disabled={remove.isPending} aria-label={`Delete ${b.name}`}
                  onClick={() => remove.mutate(b.name, { onSuccess: () => toast({ title: 'Backup deleted', kind: 'success' }), onError: err('Could not delete') })}>
                  Delete
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted">No backups yet.</p>
        )}
      </Card>

      <Dialog open={confirm !== null} onOpenChange={(v) => !v && closeConfirm()} title="Restore this backup?"
        description="Everything Kai knows will be replaced with this backup when Kai restarts. A copy of the current state is saved first.">
        {confirm && (
          <div className="space-y-3">
            <p className="text-sm">{new Date(confirm.created_at).toLocaleString()} ({size(confirm.size_bytes)})</p>
            {confirm.encrypted && (
              <div>
                <Label htmlFor="bk-pass">Passphrase (leave empty to use the one in .env)</Label>
                <Input id="bk-pass" type="password" autoComplete="off" value={passphrase} onChange={(e) => setPassphrase(e.target.value)} />
              </div>
            )}
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={closeConfirm}>Keep current data</Button>
              <Button variant="danger" disabled={restore.isPending}
                onClick={() => restore.mutate({ name: confirm.name, passphrase }, {
                  onSuccess: () => { closeConfirm(); toast({ title: 'Restore ready', body: 'Restart Kai to apply it.', kind: 'success' }); },
                  onError: err('Could not restore'),
                })}>
                Restore on restart
              </Button>
            </div>
          </div>
        )}
      </Dialog>
    </div>
  );
}
