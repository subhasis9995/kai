import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { type DelegateMode, useDelegateSettings, useSaveDelegateSettings } from '@/api/delegateHooks';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Label, Select, Textarea } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { useUi } from '@/store/ui';

/** Settings > Delegate (X-D5, X-D7, X-D12): allowed folders, default mode, budget caps, concurrency. */
export function DelegateSettings() {
  const q = useDelegateSettings();
  const save = useSaveDelegateSettings();
  const toast = useUi((s) => s.toast);
  const [roots, setRoots] = useState('');
  const [mode, setMode] = useState<DelegateMode>('plan');
  const [budget, setBudget] = useState('1');
  const [hard, setHard] = useState('5');
  const [monthly, setMonthly] = useState('0');
  const [conc, setConc] = useState('2');
  const [router, setRouter] = useState(true);
  const [auto, setAuto] = useState({ code: false, analysis: false, research: false });

  useEffect(() => {
    const s = q.data;
    if (!s) return;
    setRoots(s.roots.join('\n'));
    setMode(s.default_mode);
    setBudget(String(s.budget_usd));
    setHard(String(s.max_budget_usd));
    setMonthly(String(s.monthly_usd));
    setConc(String(s.max_concurrent));
    setRouter(s.router);
    setAuto({ code: s.auto_code, analysis: s.auto_analysis, research: s.auto_research });
  }, [q.data]);

  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.isError || !q.data) return <ErrorState error={q.error} retry={() => void q.refetch()} />;

  const onSave = () =>
    save.mutate(
      {
        roots: roots.split('\n').map((r) => r.trim()).filter(Boolean),
        default_mode: mode,
        budget_usd: Number(budget),
        max_budget_usd: Number(hard),
        monthly_usd: Number(monthly),
        max_concurrent: Number(conc),
        router,
        auto_code: auto.code,
        auto_analysis: auto.analysis,
        auto_research: auto.research,
      },
      {
        onSuccess: () => toast({ title: 'Delegate settings saved', kind: 'success' }),
        onError: (e) => toast({ title: 'Error', body: errorMessage(e), kind: 'error' }),
      },
    );

  return (
    <div className="space-y-3">
      {!q.data.available && (
        <Card className="border-warn/50 p-3 text-sm">
          <b>Claude Code CLI not found.</b> Delegating is unavailable until <code>claude</code> is installed and on PATH. Settings can still be edited.
        </Card>
      )}
      <Card className="space-y-3 p-4">
        <div>
          <CardTitle>Claude Code delegate</CardTitle>
          <p className="mt-1 text-xs text-muted">Lets Kai hand real coding and analysis jobs to the Claude Code CLI in folders you allow. It uses your Claude plan, whichever mode is set under Models. Every job has a spending cap.</p>
        </div>
        <div>
          <Label htmlFor="dl-roots">Allowed folders (one per line; empty denies everything)</Label>
          <Textarea id="dl-roots" rows={4} value={roots} onChange={(e) => setRoots(e.target.value)} />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label htmlFor="dl-mode">Default mode</Label>
            <Select id="dl-mode" value={mode} onChange={(e) => setMode(e.target.value as DelegateMode)}>
              <option value="plan">plan (read-only)</option>
              <option value="research">research (read-only + web)</option>
              <option value="edit">edit</option>
              <option value="shell">shell</option>
            </Select>
          </div>
          <div>
            <Label htmlFor="dl-conc">Max concurrent jobs (applies after restart)</Label>
            <Input id="dl-conc" type="number" min={1} max={6} value={conc} onChange={(e) => setConc(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="dl-budget">Default job budget (USD)</Label>
            <Input id="dl-budget" type="number" min={0} step="0.1" value={budget} onChange={(e) => setBudget(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="dl-hard">Hard cap per job (USD)</Label>
            <Input id="dl-hard" type="number" min={0} step="0.1" value={hard} onChange={(e) => setHard(e.target.value)} />
          </div>
          <div>
            <Label htmlFor="dl-monthly">Monthly cap (USD, 0 = none)</Label>
            <Input id="dl-monthly" type="number" min={0} step="1" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
          </div>
        </div>
        <fieldset className="space-y-1 text-sm">
          <legend className="mb-1 text-xs text-muted">Heavy requests in chat</legend>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={router} onChange={(e) => setRouter(e.target.checked)} /> Suggest Claude Code for heavy requests
          </label>
          {(['code', 'analysis', 'research'] as const).map((c) => (
            <label key={c} className="flex items-center gap-2">
              <input type="checkbox" checked={auto[c]} onChange={(e) => setAuto({ ...auto, [c]: e.target.checked })} /> Auto-start {c} jobs (read-only plan mode, first allowed folder)
            </label>
          ))}
        </fieldset>
        <Button variant="primary" disabled={save.isPending} onClick={onSave}>
          Save
        </Button>
      </Card>
    </div>
  );
}
