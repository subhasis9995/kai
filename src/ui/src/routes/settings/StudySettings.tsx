import { useEffect, useState } from 'react';
import { errorMessage } from '@/api/client';
import { useSaveStudySettings, useStudySettings, useStudyUsage, type StudySettings as Settings } from '@/api/studyHooks';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Input, Label, Select } from '@/components/ui/input';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { Switch } from '@/components/ui/switch';
import { useUi } from '@/store/ui';

type Draft = Pick<Settings, 'enabled' | 'budget_usd' | 'confirm_usd' | 'max_lessons' | 'concurrency' | 'images' | 'default_mode' | 'default_level'>;

export function StudySettings() {
  const q = useStudySettings();
  const save = useSaveStudySettings();
  const usage = useStudyUsage();
  const toast = useUi((s) => s.toast);
  const [d, setD] = useState<Draft | null>(null);
  useEffect(() => {
    if (q.data) setD({ enabled: q.data.enabled, budget_usd: q.data.budget_usd, confirm_usd: q.data.confirm_usd, max_lessons: q.data.max_lessons, concurrency: q.data.concurrency, images: q.data.images, default_mode: q.data.default_mode, default_level: q.data.default_level });
  }, [q.data]);
  if (q.isLoading || !d) return q.isError ? <ErrorState error={q.error} retry={() => void q.refetch()} /> : <Skeleton variant="card" count={2} />;
  const s = q.data!;
  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setD({ ...d, [k]: v });
  const num = (k: 'budget_usd' | 'confirm_usd' | 'max_lessons' | 'concurrency') => (e: React.ChangeEvent<HTMLInputElement>) => set(k, Number(e.target.value) as never);
  const bad = d.budget_usd < 0.1 || d.budget_usd > s.caps.budget_usd || d.max_lessons < 1 || d.max_lessons > s.caps.max_lessons || d.concurrency < 1 || d.concurrency > s.caps.concurrency;
  return (
    <div className="space-y-4">
      <Card className="space-y-3">
        <CardTitle>Study courses</CardTitle>
        <p className="text-xs text-muted">Kai researches a subject and writes a course lesson by lesson. Every course has a spending limit; when it is reached the course stops with the lessons written so far.</p>
        <Switch checked={d.enabled} onCheckedChange={(v) => set('enabled', v)} label="Study courses are on" />
        <div className="grid gap-3 sm:grid-cols-2">
          <div><Label htmlFor="st-budget">Spending limit per course (USD, up to {s.caps.budget_usd})</Label><Input id="st-budget" type="number" min={0.1} max={s.caps.budget_usd} step={0.5} value={d.budget_usd} onChange={num('budget_usd')} /></div>
          <div><Label htmlFor="st-confirm">Ask me first when a course is estimated above (USD)</Label><Input id="st-confirm" type="number" min={0} step={0.5} value={d.confirm_usd} onChange={num('confirm_usd')} /></div>
          <div><Label htmlFor="st-max">Most lessons in a course (up to {s.caps.max_lessons})</Label><Input id="st-max" type="number" min={1} max={s.caps.max_lessons} value={d.max_lessons} onChange={num('max_lessons')} /></div>
          <div><Label htmlFor="st-conc">Lessons written at the same time (up to {s.caps.concurrency})</Label><Input id="st-conc" type="number" min={1} max={s.caps.concurrency} value={d.concurrency} onChange={num('concurrency')} /></div>
          <div><Label htmlFor="st-mode">Default teaching style</Label>
            <Select id="st-mode" value={d.default_mode} onChange={(e) => set('default_mode', e.target.value as Draft['default_mode'])}>
              <option value="">Let Kai decide</option><option value="technical">Technical</option><option value="general">Plain-language</option><option value="exam">Exam or interview</option>
            </Select></div>
          <div><Label htmlFor="st-level">Default level</Label>
            <Select id="st-level" value={d.default_level} onChange={(e) => set('default_level', e.target.value as Draft['default_level'])}>
              <option value="">Ask when unclear</option><option value="beginner">Beginner</option><option value="intermediate">Intermediate</option><option value="advanced">Advanced</option>
            </Select></div>
        </div>
        <div>
          <Switch checked={d.images && s.image_backend} disabled={!s.image_backend} onCheckedChange={(v) => set('images', v)} label="Make illustrations for lessons" />
          {!s.image_backend && <p className="mt-1 text-xs text-muted">No image model is set up on this computer, so lessons use diagrams instead. Set one up under Models to turn this on.</p>}
        </div>
        <div className="flex items-center gap-3">
          <Button variant="primary" disabled={save.isPending || bad} onClick={() => save.mutate(d, { onSuccess: () => toast({ title: 'Study settings saved', kind: 'success' }), onError: (e) => toast({ title: 'Could not save', body: errorMessage(e), kind: 'error' }) })}>Save</Button>
          {bad && <span className="text-xs text-bad">One of the numbers is outside its allowed range.</span>}
        </div>
      </Card>
      <Card>
        <CardTitle>What courses have cost</CardTitle>
        <p className="mb-2 text-xs text-muted">Model use by Kai for study, from the usage ledger. Local models are free.</p>
        {usage.data?.courses.length ? (
          <table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-muted"><th className="py-1">Course</th><th className="text-right">Calls</th><th className="text-right">Tokens</th><th className="text-right">Cost</th></tr></thead>
            <tbody>
              {usage.data.courses.map((c) => (
                <tr key={c.course} className="border-t border-line/60"><td className="py-1">{c.title}</td><td className="text-right tabular-nums">{c.calls}</td><td className="text-right tabular-nums">{c.tokens.toLocaleString()}</td><td className="text-right tabular-nums">${c.cost_usd.toFixed(2)}</td></tr>
              ))}
              <tr className="border-t border-line font-medium"><td className="py-1">Total</td><td /><td /><td className="text-right tabular-nums">${usage.data.total_usd.toFixed(2)}</td></tr>
            </tbody>
          </table>
        ) : <p className="text-sm text-muted">No course has used the model yet.</p>}
      </Card>
    </div>
  );
}
