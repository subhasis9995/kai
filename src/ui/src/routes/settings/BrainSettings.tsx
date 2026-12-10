import { useBrainHealth, useDecidePref, usePrefSuggestions, useBrainLessons, useBrainRank, useEntityGraph, useFeedbackStats, useRejectLesson } from '@/api/brainHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { Empty, ErrorState, Skeleton } from '@/components/ui/states';

export function HealthPanel() {
  const q = useBrainHealth();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const h = q.data;
  if (!h) return null;
  const rows: [string, string | number][] = [
    ['Memories', h.memories], ['Pinned', h.pinned], ['Not used in 6 months', h.stale], ['Structured facts', h.cortex_active],
    ['Superseded (history)', h.superseded], ['Approx. tokens', h.token_estimate],
  ];
  return (
    <Card>
      <CardTitle>Health</CardTitle>
      {h.degraded && <Badge tone="bad" className="mb-2">Embedding model offline - recall is keyword-level</Badge>}
      <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-3">
        {rows.map(([k, v]) => (
          <div key={k} className="flex justify-between gap-2"><dt className="text-muted">{k}</dt><dd className="font-medium">{v}</dd></div>
        ))}
      </dl>
    </Card>
  );
}

export function RankPanel() {
  const q = useBrainRank();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const items = q.data?.items ?? [];
  return (
    <Card>
      <CardTitle>What matters most right now</CardTitle>
      {items.length === 0 ? <Empty title="Nothing waiting" /> : (
        <ol className="space-y-2 text-sm">
          {items.map((i, n) => (
            <li key={`${i.kind}:${i.ref}`}>
              <div className="flex items-center gap-2"><span className="text-muted">{n + 1}.</span><span className="font-medium">{i.title}</span><Badge tone="neutral">{i.kind}</Badge></div>
              <div className="pl-5 text-xs text-muted">{i.reason}</div>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

export function LessonsPanel() {
  const q = useBrainLessons();
  const reject = useRejectLesson();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const lessons = q.data?.lessons ?? [];
  return (
    <Card>
      <CardTitle>Lessons from things that went wrong</CardTitle>
      <p className="mb-2 text-xs text-muted">Written overnight from failed or down-voted runs. Reject any you disagree with.</p>
      {lessons.length === 0 ? <Empty title="No lessons to review" /> : (
        <ul className="space-y-2 text-sm">
          {lessons.map((l) => (
            <li key={l.id} className="flex items-start justify-between gap-3">
              <span><b>{l.subject}</b> · {l.predicate}: {l.object} <span className="text-xs text-muted">({Math.round(l.confidence * 100)}% sure)</span></span>
              <Button variant="ghost" size="sm" disabled={reject.isPending} onClick={() => reject.mutate(l.id)}>Reject</Button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function FeedbackPanel() {
  const q = useFeedbackStats();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const s = q.data;
  return (
    <Card>
      <CardTitle>Your feedback</CardTitle>
      {!s || s.total === 0 ? <Empty title="No feedback yet" /> : (
        <div className="flex flex-wrap gap-3 text-sm">
          <span>👍 {s.up}</span><span>👎 {s.down}</span><span>Wrong {s.wrong}</span><span>Edited {s.edit}</span>
          <span className="text-muted">{Math.round((s.up / s.total) * 100)}% positive of {s.total}</span>
        </div>
      )}
    </Card>
  );
}

export function EntitiesPanel() {
  const q = useEntityGraph();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const g = q.data;
  return (
    <Card>
      <CardTitle>People, places and things</CardTitle>
      {!g || (g.entities.length === 0 && g.edges.length === 0) ? <Empty title="Nothing learned yet" /> : (
        <div className="space-y-3 text-sm">
          <div className="flex flex-wrap gap-1.5">
            {g.entities.map((e) => (
              <Badge key={e.id} tone="neutral" title={`${e.aliases} name(s), ${e.episodes} event(s)`}>{e.name} · {e.type}</Badge>
            ))}
          </div>
          <ul className="space-y-0.5 text-xs text-muted">
            {g.edges.map((e, i) => (
              <li key={i}>{e.subject} → {e.predicate.replace(/_/g, ' ')} → {e.object}</li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  );
}

const describe = (s: { field: string; change: Record<string, string> }) =>
  s.field === 'topics' ? (s.change['add'] ? `Add "${s.change['add']}" to your news topics` : `Stop "${s.change['remove']}" news`) : `Make answers ${s.change['set']}`;

export function PreferencesPanel() {
  const q = usePrefSuggestions();
  const decide = useDecidePref();
  if (q.isLoading) return <Skeleton variant="card" count={2} />;
  if (q.error) return <ErrorState error={q.error} retry={() => void q.refetch()} />;
  const list = q.data?.suggestions ?? [];
  return (
    <Card>
      <CardTitle>Suggestions from your feedback</CardTitle>
      <p className="mb-2 text-xs text-muted">Nothing changes unless you accept.</p>
      {list.length === 0 ? <Empty title="No suggestions" /> : (
        <ul className="space-y-2 text-sm">
          {list.map((s) => (
            <li key={s.id} className="flex items-start justify-between gap-3">
              <span>{describe(s)}<span className="block text-xs text-muted">{s.reason}</span></span>
              <span className="flex gap-1.5">
                <Button variant="primary" size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: s.id, verb: 'accept' })}>Accept</Button>
                <Button variant="ghost" size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: s.id, verb: 'decline' })}>Decline</Button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function BrainSettings() {
  return (
    <div className="space-y-4">
      <HealthPanel />
      <RankPanel />
      <LessonsPanel />
      <FeedbackPanel />
      <PreferencesPanel />
      <EntitiesPanel />
    </div>
  );
}
