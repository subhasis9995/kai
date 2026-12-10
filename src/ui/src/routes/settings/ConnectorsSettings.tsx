import { useState } from 'react';
import { errorMessage } from '@/api/client';
import {
  SCOPE_LABEL,
  useConnectGoogle,
  useDisconnectAllGoogle,
  useDisconnectGoogle,
  useGoogleStatus,
  useSetActiveGoogleAccount,
  useSetClient,
  useSetTasksSyncEnabled,
  useSyncTasksNow,
  useTasksSyncStatus,
} from '@/api/googleHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Collapsible } from '@/components/ui/collapsible';
import { Input, Label } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

const STEPS = [
  'Open console.cloud.google.com and create a project (any name).',
  'APIs & Services → Library: enable the Gmail API and the Google Calendar API.',
  'APIs & Services → OAuth consent screen: choose External, fill the app name and your email, and add yourself as a test user.',
  'APIs & Services → Credentials → Create credentials → OAuth client ID.',
  'Application type: Desktop app. Create it.',
  'Copy the Client ID (ends with .apps.googleusercontent.com) and the Client secret.',
  'Paste them below and press Save.',
  'Tick what Kai may do and press Connect. Google opens in your browser: approve, then come back here.',
];

/** Exported so the onboarding wizard (PC-38, `/welcome`) can embed the SAME connect flow instead of
 * reinventing Google OAuth. */
export function GoogleCard() {
  const s = useGoogleStatus();
  const setClient = useSetClient();
  const connect = useConnectGoogle();
  const disconnect = useDisconnectGoogle();
  const disconnectAll = useDisconnectAllGoogle();
  const setActiveAccount = useSetActiveGoogleAccount();
  const toast = useUi((st) => st.toast);
  const [id, setId] = useState('');
  const [secret, setSecret] = useState('');
  const [scopes, setScopes] = useState<string[]>(['mail.read', 'calendar.read']);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  if (s.isLoading) return <Skeleton variant="card" count={2} />;
  if (s.error || !s.data) return <ErrorState error={s.error} retry={() => void s.refetch()} />;
  const g = s.data;
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle>Google (Gmail + Calendar)</CardTitle>
        <Badge tone={g.connected ? 'ok' : g.status === 'needs_reconnect' ? 'warn' : 'neutral'}>{g.connected ? `connected · ${g.email}` : g.status === 'needs_reconnect' ? 'needs reconnect' : 'not connected'}</Badge>
      </div>
      {g.connected ? (
        <div className="space-y-3 text-sm">
          <div className="flex flex-wrap gap-1.5">{g.scopes.filter((k) => k !== 'identity').map((k) => <Badge key={k}>{SCOPE_LABEL[k] ?? k}</Badge>)}</div>
          
          {/* Connected Google Accounts List */}
          {g.accounts && g.accounts.length > 0 && (
            <div className="space-y-1.5 pt-1 border-t border-line">
              <div className="text-xs font-semibold text-muted">Connected Google Accounts:</div>
              <ul className="divide-y divide-line rounded-lg border border-line bg-panel text-xs">
                {g.accounts.map((acct: { email: string; is_active: boolean }) => (
                  <li key={acct.email} className="flex items-center justify-between p-2">
                    <div className="flex items-center gap-2">
                      <span className={cn('h-2 w-2 rounded-full', acct.is_active ? 'bg-ok' : 'bg-muted')} />
                      <span className="font-medium text-fg">{acct.email}</span>
                      {acct.is_active ? (
                        <Badge tone="ok">Active</Badge>
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="h-6 px-2 text-xs text-muted hover:text-accent"
                          disabled={setActiveAccount.isPending}
                          onClick={() =>
                            setActiveAccount.mutate(acct.email, {
                              onSuccess: () => toast({ title: 'Active Account Switched', body: acct.email, kind: 'info' }),
                              onError: fail('Could not switch active account'),
                            })
                          }
                        >
                          Make Active
                        </Button>
                      )}
                    </div>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-xs text-muted hover:text-bad"
                      disabled={disconnect.isPending}
                      onClick={() =>
                        disconnect.mutate(acct.email, {
                          onSuccess: () => toast({ title: 'Disconnected', body: `Removed ${acct.email}`, kind: 'info' }),
                          onError: fail('Could not disconnect'),
                        })
                      }
                    >
                      Disconnect
                    </Button>
                  </li>
                ))}
              </ul>
            </div>
          )}

          <p className="text-xs text-muted">Want more access (for example to send mail)? Tick more below and press Connect again. Nothing is sent or changed without your approval.</p>
        </div>
      ) : (
        <Collapsible
          variant="subtle"
          defaultOpen={!g.client_configured}
          title="How to get your own Google sign-in (one time, about 5 minutes)"
          className="my-1"
        >
          <ol className="mt-1 list-decimal space-y-1 pl-5 text-xs text-muted">{STEPS.map((t) => <li key={t}>{t}</li>)}</ol>
        </Collapsible>
      )}
      {!g.connected && (
        <form
          className="grid gap-2 sm:grid-cols-[1fr_1fr_auto]"
          onSubmit={(e) => {
            e.preventDefault();
            setClient.mutate({ client_id: id.trim(), client_secret: secret.trim() }, { onSuccess: () => { setId(''); setSecret(''); toast({ title: 'Saved', body: 'Client saved securely.', kind: 'info' }); }, onError: fail('Could not save') });
          }}
        >
          <div>
            <Label htmlFor="gid">Client ID</Label>
            <Input id="gid" placeholder={g.client_configured ? 'saved · paste a new one to replace' : '1234-abc.apps.googleusercontent.com'} value={id} onChange={(e) => setId(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="gsec">Client secret</Label>
            <Input id="gsec" type="password" autoComplete="off" placeholder={g.client_configured ? 'saved' : ''} value={secret} onChange={(e) => setSecret(e.target.value)} />
          </div>
          <Button type="submit" className="self-end" disabled={!id.trim() || setClient.isPending}>
            Save
          </Button>
        </form>
      )}
      <fieldset className="space-y-1">
        <legend className="mb-1 text-xs text-muted">Allow</legend>
        {Object.entries(SCOPE_LABEL).map(([k, label]) => (
          <label key={k} className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={scopes.includes(k) || g.scopes.includes(k)} disabled={g.scopes.includes(k)} onChange={(e) => setScopes((cur) => (e.target.checked ? [...cur, k] : cur.filter((x) => x !== k)))} />
            {label}
          </label>
        ))}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          disabled={!g.client_configured || connect.isPending}
          onClick={() =>
            connect.mutate([...new Set([...g.scopes.filter((k) => k !== 'identity'), ...scopes])], {
              onSuccess: (r) => window.open(r.url, '_blank', 'noopener'),
              onError: fail('Could not start the connection'),
            })
          }
        >
          {g.connected ? 'Update permissions' : 'Connect Google'}
        </Button>
        {g.connected && (
          <Button
            variant="outline"
            disabled={!g.client_configured}
            onClick={() =>
              connect.mutate([...new Set([...g.scopes.filter((k) => k !== 'identity'), ...scopes])], {
                onSuccess: (r) => window.open(r.url, '_blank', 'noopener'),
                onError: fail('Could not start connection'),
              })
            }
          >
            Connect Another Google Account
          </Button>
        )}
        {g.connected && (
          <Button
            variant="danger"
            disabled={disconnectAll.isPending}
            onClick={() =>
              disconnectAll.mutate(undefined, {
                onSuccess: () => toast({ title: 'All Accounts Disconnected', kind: 'info' }),
                onError: fail('Could not disconnect'),
              })
            }
          >
            Disconnect All
          </Button>
        )}
      </div>
    </Card>
  );
}

export function TasksSyncCard() {
  const s = useTasksSyncStatus();
  const setEnabled = useSetTasksSyncEnabled();
  const syncNow = useSyncTasksNow();
  const toast = useUi((st) => st.toast);
  const fail = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  if (s.isLoading) return <Skeleton variant="card" count={2} />;
  if (s.error || !s.data) return <ErrorState error={s.error} retry={() => void s.refetch()} />;
  const t = s.data;
  return (
    <Card className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <CardTitle>Google Tasks sync</CardTitle>
        <Badge tone={t.connected ? 'ok' : 'neutral'}>{t.connected ? 'connected' : 'not connected'}</Badge>
      </div>
      <p className="text-xs text-muted">Two-way sync between your to-do list and Google Tasks. Tick "Sync to-dos with Google Tasks" above and press Connect first.</p>
      <Switch
        checked={t.sync_enabled}
        disabled={!t.connected || setEnabled.isPending}
        onCheckedChange={(v) => setEnabled.mutate(v, { onError: fail('Could not change sync') })}
        label="Sync automatically"
      />
      <Button
        disabled={!t.connected || syncNow.isPending}
        onClick={() =>
          syncNow.mutate(undefined, {
            onSuccess: (r) => toast({ title: 'Synced', body: `${r.created_local + r.created_remote + r.updated_local + r.updated_remote} change(s), ${r.conflicts} conflict(s)`, kind: 'info' }),
            onError: fail('Could not sync'),
          })
        }
      >
        Sync now
      </Button>
    </Card>
  );
}

export function ConnectorsSettings() {
  return (
    <div className="space-y-4">
      <GoogleCard />
      <TasksSyncCard />
    </div>
  );
}
