import { Link } from '@tanstack/react-router';
import { Sparkles } from 'lucide-react';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { IMAP_PRESETS, useAddImapAccount, useConnectAnotherGoogle, useGoogleStatus } from '@/api/googleHooks';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Input, Label, Select } from '@/components/ui/input';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

// -------------------------------------------------------------------------------------
// Add Mailbox Dialog
// -------------------------------------------------------------------------------------
export function AddMailboxDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [tab, setTab] = useState<'google' | 'imap'>('google');
  const googleStatus = useGoogleStatus();
  const connectGoogle = useConnectAnotherGoogle();
  const addImap = useAddImapAccount();
  const toast = useUi((s) => s.toast);

  const [imapForm, setImapForm] = useState({
    user: '',
    password: '',
    from_name: '',
    imap_host: 'outlook.office365.com',
    smtp_host: 'smtp-mail.outlook.com',
    smtp_port: 587,
  });

  const handleConnectGoogle = () => {
    connectGoogle.mutate(['mail.read', 'mail.compose', 'mail.send', 'mail.modify'], {
      onSuccess: (r) => {
        window.open(r.url, '_blank', 'noopener');
        onOpenChange(false);
      },
      onError: (e) =>
        toast({ title: 'Google Connect Failed', body: errorMessage(e), kind: 'error' }),
    });
  };

  const handleSaveImap = (e: React.FormEvent) => {
    e.preventDefault();
    addImap.mutate(imapForm, {
      onSuccess: () => {
        toast({
          title: 'Mailbox Added',
          body: `Added ${imapForm.user} successfully`,
          kind: 'info',
        });
        onOpenChange(false);
      },
      onError: (err) =>
        toast({ title: 'Could not add mailbox', body: errorMessage(err), kind: 'error' }),
    });
  };

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Connect Mailbox"
      description="Connect multiple Gmail or IMAP mailboxes to read and intelligently categorize today's emails."
    >
      <div className="flex border-b border-line mb-4">
        <button
          type="button"
          onClick={() => setTab('google')}
          className={cn(
            'px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors cursor-pointer',
            tab === 'google'
              ? 'border-accent text-accent'
              : 'border-transparent text-muted hover:text-fg',
          )}
        >
          Google (Gmail)
        </button>
        <button
          type="button"
          onClick={() => setTab('imap')}
          className={cn(
            'px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors cursor-pointer',
            tab === 'imap'
              ? 'border-accent text-accent'
              : 'border-transparent text-muted hover:text-fg',
          )}
        >
          Other Mailbox (IMAP)
        </button>
      </div>

      {tab === 'google' ? (
        <div className="space-y-4">
          <p className="text-xs text-muted leading-relaxed">
            Connect another Gmail account. Google will ask you to select which Google account to
            authorize.
          </p>
          {!googleStatus.data?.client_configured ? (
            <div className="rounded-lg border border-warn/40 bg-warn/10 p-3 text-xs text-warn">
              Please configure your Google OAuth Client ID first in{' '}
              <Link to="/settings/connections" className="underline font-semibold">
                Settings &gt; Connectors
              </Link>
              .
            </div>
          ) : (
            <Button
              variant="primary"
              className="w-full"
              disabled={connectGoogle.isPending}
              onClick={handleConnectGoogle}
            >
              <Sparkles size={14} className="mr-2" />
              Sign In with Google Account
            </Button>
          )}
        </div>
      ) : (
        <form onSubmit={handleSaveImap} className="space-y-3">
          <div>
            <Label htmlFor="mb-preset">Mail Provider Preset</Label>
            <Select
              id="mb-preset"
              defaultValue="Outlook / Hotmail"
              onChange={(e) => {
                const preset = IMAP_PRESETS[e.target.value];
                if (preset) {
                  setImapForm((prev) => ({ ...prev, ...preset }));
                }
              }}
            >
              {Object.keys(IMAP_PRESETS).map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </Select>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <Label htmlFor="mb-imap">IMAP Host</Label>
              <Input
                id="mb-imap"
                value={imapForm.imap_host}
                onChange={(e) => setImapForm({ ...imapForm, imap_host: e.target.value })}
                required
              />
            </div>
            <div>
              <Label htmlFor="mb-smtp">SMTP Host</Label>
              <Input
                id="mb-smtp"
                value={imapForm.smtp_host}
                onChange={(e) => setImapForm({ ...imapForm, smtp_host: e.target.value })}
                required
              />
            </div>
          </div>
          <div>
            <Label htmlFor="mb-user">Email Address</Label>
            <Input
              id="mb-user"
              type="email"
              placeholder="you@company.com"
              value={imapForm.user}
              onChange={(e) => setImapForm({ ...imapForm, user: e.target.value })}
              required
            />
          </div>
          <div>
            <Label htmlFor="mb-pass">App Password</Label>
            <Input
              id="mb-pass"
              type="password"
              placeholder="Use an app-specific password"
              value={imapForm.password}
              onChange={(e) => setImapForm({ ...imapForm, password: e.target.value })}
              required
            />
          </div>
          <div>
            <Label htmlFor="mb-name">Display Name (Optional)</Label>
            <Input
              id="mb-name"
              placeholder="e.g. Work Mailbox"
              value={imapForm.from_name}
              onChange={(e) => setImapForm({ ...imapForm, from_name: e.target.value })}
            />
          </div>
          <Button
            type="submit"
            variant="primary"
            className="w-full mt-2"
            disabled={addImap.isPending || !imapForm.user}
          >
            Save Mailbox
          </Button>
        </form>
      )}
    </Dialog>
  );
}
