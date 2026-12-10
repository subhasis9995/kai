import { Page } from '@/components/ui/page';
import { useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useCreateRoutineFromSpec, useRoutineAction } from '@/api/autoHooks';
import { errorMessage } from '@/api/client';
import { useCompleteOnboarding } from '@/api/onboardingHooks';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardTitle } from '@/components/ui/card';
import { GoogleCard } from '@/routes/settings/ConnectorsSettings';
import { RolesCard } from '@/routes/settings/ModelsSettings';
import { AutonomyCard, DesktopAppsCard } from '@/routes/settings/PermissionsSettings';
import { useUi } from '@/store/ui';

/** The exact 3 one-click starter routines (C-U3): specs are validated against a real `ToolRegistry`
 * in `tests/test_onboarding_api.py` (thread_list/get_motivation/get_joke/screen_card/mail_search are all
 * tools registered unconditionally in the real app - see `automation/service.py` and
 * `google/tools.py`). Kept in sync with that test by hand; if a tool is ever renamed both must change. */
const STARTER_ROUTINES = [
  {
    key: 'morning-brief',
    label: 'Morning brief',
    hint: 'A daily card with your active goals and a motivational note, at 7:30am.',
    spec: {
      name: 'Morning brief',
      trigger: { type: 'daily', at: '07:30' },
      steps: [
        { tool: 'thread_list', args: {}, save_as: 'goals' },
        { tool: 'get_motivation', args: { category: 'daily' }, save_as: 'quote' },
        { tool: 'screen_card', args: { title: 'Morning brief', body: '{{goals}}\n\n{{quote}}' } },
      ],
      summary: 'A short daily card with your active goals and a motivational note.',
    },
  },
  {
    key: 'joke-0800',
    label: 'Joke at 08:00',
    hint: 'A programming joke on the Today screen every morning at 8am.',
    spec: {
      name: 'Joke at 08:00',
      trigger: { type: 'daily', at: '08:00' },
      steps: [
        { tool: 'get_joke', args: { category: 'programming' }, save_as: 'joke' },
        { tool: 'screen_card', args: { title: 'Morning joke', body: '{{joke}}' } },
      ],
      summary: 'A programming joke on the Today screen every morning at 8am.',
    },
  },
];

function StarterRoutinesStep() {
  const create = useCreateRoutineFromSpec();
  const setStatus = useRoutineAction();
  const toast = useUi((s) => s.toast);
  const [added, setAdded] = useState<string[]>([]);
  const add = (r: (typeof STARTER_ROUTINES)[number]) => {
    create.mutate(r.spec, {
      onSuccess: (created) => {
        setAdded((cur) => [...cur, r.key]);
        setStatus.mutate({ id: created.id, action: 'active' });
        toast({ title: `${r.label} added`, body: 'It is on in Routines - you can pause or edit it any time.', kind: 'success' });
      },
      onError: (e) => toast({ title: `Could not add ${r.label}`, body: errorMessage(e), kind: 'error' }),
    });
  };
  return (
    <Card className="space-y-3">
      <p className="text-xs text-muted">One-click routines to get going. You can turn any of these off, or edit them, later in Routines.</p>
      <ul className="space-y-2">
        {STARTER_ROUTINES.map((r) => (
          <li key={r.key} className="flex items-center gap-2 rounded-lg border border-line p-2">
            <div className="min-w-0 flex-1">
              <b className="text-sm">{r.label}</b>
              <div className="text-xs text-muted">{r.hint}</div>
            </div>
            {added.includes(r.key) ? (
              <Badge tone="ok">added</Badge>
            ) : (
              <Button size="sm" variant="primary" disabled={create.isPending} onClick={() => add(r)}>
                Add
              </Button>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

interface Step {
  key: string;
  title: string;
  render: () => ReactNode;
}

const STEPS: Step[] = [
  { key: 'google', title: 'Connect Google', render: () => <GoogleCard /> },
  {
    key: 'models',
    title: 'Pick your models',
    render: () => (
      <div className="space-y-2">
        <p className="text-xs text-muted">Each job can use a different model - the badge on each option shows whether it fits your GPU right now.</p>
        <RolesCard />
      </div>
    ),
  },
  { key: 'autonomy', title: 'Choose autonomy', render: () => <AutonomyCard /> },
  { key: 'desktop', title: 'Grant desktop apps', render: () => <DesktopAppsCard /> },
  { key: 'routines', title: 'Starter routines', render: () => <StarterRoutinesStep /> },
];

/** First-run onboarding wizard (PC-38/C-U3), shown while `st.get_setting('onboarded') != '1'`
 * (see `Shell.tsx`'s redirect) and re-entrant from Settings > General at any time. Every step is a
 * guided pointer at an EXISTING settings surface (Google connect, model roles, autonomy, desktop
 * grants) rather than a re-implementation of it - only the "starter routines" step and the stepper
 * chrome itself are new. */
export function Welcome() {
  const [i, setI] = useState(0);
  const complete = useCompleteOnboarding();
  const nav = useNavigate();
  const done = i >= STEPS.length;
  const step = STEPS[i];
  const next = () => setI((v) => v + 1);
  const finish = () => complete.mutate(undefined, { onSuccess: () => void nav({ to: '/today' }) });
  return (
    <Page title="Welcome to Kai" width="read" bodyClassName="space-y-4" subtitle="A few quick steps to get set up. Skip anything - you can always change it later in Settings.">
      <ol aria-label="Onboarding steps" className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted">
        {STEPS.map((s, idx) => (
          <li key={s.key} className={idx === i ? 'font-semibold text-fg' : idx < i ? 'text-accent' : ''}>
            {idx + 1}. {s.title}
          </li>
        ))}
        <li className={done ? 'font-semibold text-fg' : ''}>{STEPS.length + 1}. Done</li>
      </ol>
      {!done && step ? (
        <>
          <h2 className="text-lg font-medium">{step.title}</h2>
          {step.render()}
          <div className="flex gap-2 pt-2">
            <Button variant="primary" onClick={next}>
              Continue
            </Button>
            <Button onClick={next}>Skip</Button>
          </div>
        </>
      ) : (
        <Card className="space-y-3">
          <CardTitle>All set</CardTitle>
          <p className="text-sm text-muted">You can revisit any of this later in Settings, or run this wizard again from Settings &gt; General.</p>
          <Button variant="primary" disabled={complete.isPending} onClick={finish}>
            Finish
          </Button>
        </Card>
      )}
    </Page>
  );
}
