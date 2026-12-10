import { Link } from '@tanstack/react-router';
import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useApps, useTestApp, type AppInfo } from '@/api/uxHooks';
import { Badge, type Tone } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

const STATUS: Record<AppInfo['status'], { label: string; tone: Tone }> = {
  connected: { label: 'connected', tone: 'ok' },
  ready: { label: 'ready', tone: 'ok' },
  needs_setup: { label: 'needs setup', tone: 'warn' },
  error: { label: 'problem', tone: 'bad' },
  off: { label: 'off', tone: 'neutral' },
};
const riskLabel = (r: string) => r.toLowerCase().replace('_', ' ');

function AppCard({ app }: { app: AppInfo }) {
  const test = useTestApp();
  const toast = useUi((s) => s.toast);
  const [result, setResult] = useState<{ ok: boolean; detail: string; ms: number } | null>(null);
  const s = STATUS[app.status];
  const risks = [...new Set(app.capabilities.map((c) => c.risk))];
  return (
    <Card className="space-y-2" aria-label={app.name}>
      <div className="flex flex-wrap items-center gap-2">
        <b>{app.name}</b>
        <Badge tone={s.tone}>{s.label}</Badge>
        <span className="text-xs text-muted">{app.detail}</span>
      </div>
      <p className="text-sm text-muted">{app.description}</p>
      {risks.length > 0 && (
        <div className="flex flex-wrap items-center gap-1 text-xs">
          <span className="text-muted">Can:</span>
          {app.capabilities.length} action(s)
          {risks.map((r) => <Badge key={r} tone={r === 'READ' ? 'ok' : r === 'WRITE_LOCAL' ? 'neutral' : 'warn'}>{riskLabel(r)}</Badge>)}
        </div>
      )}
      <div className="flex flex-wrap items-center gap-2">
        {app.manage_link && (
          <Link to={app.manage_link} className={buttonClass('outline', 'sm', 'no-underline')}>
            {app.status === 'needs_setup' ? 'Set up' : 'Open'}
          </Link>
        )}
        {app.testable && (
          <Button size="sm" disabled={test.isPending} onClick={() => test.mutate(app.id, { onSuccess: setResult, onError: (e) => toast({ title: 'Test failed', body: errorMessage(e), kind: 'error' }) })}>
            {test.isPending ? 'Testing…' : 'Test'}
          </Button>
        )}
        {result && (
          <span role="status" className={result.ok ? 'text-xs text-ok-fg' : 'text-xs text-bad-fg'}>
            {result.ok ? 'Works' : 'Not working'}: {result.detail} ({result.ms} ms)
          </span>
        )}
      </div>
    </Card>
  );
}

export function AppsPage() {
  const apps = useApps();
  const [q, setQ] = useState('');
  if (apps.isLoading)
    return (
      <Page title="Apps">
        <Skeleton variant="card" count={4} />
      </Page>
    );
  if (apps.error || !apps.data) return <ErrorState error={apps.error} retry={() => void apps.refetch()} />;
  const list = apps.data.apps.filter((a) => (a.name + a.description + a.group).toLowerCase().includes(q.toLowerCase()));
  const groups = [...new Set(list.map((a) => a.group))];
  return (
    <Page
      title="Apps"
      subtitle="Everything the assistant can use, what state it is in, and what it is allowed to do. Anything that sends, posts or deletes always asks you first."
      actions={<Input aria-label="Search apps" placeholder="Search" className="w-56 max-w-full" value={q} onChange={(e) => setQ(e.target.value)} />}
      bodyClassName="space-y-4"
    >
      {groups.map((g) => (
        <section key={g} aria-label={g} className="space-y-2">
          <h2 className="text-sm font-semibold text-muted">{g}</h2>
          {list.filter((a) => a.group === g).map((a) => <AppCard key={a.id} app={a} />)}
        </section>
      ))}
      {!list.length && <Empty title="No apps match." hint="Try a different word." />}
    </Page>
  );
}
