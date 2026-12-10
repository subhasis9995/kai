import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useCapabilities } from '@/api/healthHooks';
import { useAudit, useHealth, useSetBudget, useUsage } from '@/api/hooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Label, Select } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { num } from '@/lib/format';
import { useUi } from '@/store/ui';

function Meter({ title, used, cap, pct, sub }: { title: string; used: number; cap: number; pct: number; sub: string }) {
  const tone = pct >= 100 ? 'bg-bad' : pct >= 80 ? 'bg-warn' : 'bg-ok';
  return (
    <Card>
      <div className="text-xs text-muted">{title}</div>
      <div className="text-2xl font-semibold">{num(used)}</div>
      <div className="text-xs text-muted">{cap ? `of ${num(cap)} (${pct}%)` : 'no cap'}</div>
      {cap > 0 && (
        <div className="mt-2 h-2 overflow-hidden rounded bg-fg/10" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={title}>
          <div className={cn('h-full', tone)} style={{ width: `${Math.min(pct, 100)}%` }} />
        </div>
      )}
      {sub && <div className="mt-1 text-xs text-muted">{sub}</div>}
    </Card>
  );
}

export function CapabilitiesCard() {
  const capabilities = useCapabilities();
  const degraded = Object.entries(capabilities.data?.degraded ?? {});
  return (
    <Card>
      <CardTitle>Capabilities</CardTitle>
      <p className="mb-3 text-xs text-muted">What Kai can&apos;t really do right now, and why - so it tells you honestly instead of silently faking success.</p>
      {degraded.length ? (
        <ul className="space-y-2">
          {degraded.map(([tool, reason]) => (
            <li key={tool} className="rounded-lg border border-warn/40 p-2.5 text-xs">
              <div className="font-mono font-semibold">{tool}</div>
              <div className="mt-0.5 text-muted">{reason}</div>
            </li>
          ))}
        </ul>
      ) : (
        <div className="text-xs text-muted">Everything is fully configured - no degraded capabilities.</div>
      )}
    </Card>
  );
}

export function UsagePage() {
  const usage = useUsage();
  const health = useHealth();
  const [outcome, setOutcome] = useState('');
  const audit = useAudit(outcome || undefined);
  const setBudget = useSetBudget();
  const toast = useUi((s) => s.toast);
  const [daily, setDaily] = useState('0');
  const [monthly, setMonthly] = useState('0');
  const b = usage.data?.budget;
  useEffect(() => {
    if (b) {
      setDaily(String(b.daily_cap));
      setMonthly(String(b.monthly_cap));
    }
  }, [b?.daily_cap, b?.monthly_cap]); // eslint-disable-line react-hooks/exhaustive-deps

  if (usage.isLoading) return <Skeleton variant="tile" count={4} />;
  if (usage.error || !usage.data || !b) return <ErrorState error={usage.error} retry={() => void usage.refetch()} />;
  const h = health.data;
  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Meter title="Claude/external today" used={b.daily_used} cap={b.daily_cap} pct={b.daily_pct} sub="" />
        <Meter title="External this month" used={b.monthly_used} cap={b.monthly_cap} pct={b.monthly_pct} sub="" />
        <Card>
          <div className="text-xs text-muted">Local tokens today</div>
          <div className="text-2xl font-semibold">{num(b.local_today)}</div>
          <div className="text-xs text-muted">free, on your GPU</div>
        </Card>
        <Card>
          <div className="text-xs text-muted">Cost (Claude reported)</div>
          <div className="text-2xl font-semibold">${usage.data.summary.month.cost_usd.toFixed(2)}</div>
          <div className="text-xs text-muted">this month</div>
        </Card>
      </div>

      <Card>
        <CardTitle>External token caps</CardTitle>
        <p className="mb-3 text-xs text-muted">0 = unlimited. Local models are never capped. Warns at 80%, stops Claude at 100%.</p>
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            setBudget.mutate({ daily: Math.max(0, Number(daily) || 0), monthly: Math.max(0, Number(monthly) || 0) }, { onSuccess: () => toast({ title: 'Caps saved', kind: 'success' }), onError: (er) => toast({ title: 'Could not save', body: errorMessage(er), kind: 'error' }) });
          }}
        >
          <div>
            <Label htmlFor="cap-d">Daily</Label>
            <Input id="cap-d" type="number" min={0} className="w-36" value={daily} onChange={(e) => setDaily(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="cap-m">Monthly</Label>
            <Input id="cap-m" type="number" min={0} className="w-40" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
          </div>
          <Button type="submit" variant="primary" disabled={setBudget.isPending}>
            Save
          </Button>
        </form>
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardTitle>Last 14 days</CardTitle>
          <table className="mt-2 w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1">Day</th>
                <th>External</th>
                <th>Local</th>
                <th>Calls</th>
              </tr>
            </thead>
            <tbody>
              {usage.data.by_day.map((d) => (
                <tr key={d.day} className="border-t border-line">
                  <td className="py-1">{d.day}</td>
                  <td>{num(d.external_tokens)}</td>
                  <td>{num(d.local_tokens)}</td>
                  <td>{d.calls}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
        <Card>
          <CardTitle>By feature</CardTitle>
          <table className="mt-2 w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1">Feature</th>
                <th>Provider</th>
                <th>Tokens</th>
                <th>Calls</th>
              </tr>
            </thead>
            <tbody>
              {usage.data.by_feature.map((f, i) => (
                <tr key={i} className="border-t border-line">
                  <td className="py-1">{f.feature || '-'}</td>
                  <td>
                    {f.provider} {f.external && <Badge tone="accent">external</Badge>}
                  </td>
                  <td>{num(f.tokens)}</td>
                  <td>{f.calls}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </div>

      <Card>
        <CardTitle>Health</CardTitle>
        {h && (
          <div className="mt-1 space-y-1 text-sm">
            <div>
              Status: <Badge tone={h.status === 'ok' ? 'ok' : 'warn'}>{h.status}</Badge> · budget {h.budget}
            </div>
            <div className="text-muted">Breakers: {Object.entries(h.breakers).map(([k, v]) => `${k}=${v.state}`).join(', ')}</div>
            {h.resources && (
              <div className="text-muted">
                Memory {h.resources.rss_mb ?? '?'} MB · {h.resources.thread_count} threads · models loaded: {(h.resources.models['resident'] as string[] | undefined)?.join(', ') || 'none'}
              </div>
            )}
            <div className="text-muted">Recent errors: {h.recent_errors.length ? h.recent_errors.map((e) => `${String(e['action'])} ${String(e['code'])} [${String(e['cid'])}]`).join('; ') : 'none'}</div>
          </div>
        )}
      </Card>

      <CapabilitiesCard />

      <Card>
        <div className="flex items-center gap-3">
          <CardTitle>Audit</CardTitle>
          <Select aria-label="Filter audit" className="w-36" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
            <option value="">all</option>
            <option value="fail">fail</option>
            <option value="denied">denied</option>
          </Select>
        </div>
        <div className="mt-2 overflow-auto">
          <table className="w-full text-left text-sm">
            <thead className="text-xs text-muted">
              <tr>
                <th className="py-1">Time</th>
                <th>Actor</th>
                <th>Action</th>
                <th>Target</th>
                <th>Outcome</th>
                <th>ms</th>
              </tr>
            </thead>
            <tbody>
              {audit.data?.events.map((e) => (
                <tr key={e.id} className="border-t border-line">
                  <td className="whitespace-nowrap py-1">{e.ts.slice(5, 19).replace('T', ' ')}</td>
                  <td>{e.actor}</td>
                  <td>{e.action}</td>
                  <td>{e.target}</td>
                  <td className={e.outcome === 'ok' ? '' : 'text-bad'}>
                    {e.outcome}
                    {e.error_code ? ` ${e.error_code}` : ''}
                  </td>
                  <td>{e.latency_ms ?? ''}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </div>
  );
}
