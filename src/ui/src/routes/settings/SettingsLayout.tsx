import { Link, Outlet, useRouterState } from '@tanstack/react-router';
import { ChevronLeft, ChevronRight, Search } from 'lucide-react';
import { useState } from 'react';
import { Page } from '@/components/ui/page';
import { cn } from '@/lib/cn';

type Item = { to: string; label: string; keywords: string; desc: string };
type Group = { name: string; items: Item[] };

/** Settings grouped by who it is about (analysis 1.3 "Settings"): you, Kai itself, what it connects to, the system. */
export const GROUPS: Group[] = [
  {
    name: 'Settings',
    items: [
      {
        to: '/settings/you',
        label: 'You',
        keywords: 'profile name city language time zone briefing tone interests assistant avatar theme dark light startup autostart output folder notifications alerts quiet hours onboarding',
        desc: 'About you, your assistant, how the app looks and starts, and how alerts reach you.',
      },
      {
        to: '/settings/models',
        label: 'AI models',
        keywords: 'ollama claude gemini local cloud token api mode model install download',
        desc: 'Where the AI runs: this PC, Claude, or both. Add Gemini if you want it.',
      },
      {
        to: '/settings/voice',
        label: 'Voice',
        keywords: 'speech microphone read aloud tts voice female male bengali whisper speech to text',
        desc: 'The voice Kai speaks with and the microphone model.',
      },
      {
        to: '/settings/brain',
        label: 'Brain & memory',
        keywords: 'brain memory facts preferences style forget lessons skills ranking feedback entities health',
        desc: 'What Kai remembers and has learned, and its skills.',
      },
      {
        to: '/settings/connections',
        label: 'Connections',
        keywords: 'google gmail mail imap mailbox calendar accounts oauth mcp tools servers connectors',
        desc: 'Google, mailboxes and external tool servers.',
      },
      { to: '/settings/permissions', label: 'Permissions', keywords: 'approval risk allow policy sites desktop apps autonomy', desc: 'What needs your approval.' },
    ],
  },
  {
    name: 'More',
    items: [
      { to: '/settings/study', label: 'Study', keywords: 'courses lessons quiz spending', desc: 'Defaults and spending limits for study courses.' },
      { to: '/settings/delegate', label: 'Claude Code', keywords: 'delegate cli folders budget coding', desc: 'Hand coding work to Claude Code.' },
      { to: '/settings/backups', label: 'Backups', keywords: 'restore export snapshot', desc: "Back up and restore Kai's data." },
    ],
  },
];

const ALL = GROUPS.flatMap((g) => g.items);

function matches(it: Item, q: string): boolean {
  if (!q) return true;
  const hay = `${it.label} ${it.keywords}`.toLowerCase();
  return q
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((w) => hay.includes(w));
}

function Rail({ path, q, setQ, onPick }: { path: string; q: string; setQ: (v: string) => void; onPick: () => void }) {
  const groups = GROUPS.map((g) => ({ ...g, items: g.items.filter((it) => matches(it, q)) })).filter((g) => g.items.length);
  return (
    <nav aria-label="Settings sections" className="space-y-4">
      <label className="relative block">
        <span className="sr-only">Filter settings</span>
        <Search size={14} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
        <input
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Find a setting"
          className="w-full rounded-lg border border-line bg-panel py-1.5 pl-8 pr-2.5 text-sm text-fg placeholder:text-muted focus-visible:border-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/30"
        />
      </label>
      {groups.map((g) => (
        <div key={g.name}>
          <div className="mb-1 px-2.5 text-xs font-medium text-muted">{g.name}</div>
          <ul className="space-y-0.5">
            {g.items.map((it) => {
              const active = path === it.to;
              return (
                <li key={it.to}>
                  <Link
                    to={it.to}
                    onClick={onPick}
                    aria-current={active ? 'page' : undefined}
                    className={cn(
                      'flex min-h-9 items-center justify-between rounded-lg border-l-2 px-2.5 py-1.5 text-sm no-underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent',
                      active ? 'border-accent bg-accent/10 font-medium text-fg' : 'border-transparent text-fg hover:bg-fg/[0.05]',
                    )}
                  >
                    {it.label}
                    <ChevronRight size={14} className="text-muted md:hidden" />
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {!groups.length && <p className="px-2.5 text-sm text-muted">No setting matches “{q}”.</p>}
    </nav>
  );
}

/** Settings: a grouped left rail with a filter box; on phone a list that opens one section at a time. */
export function SettingsLayout() {
  const path = useRouterState({ select: (s) => s.location.pathname });
  const [q, setQ] = useState('');
  // Phone only: start on the list; picking a section shows it, "All settings" goes back.
  const [phoneList, setPhoneList] = useState(true);
  const current = ALL.find((it) => path === it.to || path.startsWith(`${it.to}/`));
  return (
    <Page title="Settings">
      <div className="grid gap-6 md:grid-cols-[13rem_minmax(0,1fr)]">
        <aside className={cn('md:sticky md:top-4 md:self-start', !phoneList && 'max-md:hidden')}>
          <Rail path={path} q={q} setQ={setQ} onPick={() => setPhoneList(false)} />
        </aside>
        <section aria-label={current?.label ?? 'Settings'} className={cn('min-w-0', phoneList && 'max-md:hidden')}>
          <button
            type="button"
            onClick={() => setPhoneList(true)}
            className="mb-2 inline-flex cursor-pointer items-center gap-1 rounded-lg px-1 py-1 text-sm text-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent md:hidden"
          >
            <ChevronLeft size={14} /> All settings
          </button>
          {current && (
            <header className="mb-4">
              <h2 className="text-xl font-semibold tracking-tight text-fg">{current.label}</h2>
              <p className="mt-0.5 max-w-2xl text-sm text-muted">{current.desc}</p>
            </header>
          )}
          <Outlet />
        </section>
      </div>
    </Page>
  );
}
