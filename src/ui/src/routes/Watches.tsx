import { useState } from 'react';
import { errorMessage } from '@/api/client';
import { useCreateWatch, useWatchAction, useWatches, WATCH_KINDS, type Watch } from '@/api/autoHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Label, Select } from '@/components/ui/input';
import { Page } from '@/components/ui/page';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : 'never');

function WatchRow({ w }: { w: Watch }) {
  const act = useWatchAction();
  const toast = useUi((s) => s.toast);
  const run = (action: 'check' | 'pause' | 'resume' | 'delete') => act.mutate({ id: w.id, action }, { onError: (e) => toast({ title: `Could not ${action}`, body: errorMessage(e), kind: 'error' }) });
  return (
    <Card className="space-y-1.5" aria-label={`Watch ${w.name}`}>
      <div className="flex flex-wrap items-center gap-2">
        <b className="text-sm">{w.name}</b>
        <Badge tone={w.status === 'active' ? 'ok' : 'warn'}>{w.status}</Badge>
        {w.alerts > 0 && <Badge tone="accent">{w.alerts} alert{w.alerts > 1 ? 's' : ''}</Badge>}
        {w.fail_count > 0 && <Badge tone="bad">{w.fail_count} failed check{w.fail_count > 1 ? 's' : ''}</Badge>}
      </div>
      <div className="text-xs text-muted">
        every {w.interval_min} min · last {when(w.last_check)} · value {w.last_value || '–'}
      </div>
      {w.status === 'paused' && w.paused_reason && <div role="status" className="text-xs text-warn">{w.paused_reason}</div>}
      <div className="flex gap-1.5">
        <Button size="sm" disabled={act.isPending} onClick={() => run('check')}>
          Check now
        </Button>
        {w.status === 'active' ? (
          <Button size="sm" onClick={() => run('pause')}>
            Pause
          </Button>
        ) : (
          <Button size="sm" onClick={() => run('resume')}>
            Resume
          </Button>
        )}
        <Button size="sm" variant="danger" onClick={() => run('delete')}>
          Delete
        </Button>
      </div>
    </Card>
  );
}

export function WatchesPage() {
  const list = useWatches();
  const create = useCreateWatch();
  const toast = useUi((s) => s.toast);
  const [kind, setKind] = useState('price_below');
  const [f, setF] = useState<Record<string, string>>({ currency: 'USD' });
  const [interval, setInterval] = useState('60');
  if (list.isLoading)
    return (
      <Page title="Watches">
        <Skeleton variant="card" count={3} />
      </Page>
    );
  if (list.error || !list.data) return <ErrorState error={list.error} retry={() => void list.refetch()} />;
  const needs = WATCH_KINDS[kind]!.needs;
  const set = (k: string, v: string) => setF((c) => ({ ...c, [k]: v }));
  return (
    <Page title="Watches" bodyClassName="space-y-4">
      <Card>
        <CardTitle>New watch</CardTitle>
        <form
          className="mt-2 grid gap-2 sm:grid-cols-2"
          onSubmit={(e) => {
            e.preventDefault();
            const params: Record<string, unknown> = {};
            for (const k of needs) if (f[k]) params[k] = k === 'threshold' || k === 'percent' ? Number(f[k]) : f[k];
            create.mutate({ kind, params, interval_min: Number(interval) || 60 }, { onSuccess: () => setF({ currency: 'USD' }), onError: (er) => toast({ title: 'Could not create the watch', body: errorMessage(er), kind: 'error' }) });
          }}
        >
          <div className="sm:col-span-2">
            <Label htmlFor="wkind">What to watch for</Label>
            <Select id="wkind" value={kind} onChange={(e) => setKind(e.target.value)}>
              {Object.entries(WATCH_KINDS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
            </Select>
          </div>
          {needs.includes('url') && (
            <div className="sm:col-span-2">
              <Label htmlFor="wurl">Page address</Label>
              <Input id="wurl" placeholder="https://shop.example/widget" value={f['url'] ?? ''} onChange={(e) => set('url', e.target.value)} />
            </div>
          )}
          {needs.includes('text') && (
            <div>
              <Label htmlFor="wtext">Text</Label>
              <Input id="wtext" placeholder="In stock" value={f['text'] ?? ''} onChange={(e) => set('text', e.target.value)} />
            </div>
          )}
          {needs.includes('query') && (
            <div>
              <Label htmlFor="wquery">Mail search</Label>
              <Input id="wquery" placeholder="from:boss@company.com" value={f['query'] ?? ''} onChange={(e) => set('query', e.target.value)} />
            </div>
          )}
          {needs.includes('threshold') && (
            <div>
              <Label htmlFor="wthr">Price limit</Label>
              <Input id="wthr" inputMode="decimal" value={f['threshold'] ?? ''} onChange={(e) => set('threshold', e.target.value)} />
            </div>
          )}
          {needs.includes('percent') && (
            <div>
              <Label htmlFor="wpct">Drop by (%)</Label>
              <Input id="wpct" inputMode="decimal" value={f['percent'] ?? ''} onChange={(e) => set('percent', e.target.value)} />
            </div>
          )}
          {needs.includes('currency') && (
            <div>
              <Label htmlFor="wcur">Currency</Label>
              <Select id="wcur" value={f['currency'] ?? 'USD'} onChange={(e) => set('currency', e.target.value)}>
                {['USD', 'INR', 'EUR', 'GBP'].map((c) => <option key={c}>{c}</option>)}
              </Select>
            </div>
          )}
          {needs.includes('near') && (
            <div>
              <Label htmlFor="wnear">Product name on the page (optional)</Label>
              <Input id="wnear" value={f['near'] ?? ''} onChange={(e) => set('near', e.target.value)} />
            </div>
          )}
          <div>
            <Label htmlFor="wint">Check every (minutes, min 15)</Label>
            <Input id="wint" inputMode="numeric" value={interval} onChange={(e) => setInterval(e.target.value)} />
          </div>
          <div className="sm:col-span-2">
            <Button type="submit" variant="primary" disabled={create.isPending}>
              Start watching
            </Button>
          </div>
        </form>
      </Card>
      {list.data.watches.length ? list.data.watches.map((w) => <WatchRow key={w.id} w={w} />) : <Empty title="Nothing is being watched" hint="Watch a price, a page or your mail. You get an alert only when something actually changes." />}
    </Page>
  );
}
