import { Outlet, useNavigate, useRouterState } from '@tanstack/react-router';
import { Menu } from 'lucide-react';
import { useEffect, useState } from 'react';
import { useEventStream } from '@/api/events';
import { useOnboardingStatus } from '@/api/onboardingHooks';
import { AgentDock } from '@/components/AgentDock';
import { CommandPalette, pageTitle } from '@/components/CommandPalette';
import { Sidebar } from '@/components/Sidebar';
import { ErrorBoundary } from '@/components/ui/states';
import { Toaster } from '@/components/ui/toaster';
import { CompanionPanel } from '@/features/companion/CompanionPanel';
import { DesktopOverlay } from '@/features/desktop/DesktopOverlay';
import { cn } from '@/lib/cn';
import { useUi } from '@/store/ui';

/** First run (PC-38/C-U3): while `st.get_setting('onboarded') != '1'`, bounce every route to
 * `/welcome` instead of showing the app half-configured. Never fires again once the wizard (or a
 * Skip-through of it) has called `POST /api/onboarding/complete`. */
function useOnboardingRedirect() {
  const nav = useNavigate();
  const path = useRouterState({ select: (s) => s.location.pathname });
  const onboarding = useOnboardingStatus();
  useEffect(() => {
    if (onboarding.data?.onboarded === false && path !== '/welcome') void nav({ to: '/welcome' });
  }, [onboarding.data, path, nav]);
}

/** App shell: persistent sidebar, routed main area, optional right-hand companion panel (task, browser takeover, terminal). */
export function Shell() {
  useEventStream();
  useOnboardingRedirect();
  const [menu, setMenu] = useState(false);
  const path = useRouterState({ select: (s) => s.location.pathname });
  // Phone drawer: Escape closes it, like any other sheet.
  useEffect(() => {
    if (!menu) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenu(false);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [menu]);
  const companionOpen = useUi((s) => s.companion !== null || s.taskPanel !== null);
  const sidebarCollapsed = useUi((s) => s.sidebarCollapsed);
  return (
    <div
      className={cn(
        // phone: a 48px top bar row above the page; the sidebar and companion are fixed sheets, so they take no grid cell
        'grid h-dvh grid-rows-[minmax(0,1fr)] overflow-hidden transition-[grid-template-columns] duration-200 ease-out max-md:grid-cols-1 max-md:grid-rows-[48px_minmax(0,1fr)]',
        sidebarCollapsed
          ? (companionOpen ? 'grid-cols-[64px_minmax(0,1fr)] lg:grid-cols-[64px_minmax(0,1fr)_minmax(420px,46%)]' : 'grid-cols-[64px_minmax(0,1fr)]')
          : (companionOpen ? 'grid-cols-[232px_minmax(0,1fr)] lg:grid-cols-[232px_minmax(0,1fr)_minmax(420px,46%)]' : 'grid-cols-[232px_minmax(0,1fr)]'),
      )}
    >
      <div
        id="app-sidebar"
        className={cn(
          'min-h-0 max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-50 max-md:w-64 max-md:shadow-2xl max-md:transition-transform max-md:duration-200 max-md:ease-out',
          menu ? 'max-md:translate-x-0' : 'max-md:-translate-x-full max-md:shadow-none',
        )}
      >
        <Sidebar onNavigate={() => setMenu(false)} />
      </div>
      {menu && <button aria-label="Close menu" className="fixed inset-0 z-40 bg-black/50 md:hidden" onClick={() => setMenu(false)} />}
      {/* Phone top bar: menu, page title, agent status. Glass here and on the dock only. */}
      <header className="glass z-30 flex min-w-0 items-center gap-2 border-b border-line px-2 md:hidden" data-print="hide">
        <button
          type="button"
          aria-label="Open menu"
          aria-expanded={menu}
          aria-controls="app-sidebar"
          className="grid h-9 w-9 shrink-0 cursor-pointer place-items-center rounded-lg text-fg transition-colors hover:bg-fg/[0.06]"
          onClick={() => setMenu(true)}
        >
          <Menu size={18} />
        </button>
        <span className="min-w-0 flex-1 truncate text-sm font-semibold tracking-tight" data-testid="topbar-title">
          {pageTitle(path)}
        </span>
        <ErrorBoundary name="agent dock">
          <AgentDock />
        </ErrorBoundary>
      </header>
      <main className="min-h-0 min-w-0 overflow-y-auto overflow-x-hidden" data-testid="page-scroll">
        <ErrorBoundary name="page">
          <div key={path} className="page-slide-in h-full min-h-0">
            <Outlet />
          </div>
        </ErrorBoundary>
      </main>
      {companionOpen && (
        <div className="min-h-0 max-lg:fixed max-lg:inset-y-0 max-lg:right-0 max-lg:z-40 max-lg:w-[min(600px,100vw)] max-lg:shadow-2xl">
          <ErrorBoundary name="companion panel">
            <CompanionPanel />
          </ErrorBoundary>
        </div>
      )}
      <CommandPalette />
      <Toaster />
      <DesktopOverlay />
    </div>
  );
}
