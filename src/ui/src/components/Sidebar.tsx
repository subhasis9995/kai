import * as Tooltip from '@radix-ui/react-tooltip';
import { Link, useRouterState } from '@tanstack/react-router';
import {
  Activity,
  Archive,
  ChevronDown,
  GraduationCap,
  LayoutGrid,
  Mail,
  MessageSquare,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  PenLine,
  Settings,
  Sprout,
  Layers,
  Sun,
  SunMedium,
  Hammer,
  Telescope,
} from 'lucide-react';
import { useState, type ComponentType, type ReactNode } from 'react';
import { useNeedsYouQueue } from '@/api/agentHooks';
import { useMeter } from '@/api/hooks';
import { useNeedsYou } from '@/api/threadHooks';
import { AgentDock } from '@/components/AgentDock';
import { cn } from '@/lib/cn';
import { num } from '@/lib/format';
import { useUi, type ThemeChoice } from '@/store/ui';

interface Item {
  to: string;
  label: string;
  icon: ComponentType<{ size?: number; className?: string }>;
  badge?: boolean;
  threads?: boolean;   // badge = threads waiting on you (PTR-35)
}

export const GROUPS: { title: string; items: Item[] }[] = [
  {
    title: 'Co-worker',
    items: [
      { to: '/today', label: 'Today', icon: Sun },
      { to: '/chat', label: 'Chat', icon: MessageSquare },
      { to: '/threads', label: 'Threads', icon: Layers, threads: true },
    ],
  },
  {
    title: 'Learn',
    items: [
      { to: '/study', label: 'Study', icon: GraduationCap },
      { to: '/research', label: 'Research', icon: Telescope },
      { to: '/blog', label: 'Blog', icon: PenLine },
      { to: '/build', label: 'Build', icon: Hammer },
    ],
  },
  {
    title: 'Workspace',
    items: [
      { to: '/mail', label: 'Mail', icon: Mail },
      { to: '/garden', label: 'Garden', icon: Sprout },
      { to: '/apps', label: 'Apps & Tools', icon: LayoutGrid },
      { to: '/archive', label: 'Archive', icon: Archive },
      { to: '/settings', label: 'Settings', icon: Settings },
      { to: '/activity', label: 'Activity', icon: Activity, badge: true },
    ],
  },
];

/** A label that shows on hover AND keyboard focus (UI-12). Portalled, so the sidebar's overflow never clips it. */
function NavTip({ label, enabled, children }: { label: string; enabled: boolean; children: ReactNode }) {
  if (!enabled) return <>{children}</>;
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>{children}</Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content
          side="right"
          sideOffset={10}
          className="z-[120] rounded-md border border-line bg-surface-2 px-2 py-1 text-xs font-medium text-fg shadow-lg"
        >
          {label}
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

export function TokenMeter({ collapsed = false }: { collapsed?: boolean }) {
  const { data: m } = useMeter();
  const pct = m ? (m.daily_cap ? m.daily_pct : m.daily_used ? 6 : 0) : 0;
  const bar = m?.level === 'stop' ? 'bg-bad' : m?.level === 'warn' ? 'bg-warn' : 'bg-ok';
  const value = m ? (m.daily_cap ? `${m.daily_pct}%` : num(m.daily_used)) : '–';
  const detail = m
    ? `${m.daily_cap ? `${num(m.daily_used)} / ${num(m.daily_cap)}` : `${num(m.daily_used)} (no cap)`} tokens · local ${num(m.local_today)}${m.level === 'stop' ? ' · limit reached' : ''}`
    : 'Token telemetry';

  if (collapsed) {
    return (
      <NavTip label={`Claude today: ${value} · ${detail}`} enabled>
        <div tabIndex={0} aria-label={`Claude today: ${value}. ${detail}`} className="flex justify-center rounded-md py-1">
          <div className="h-7 w-1.5 overflow-hidden rounded-full bg-side-hi">
            <div className={cn('w-full transition-[height] duration-300 ease-out', bar)} style={{ height: `${Math.min(pct, 100)}%` }} />
          </div>
        </div>
      </NavTip>
    );
  }

  return (
    <Link to="/activity" search={{ tab: "usage" } as never} className="block rounded-lg border border-side-border bg-side-hi/60 px-2.5 py-2 no-underline" title="Claude / external tokens today - open Usage">
      <div className="flex justify-between text-xs text-side-muted">
        <span>Claude today</span>
        <b className="font-mono font-medium text-side-strong tabular-nums">{value}</b>
      </div>
      <div className="my-1.5 h-1 overflow-hidden rounded-full bg-side-border">
        <div className={cn('h-full rounded-full transition-[width] duration-300 ease-out', bar)} style={{ width: `${Math.min(pct, 100)}%` }} />
      </div>
      <div className="truncate text-xs text-side-muted tabular-nums">{detail}</div>
    </Link>
  );
}

interface ThemeOption {
  value: ThemeChoice;
  label: string;
  icon: ComponentType<{ size?: number; className?: string }>;
}
const SYSTEM_THEME: ThemeOption = { value: 'system', label: 'System', icon: Monitor };
const THEMES: ThemeOption[] = [
  SYSTEM_THEME,
  { value: 'light', label: 'Light', icon: SunMedium },
  { value: 'dark', label: 'Dark', icon: Moon },
];

/** System / Light / Dark. Collapsed: one button that cycles through the three. */
export function ThemeSelect({ collapsed = false }: { collapsed?: boolean }) {
  const theme = useUi((s) => s.theme);
  const setTheme = useUi((s) => s.setTheme);
  if (collapsed) {
    const i = Math.max(0, THEMES.findIndex((t) => t.value === theme));
    const cur = THEMES[i] ?? SYSTEM_THEME;
    const next = THEMES[(i + 1) % THEMES.length] ?? SYSTEM_THEME;
    const Icon = cur.icon;
    return (
      <NavTip label={`Theme: ${cur.label} (switch to ${next.label})`} enabled>
        <button
          type="button"
          aria-label={`Theme: ${cur.label}. Switch to ${next.label}`}
          onClick={() => setTheme(next.value)}
          className="grid h-8 w-8 cursor-pointer place-items-center rounded-md text-side-muted transition-colors hover:bg-side-hi hover:text-side-strong"
        >
          <Icon size={15} />
        </button>
      </NavTip>
    );
  }
  return (
    <div role="radiogroup" aria-label="Theme" className="flex rounded-lg border border-side-border bg-side-hi/60 p-0.5">
      {THEMES.map(({ value, label, icon: Icon }) => {
        const on = theme === value;
        return (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={on}
            onClick={() => setTheme(value)}
            className={cn(
              'flex h-7 flex-1 cursor-pointer items-center justify-center gap-1 rounded-md text-xs transition-colors duration-150 ease-out',
              on ? 'bg-side-accent/15 font-medium text-side-strong' : 'text-side-muted hover:text-side-strong',
            )}
          >
            <Icon size={13} className="shrink-0" />
            {label}
          </button>
        );
      })}
    </div>
  );
}

export function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = useRouterState({ select: (s) => s.location.pathname });
  const needsQueue = useNeedsYouQueue();
  const needs = useNeedsYou();
  const collapsed = useUi((s) => s.sidebarCollapsed);
  const toggleCollapsed = useUi((s) => s.toggleSidebar);

  // Collapsible section state persisted in localStorage
  const [collapsedSections, setCollapsedSections] = useState<Record<string, boolean>>(() => {
    try {
      const saved = localStorage.getItem('kai.sidebar.sections');
      return saved ? (JSON.parse(saved) as Record<string, boolean>) : {};
    } catch {
      return {};
    }
  });

  const toggleSection = (title: string) => {
    setCollapsedSections((prev) => {
      const next = { ...prev, [title]: !prev[title] };
      try {
        localStorage.setItem('kai.sidebar.sections', JSON.stringify(next));
      } catch {
        // storage unavailable
      }
      return next;
    });
  };

  return (
    <Tooltip.Provider delayDuration={250} skipDelayDuration={100}>
      <aside
        className={cn(
          'relative flex h-full min-h-0 flex-col gap-1 overflow-x-hidden overflow-y-auto border-r border-side-border bg-side p-2.5 text-side-fg transition-[width,padding] duration-200 ease-out select-none',
          collapsed ? 'w-16 items-center px-1.5' : 'w-full',
        )}
      >
        {/* Brand and collapse toggle */}
        <div className={cn('flex items-center pb-3 pt-1', collapsed ? 'flex-col gap-2' : 'justify-between px-1.5')}>
          <Link to="/today" onClick={onNavigate} aria-label="Kai home" className="group flex items-center gap-2.5 rounded-lg text-white no-underline">
            <span className="brand-k grid h-9 w-9 place-items-center rounded-xl text-base font-black tracking-tight transition-transform duration-150 group-hover:scale-105" aria-hidden>
              K
            </span>
            {!collapsed && (
              <span className="flex items-center gap-2">
                <span className="text-base font-semibold tracking-tight text-white">Kai</span>
                <span className="rounded-full border border-cyan-400/35 bg-cyan-500/15 px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wider text-cyan-300">
                  AI
                </span>
              </span>
            )}
          </Link>
          <NavTip label="Expand sidebar (Ctrl+\)" enabled={collapsed}>
            <button
              type="button"
              onClick={toggleCollapsed}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              className="grid h-8 w-8 cursor-pointer place-items-center rounded-md text-side-muted transition-colors hover:bg-side-hi hover:text-side-strong max-md:hidden"
            >
              {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
            </button>
          </NavTip>
        </div>

        {/* Navigation */}
        <nav aria-label="Main" className="flex w-full flex-col gap-2">
          {GROUPS.map((g) => {
            const isSectionCollapsed = !!collapsedSections[g.title] && !collapsed;
            const listId = `nav-group-${g.title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
            return (
              <div key={g.title} className="flex w-full flex-col gap-0.5">
                {!collapsed && (
                  <button
                    type="button"
                    onClick={() => toggleSection(g.title)}
                    aria-expanded={!isSectionCollapsed}
                    aria-controls={listId}
                    className="group flex cursor-pointer items-center justify-between rounded-md px-2 py-1 text-xs font-medium text-side-muted transition-colors hover:text-side-strong"
                  >
                    <span>{g.title}</span>
                    <ChevronDown
                      size={13}
                      aria-hidden
                      className={cn('transition-transform duration-200 ease-out', isSectionCollapsed ? '-rotate-90' : 'rotate-0')}
                    />
                  </button>
                )}

                {collapsed && <div className="mx-auto my-1.5 h-px w-6 bg-side-border" aria-hidden />}

                <div
                  id={listId}
                  inert={isSectionCollapsed || undefined}
                  aria-hidden={isSectionCollapsed || undefined}
                  className={cn(
                    'flex flex-col gap-0.5 overflow-hidden transition-[max-height,opacity] duration-200 ease-out',
                    isSectionCollapsed ? 'max-h-0 opacity-0' : 'max-h-[500px] opacity-100',
                  )}
                >
                  {g.items.map(({ to, label, icon: Icon, badge, threads: tb }) => {
                    const active =
                      pathname === to || pathname.startsWith(`${to}/`) || (to === '/activity' && (pathname.startsWith('/reviews') || pathname.startsWith('/inbox')));
                    const count = badge ? (needsQueue.data?.count || undefined) : tb ? needs.count || undefined : undefined;
                    return (
                      <NavTip key={to} label={count ? `${label} (${count})` : label} enabled={collapsed}>
                        <Link
                          to={to}
                          onClick={onNavigate}
                          aria-label={collapsed ? (count ? `${label}, ${count} unread` : label) : undefined}
                          aria-current={active ? 'page' : undefined}
                          className={cn(
                            'relative flex items-center gap-2.5 rounded-lg py-2 text-sm no-underline transition-colors duration-150 ease-out',
                            collapsed ? 'mx-auto h-10 w-10 justify-center px-0' : 'px-2.5',
                            // active: quiet tint + 2px indicator bar, no glow
                            'before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:rounded-full before:bg-side-accent before:opacity-0 before:transition-opacity',
                            active
                              ? 'nav-active-pill font-medium text-white'
                              : 'text-side-fg hover:bg-side-hi hover:text-side-strong',
                          )}
                        >
                          <Icon size={18} className={cn('shrink-0', active && 'text-white')} />
                          {!collapsed && <span className="truncate">{label}</span>}
                          {!!count &&
                            (collapsed ? (
                              <span aria-label={`${count} unread`} className="absolute right-1.5 top-1.5 h-2 w-2 rounded-full bg-side-accent ring-2 ring-side" />
                            ) : (
                              <span
                                aria-label={`${count} unread`}
                                className="ml-auto rounded-full bg-side-accent/20 px-1.5 text-xs font-medium text-side-strong tabular-nums"
                              >
                                {count}
                              </span>
                            ))}
                        </Link>
                      </NavTip>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </nav>

        {/* Footer: agent status, tokens, theme, shortcut hint, all on one quiet card style */}
        <div className={cn('mt-auto w-full space-y-2 pt-3', collapsed && 'flex flex-col items-center')}>
          <AgentDock inline />
          <TokenMeter collapsed={collapsed} />
          <ThemeSelect collapsed={collapsed} />
          {!collapsed && <div className="truncate px-2 text-xs text-side-muted">Ctrl+K search · g t/c/a go</div>}
        </div>
      </aside>
    </Tooltip.Provider>
  );
}
