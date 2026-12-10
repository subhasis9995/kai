import { Moon, Bell, ShieldAlert, Eye, Target, Zap, Server, Clock } from 'lucide-react';
import { errorMessage } from '@/api/client';
import { useInboxPrefs, useSetInboxPrefs } from '@/api/autoHooks';
import { Badge } from '@/components/ui/badge';
import { Card, CardTitle } from '@/components/ui/card';
import { Collapsible } from '@/components/ui/collapsible';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import { ErrorState, Skeleton } from '@/components/ui/states';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

const CATEGORY_META: Record<string, { label: string; desc: string; icon: typeof Bell; tone: 'warn' | 'accent' | 'ok' | 'neutral' }> = {
  needs_you: {
    label: 'Approvals & Hand-offs',
    desc: 'Critical human-in-the-loop actions, tool execution permissions, and agent hand-offs.',
    icon: ShieldAlert,
    tone: 'warn',
  },
  routine: {
    label: 'Routines & Automations',
    desc: 'Status alerts, scheduled task completions, and workflow notifications.',
    icon: Zap,
    tone: 'accent',
  },
  watch: {
    label: 'Page & Price Watches',
    desc: 'Price drops, webpage content changes, and monitored URL trigger events.',
    icon: Eye,
    tone: 'ok',
  },
  goal: {
    label: 'Goals & Milestones',
    desc: 'Stalled goal nudges, milestone completions, and progress reminders.',
    icon: Target,
    tone: 'accent',
  },
  system: {
    label: 'System & Security',
    desc: 'Connector status updates, token telemetry warnings, and background job health.',
    icon: Server,
    tone: 'neutral',
  },
};

export function NotificationsSettings() {
  const prefs = useInboxPrefs();
  const set = useSetInboxPrefs();
  const toast = useUi((s) => s.toast);

  if (prefs.isLoading) return <Skeleton variant="card" count={2} />;
  if (prefs.error || !prefs.data) return <ErrorState error={prefs.error} retry={() => void prefs.refetch()} />;

  const p = prefs.data;
  const fail = (e: unknown) => toast({ title: 'Could not save notification preferences', body: errorMessage(e), kind: 'error' });

  // Filter out legacy "mail" category from notification settings since Mail has its own dedicated center
  const activeCategories = Object.entries(p.categories).filter(([k]) => k !== 'mail' && k !== 'calendar');

  return (
    <div className="space-y-6">
      {/* Quiet Hours Card */}
      <Card className="space-y-4">
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-accent/10 text-accent">
              <Moon size={18} />
            </div>
            <div>
              <CardTitle>Quiet Hours & Do Not Disturb</CardTitle>
              <p className="text-xs text-muted">Silence non-urgent alerts during rest or focus periods.</p>
            </div>
          </div>
          <Switch
            label="Quiet hours"
            checked={p.quiet_enabled}
            onCheckedChange={(v) =>
              set.mutate(
                { quiet_enabled: v },
                {
                  onSuccess: () => toast({ title: v ? 'Quiet Hours Enabled' : 'Quiet Hours Disabled', kind: 'info' }),
                  onError: fail,
                },
              )
            }
          />
        </div>

        <div className={cn('grid gap-4 rounded-xl border border-line bg-panel p-4 transition-opacity sm:grid-cols-2', !p.quiet_enabled && 'opacity-60 pointer-events-none')}>
          <div className="space-y-1.5">
            <label className="flex items-center gap-1.5 text-xs font-medium text-fg">
              <Clock size={13} className="text-muted" />
              Starts At
            </label>
            <Input
              type="time"
              aria-label="Quiet hours start"
              className="w-full bg-fg/5"
              value={p.quiet_start}
              onChange={(e) => e.target.value && set.mutate({ quiet_start: e.target.value }, { onError: fail })}
            />
          </div>
          <div className="space-y-1.5">
            <label className="flex items-center gap-1.5 text-xs font-medium text-fg">
              <Clock size={13} className="text-muted" />
              Ends At
            </label>
            <Input
              type="time"
              aria-label="Quiet hours end"
              className="w-full bg-fg/5"
              value={p.quiet_end}
              onChange={(e) => e.target.value && set.mutate({ quiet_end: e.target.value }, { onError: fail })}
            />
          </div>
        </div>

        <div className="rounded-lg bg-accent/5 px-3 py-2 text-xs text-muted flex items-center gap-2">
          <ShieldAlert size={14} className="text-accent shrink-0" />
          <span>
            <strong className="text-fg font-medium">Always delivered:</strong> Actions requiring your approval or urgent hand-offs are never silenced by quiet hours.
          </span>
        </div>
      </Card>

      {/* Simple: three switches that apply to every kind of alert */}
      <Card className="space-y-3">
        <div>
          <CardTitle>How should alerts reach you?</CardTitle>
          <p className="text-xs text-muted">One choice for every kind of alert. Fine-tune by type below if you want.</p>
        </div>
        {(['badge', 'toast', 'digest'] as const).map((ch) => {
          const label = ch === 'badge' ? 'Show a badge' : ch === 'toast' ? 'Show a pop-up' : 'Include in the daily digest';
          const all = activeCategories.length > 0 && activeCategories.every(([, c]) => !!c[ch]);
          return (
            <Switch
              key={ch}
              label={label}
              checked={all}
              onCheckedChange={(v) =>
                set.mutate({ categories: Object.fromEntries(activeCategories.map(([k]) => [k, { [ch]: v }])) }, { onError: fail })
              }
            />
          );
        })}
      </Card>

      {/* Category Delivery Channels */}
      <Collapsible title="Customise by type" subtitle="Badge, pop-up and digest for each kind of alert" variant="card">
      <div className="space-y-4">
        <div>
          <CardTitle>Alert Channels by Category</CardTitle>
          <p className="text-xs text-muted">Choose where each type of event alerts you.</p>
        </div>

        <div className="space-y-3">
          {activeCategories.map(([catKey, catPrefs]) => {
            const meta = CATEGORY_META[catKey] ?? {
              label: p.labels[catKey] ?? catKey,
              desc: 'System event notifications',
              icon: Bell,
              tone: 'neutral' as const,
            };
            const Icon = meta.icon;

            return (
              <div
                key={catKey}
                className="flex flex-col gap-3 rounded-xl border border-line bg-panel p-3.5 transition-colors hover:border-fg/15 sm:flex-row sm:items-center sm:justify-between"
              >
                <div className="flex items-start gap-3 min-w-0">
                  <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-fg/5 text-fg">
                    <Icon size={16} />
                  </div>
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-fg">{meta.label}</span>
                      <Badge tone={meta.tone}>{catKey.replace('_', ' ')}</Badge>
                    </div>
                    <p className="text-xs text-muted line-clamp-1">{meta.desc}</p>
                  </div>
                </div>

                <div className="flex items-center gap-6 self-end sm:self-auto pt-2 sm:pt-0 border-t sm:border-t-0 border-line">
                  {/* Badge */}
                  <label className="flex items-center gap-2 text-xs text-fg cursor-pointer select-none">
                    <input
                      type="checkbox"
                      aria-label={`${meta.label}: badge`}
                      checked={!!catPrefs.badge}
                      className="rounded border-line text-accent focus:ring-accent"
                      onChange={(e) =>
                        set.mutate(
                          { categories: { [catKey]: { badge: e.target.checked } } },
                          { onError: fail },
                        )
                      }
                    />
                    <span>Badge</span>
                  </label>

                  {/* Toast Pop-up */}
                  <label className="flex items-center gap-2 text-xs text-fg cursor-pointer select-none">
                    <input
                      type="checkbox"
                      aria-label={`${meta.label}: pop-up`}
                      checked={!!catPrefs.toast}
                      className="rounded border-line text-accent focus:ring-accent"
                      onChange={(e) =>
                        set.mutate(
                          { categories: { [catKey]: { toast: e.target.checked } } },
                          { onError: fail },
                        )
                      }
                    />
                    <span>Pop-up</span>
                  </label>

                  {/* Daily Digest */}
                  <label className="flex items-center gap-2 text-xs text-fg cursor-pointer select-none">
                    <input
                      type="checkbox"
                      aria-label={`${meta.label}: digest`}
                      checked={!!catPrefs.digest}
                      className="rounded border-line text-accent focus:ring-accent"
                      onChange={(e) =>
                        set.mutate(
                          { categories: { [catKey]: { digest: e.target.checked } } },
                          { onError: fail },
                        )
                      }
                    />
                    <span>Daily digest</span>
                  </label>
                </div>
              </div>
            );
          })}
        </div>
      </div>
      </Collapsible>
    </div>
  );
}