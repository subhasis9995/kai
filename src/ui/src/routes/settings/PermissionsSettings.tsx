import { useState } from 'react';
import { useAddDesktopApp, useAddGrant, usePermissions, useRevokeDesktopApp, useRevokeGrant, useSetAutonomy } from '@/api/agentHooks';
import { errorMessage } from '@/api/client';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Select } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

const LEVELS: Record<string, [string, string]> = {
  ask_always: ['Ask always', 'Every action beyond reading needs your approval.'],
  ask_external: ['Ask for outside actions (recommended)', 'Local work runs; sending, posting, deleting and paying always ask.'],
  trusted_routines: ['Trusted routines', 'Routines you approved may do local work unattended. Outside actions still ask.'],
};

/** Exported so the onboarding wizard (PC-38, `/welcome`) can embed the SAME autonomy control instead
 * of re-implementing it. Renders nothing while permissions are loading/erroring (the wizard step
 * decides its own loading/error chrome around it). */
export function AutonomyCard() {
  const p = usePermissions();
  const setLevel = useSetAutonomy();
  const toast = useUi((s) => s.toast);
  const err = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  if (!p.data) return null;
  return (
    <Card>
      <CardTitle>Autonomy</CardTitle>
      <p className="mb-3 text-xs text-muted">How much the agent may do without asking. Payments and credentials are never autonomous.</p>
      <div className="space-y-2" role="radiogroup" aria-label="Autonomy level">
        {p.data.levels.map((l) => (
          <label key={l} className="flex cursor-pointer items-start gap-2 text-sm">
            <input type="radio" name="autonomy" checked={p.data.autonomy === l} onChange={() => setLevel.mutate(l, { onError: err('Could not change autonomy') })} />
            <span>
              <b>{LEVELS[l]?.[0] ?? l}</b>
              <span className="block text-xs text-muted">{LEVELS[l]?.[1]}</span>
            </span>
          </label>
        ))}
      </div>
    </Card>
  );
}

/** Exported so the onboarding wizard (PC-38, `/welcome`) can embed the SAME desktop-grants control. */
export function DesktopAppsCard() {
  const p = usePermissions();
  const addApp = useAddDesktopApp();
  const revokeApp = useRevokeDesktopApp();
  const toast = useUi((s) => s.toast);
  const [app, setApp] = useState('');
  const err = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  if (!p.data) return null;
  return (
    <Card>
      <CardTitle>Desktop app permissions</CardTitle>
      <p className="mb-3 text-xs text-muted">Apps the agent may perceive and control on your desktop (real mouse/keyboard). Nothing is granted by default - add an app before asking Kai to work in it.</p>
      <form
        className="mb-3 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!app.trim()) return;
          addApp.mutate(app.trim(), { onSuccess: () => setApp(''), onError: err('Could not add app') });
        }}
      >
        <Input aria-label="Application" placeholder="notepad.exe" className="max-w-xs" value={app} onChange={(e) => setApp(e.target.value)} />
        <Button type="submit" variant="primary" disabled={addApp.isPending}>
          Allow
        </Button>
      </form>
      {p.data.desktop_apps.length ? (
        <ul className="divide-y divide-line text-sm">
          {p.data.desktop_apps.map((a) => (
            <li key={a.app} className="flex items-center gap-2 py-1.5">
              <b>{a.app}</b>
              <Button className="ml-auto" size="sm" variant="danger" onClick={() => revokeApp.mutate(a.app, { onError: err('Could not revoke') })}>
                Revoke
              </Button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted">No apps allowed yet.</p>
      )}
    </Card>
  );
}

export function PermissionsSettings() {
  const p = usePermissions();
  const add = useAddGrant();
  const revoke = useRevokeGrant();
  const toast = useUi((s) => s.toast);
  const [domain, setDomain] = useState('');
  const [kind, setKind] = useState('interact');
  if (p.isLoading) return <Skeleton variant="card" count={2} />;
  if (p.error || !p.data) return <ErrorState error={p.error} retry={() => void p.refetch()} />;
  const err = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  return (
    <div className="space-y-4">
      <AutonomyCard />
      <Card>
        <CardTitle>Site permissions</CardTitle>
        <p className="mb-3 text-xs text-muted">read = open pages · interact = click and type · login = use saved credentials.</p>
        <form
          className="mb-3 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (!domain.trim()) return;
            add.mutate({ domain: domain.trim(), kind }, { onSuccess: () => setDomain(''), onError: err('Could not add permission') });
          }}
        >
          <Input aria-label="Domain" placeholder="example.com" className="max-w-xs" value={domain} onChange={(e) => setDomain(e.target.value)} />
          <Select aria-label="Permission kind" value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="read">read</option>
            <option value="interact">interact</option>
            <option value="login">login</option>
            <option value="script">script (run JavaScript)</option>
            <option value="cookies">cookies (read/set)</option>
          </Select>
          <Button type="submit" variant="primary" disabled={add.isPending}>
            Allow
          </Button>
        </form>
        {p.data.grants.length ? (
          <ul className="divide-y divide-line text-sm">
            {p.data.grants.map((g) => (
              <li key={`${g.domain}:${g.kind}`} className="flex items-center gap-2 py-1.5">
                <b>{g.domain}</b>
                <Badge tone={g.kind === 'login' ? 'warn' : 'neutral'}>{g.kind}</Badge>
                <Button className="ml-auto" size="sm" variant="danger" onClick={() => revoke.mutate({ domain: g.domain, kind: g.kind }, { onError: err('Could not revoke') })}>
                  Revoke
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted">No sites allowed yet. The agent asks the first time it needs one.</p>
        )}
      </Card>
      <DesktopAppsCard />
      <Card>
        <CardTitle>Saved secrets</CardTitle>
        <p className="mb-2 text-xs text-muted">Stored encrypted with your Windows account. The model only ever sees the name, never the value.</p>
        {p.data.vault.length ? <div className="flex flex-wrap gap-1.5">{p.data.vault.map((n) => <Badge key={n}>{n}</Badge>)}</div> : <p className="text-sm text-muted">None saved.</p>}
      </Card>
    </div>
  );
}
