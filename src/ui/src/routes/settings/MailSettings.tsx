import { Mail, Plus, Star, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  type MailAccount,
  useDeleteMailAccount,
  useMailAccounts,
  useUpdateMailAccountPrefs,
} from '@/api/googleHooks';
import { Button } from '@/components/ui/button';
import { Card, CardHeader, CardTitle } from '@/components/ui/card';
import { Input, Label, Select } from '@/components/ui/input';
import { Empty, Skeleton } from '@/components/ui/states';
import { AddMailboxDialog } from '@/features/mail/AddMailboxDialog';
import { useUi } from '@/store/ui';

const COLORS = [
  { id: '#2563EB', name: 'Blue' },
  { id: '#16A34A', name: 'Green' },
  { id: '#7C3AED', name: 'Purple' },
  { id: '#D97706', name: 'Amber' },
  { id: '#0D9488', name: 'Teal' },
  { id: '#E11D48', name: 'Rose' },
];

function MailboxRow({ acct }: { acct: MailAccount }) {
  const [label, setLabel] = useState(acct.label || '');
  const [color, setColor] = useState(acct.color || '#2563EB');
  const updatePrefs = useUpdateMailAccountPrefs();
  const deleteAcct = useDeleteMailAccount();
  const toast = useUi((s) => s.toast);

  const save = (patch: Partial<MailAccount>) => {
    updatePrefs.mutate(
      { accountId: acct.id, patch },
      {
        onSuccess: () => toast({ title: 'Mailbox updated', body: acct.email, kind: 'info' }),
        onError: (e) => toast({ title: 'Update failed', body: errorMessage(e), kind: 'error' }),
      },
    );
  };

  return (
    <Card className="p-4 space-y-3 border border-line bg-panel">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className="h-3 w-3 rounded-full shrink-0" style={{ backgroundColor: color }} />
          <div>
            <div className="text-sm font-semibold text-fg">
              {acct.label ? `${acct.label} · ${acct.email}` : acct.email}
            </div>
            <div className="text-xs text-muted uppercase">{acct.provider}</div>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <Button
            size="sm"
            variant={acct.is_default_sender ? 'primary' : 'outline'}
            onClick={() => save({ is_default_sender: !acct.is_default_sender })}
            title="Default sender for new mail"
          >
            <Star size={13} className="mr-1" />
            {acct.is_default_sender ? 'Default sender' : 'Set default'}
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="text-bad-fg"
            onClick={() => deleteAcct.mutate(acct.id)}
            title="Disconnect mailbox"
          >
            <Trash2 size={14} className="mr-1" />
            Disconnect
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-4 pt-2 border-t border-line">
        <div>
          <Label htmlFor={`lbl-${acct.id}`}>Label</Label>
          <div className="flex gap-1.5">
            <Input
              id={`lbl-${acct.id}`}
              value={label}
              placeholder="e.g. Work"
              onChange={(e) => setLabel(e.target.value)}
              onBlur={() => {
                if (label !== (acct.label || '')) save({ label });
              }}
              className="h-8 text-xs"
            />
          </div>
        </div>

        <div>
          <Label htmlFor={`clr-${acct.id}`}>Color</Label>
          <Select
            id={`clr-${acct.id}`}
            value={color}
            onChange={(e) => {
              setColor(e.target.value);
              save({ color: e.target.value });
            }}
            className="h-8 text-xs"
          >
            {COLORS.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </div>

        <div>
          <Label htmlFor={`acc-${acct.id}`}>Agent Access</Label>
          <Select
            id={`acc-${acct.id}`}
            value={acct.agent_access || 'send'}
            onChange={(e) => save({ agent_access: e.target.value as MailAccount['agent_access'] })}
            className="h-8 text-xs"
          >
            <option value="off">Off</option>
            <option value="read">Read only</option>
            <option value="draft">Draft</option>
            <option value="send">Send (with approval)</option>
          </Select>
        </div>

        <div className="flex items-end">
          <label className="flex items-center gap-2 text-xs font-medium text-fg cursor-pointer h-8">
            <input
              type="checkbox"
              checked={acct.triage_enabled ?? true}
              onChange={(e) => save({ triage_enabled: e.target.checked })}
              className="rounded border-line"
            />
            Triage on arrival
          </label>
        </div>
      </div>
    </Card>
  );
}

export function MailSettings() {
  const accountsQuery = useMailAccounts();
  const [addOpen, setAddOpen] = useState(false);
  const accounts = accountsQuery.data?.accounts || [];

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Mail size={16} className="text-accent" />
              Mailboxes
            </CardTitle>
            <p className="text-xs text-muted mt-0.5">
              Set labels, colors, default sender, agent permissions, and arrival triage per mailbox.
            </p>
          </div>
          <Button size="sm" variant="primary" onClick={() => setAddOpen(true)}>
            <Plus size={14} className="mr-1" />
            Add Mailbox
          </Button>
        </CardHeader>
      </Card>

      {accountsQuery.isLoading ? (
        <Skeleton variant="line" count={4} label="Loading mailboxes…" />
      ) : accounts.length === 0 ? (
        <Empty
          icon={<Mail size={20} />}
          title="No mailboxes connected"
          hint="Connect Gmail or add an IMAP/SMTP mailbox to start."
          action={
            <Button variant="primary" onClick={() => setAddOpen(true)}>
              <Plus size={14} className="mr-1" />
              Connect Mailbox
            </Button>
          }
        />
      ) : (
        <div className="space-y-3">
          {accounts.map((a) => (
            <MailboxRow key={a.id} acct={a} />
          ))}
        </div>
      )}

      <AddMailboxDialog open={addOpen} onOpenChange={setAddOpen} />
    </div>
  );
}
