import { useState } from 'react';
import { Link } from '@tanstack/react-router';
import { errorMessage, post } from '@/api/client';
import { useAutostart, useMute, useOutputRoot, useSetAutostart, useSetMute, useSetOutputRoot } from '@/api/hooks';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { useUi } from '@/store/ui';
import { SecurityNotice } from './BackupsSettings';

export function GeneralSettings() {
  const auto = useAutostart();
  const setAuto = useSetAutostart();
  const mute = useMute();
  const setMute = useSetMute();
  const root = useOutputRoot();
  const setRoot = useSetOutputRoot();
  const toast = useUi((s) => s.toast);
  const theme = useUi((s) => s.theme);
  const setTheme = useUi((s) => s.setTheme);
  const [path, setPath] = useState<string | null>(null);
  const shown = path ?? root.data?.path ?? '';
  const err = (title: string) => (e: unknown) => toast({ title, body: errorMessage(e), kind: 'error' });
  return (
    <div className="space-y-4">
      <SecurityNotice />
      <Card>
        <CardTitle>Appearance</CardTitle>
        <p className="mb-3 text-xs text-muted">Light, dark, or follow Windows.</p>
        <div role="radiogroup" aria-label="Theme" className="flex gap-1.5">
          {(['system', 'light', 'dark'] as const).map((t) => (
            <button
              key={t}
              type="button"
              role="radio"
              aria-checked={theme === t}
              onClick={() => setTheme(t)}
              className={`cursor-pointer rounded-full border px-3 py-1 text-xs font-medium capitalize transition-colors ${theme === t ? 'border-accent bg-accent/10 text-accent' : 'border-line text-muted hover:border-accent/60 hover:text-fg'}`}
            >
              {t === 'system' ? 'Follow system' : t}
            </button>
          ))}
        </div>
      </Card>
      <Card>
        <CardTitle>Onboarding</CardTitle>
        <p className="mb-3 text-xs text-muted">
          Connect Google, pick your models, choose autonomy, grant desktop apps and add starter routines - all in one guided pass.
        </p>
        <Link
          to="/welcome"
          className="inline-flex h-9 items-center rounded-lg border border-line bg-panel px-3.5 text-sm font-medium text-fg no-underline hover:border-accent"
        >
          Run onboarding again
        </Link>
      </Card>
      <Card>
        <CardTitle>Desktop app</CardTitle>
        <p className="mb-3 text-xs text-muted">Open Kai automatically when you sign in to Windows, and keep it in the tray.</p>
        <div className="flex flex-wrap items-center gap-6">
          <Switch
            checked={!!auto.data?.enabled}
            disabled={auto.isError || setAuto.isPending}
            onCheckedChange={(v) => setAuto.mutate(v, { onError: err('Could not change autostart') })}
            label="Start with Windows"
          />
          <Switch
            checked={!!mute.data?.muted}
            onCheckedChange={(v) => setMute.mutate(v, { onError: err('Could not change mute') })}
            label="Mute notifications"
          />
        </div>
        {auto.data?.enabled && !auto.data.current && <p className="mt-2 text-xs text-warn">The startup path changed. Toggle off and on to refresh it.</p>}
      </Card>
      <Card>
        <CardTitle>Task output folder</CardTitle>
        <p className="mb-3 text-xs text-muted">New tasks store their files here (chat asks each time; you can pick another folder).</p>
        <div className="flex flex-wrap gap-2">
          <Input aria-label="Output folder" className="max-w-lg" value={shown} onChange={(e) => setPath(e.target.value)} />
          <Button
            onClick={async () => {
              try {
                const d = await post<{ path: string | null }>('/api/fs/pick', { path: shown });
                if (d.path) setPath(d.path);
              } catch (e) {
                err('Folder picker unavailable')(e);
              }
            }}
          >
            Browse…
          </Button>
          <Button
            variant="primary"
            disabled={setRoot.isPending}
            onClick={() =>
              setRoot.mutate(shown, {
                onSuccess: () => {
                  setPath(null);
                  toast({ title: 'Folder saved', kind: 'success' });
                },
                onError: err('Could not save folder'),
              })
            }
          >
            Save
          </Button>
          <Button onClick={() => setRoot.mutate(null, { onSuccess: () => setPath(null), onError: err('Could not reset') })}>Reset to default</Button>
          <span className="self-center text-xs text-muted">{root.data?.custom ? 'custom' : 'default'}</span>
        </div>
      </Card>
    </div>
  );
}
