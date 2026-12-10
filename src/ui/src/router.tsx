import { createRootRoute, createRoute, createRouter, lazyRouteComponent, redirect } from '@tanstack/react-router';
import { Shell } from '@/components/Shell';
import { Chat } from '@/routes/Chat';
import { Today } from '@/routes/Today';
import { SettingsLayout } from '@/routes/settings/SettingsLayout';

// Core screens (Today, Chat) ship in the main bundle; the rest are loaded on first visit.
const root = createRootRoute({ component: Shell });
const r = <P extends string>(path: P, component: Parameters<typeof createRoute>[0]['component']) => createRoute({ getParentRoute: () => root, path, component });

const index = createRoute({
  getParentRoute: () => root,
  path: '/',
  beforeLoad: () => {
    throw redirect({ to: '/today' });
  },
});
const settings = createRoute({ getParentRoute: () => root, path: '/settings', component: SettingsLayout });
const settingsIndex = createRoute({
  getParentRoute: () => settings,
  path: '/',
  beforeLoad: () => {
    throw redirect({ to: '/settings/you' });
  },
});
const child = <P extends string>(path: P, component: Parameters<typeof createRoute>[0]['component']) => createRoute({ getParentRoute: () => settings, path, component });
const oldSetting = <P extends string>(path: P, to: string, search?: Record<string, string>) =>
  createRoute({
    getParentRoute: () => settings,
    path,
    beforeLoad: () => {
      throw redirect({ to, search } as never);
    },
  });
const search = createRoute({
  getParentRoute: () => root,
  path: '/search',
  component: lazyRouteComponent(() => import('@/routes/Search'), 'SearchPage'),
  validateSearch: (s: Record<string, unknown>): { q?: string } => (typeof s['q'] === 'string' && s['q'] ? { q: s['q'] } : {}),
});

const browser = createRoute({
  getParentRoute: () => root,
  path: '/browser',
  component: lazyRouteComponent(() => import('@/routes/Browser'), 'BrowserPage'),
  validateSearch: (s: Record<string, unknown>): { session?: string } => (typeof s['session'] === 'string' && s['session'] ? { session: s['session'] } : {}),
});

// `/activity` is the single home of Needs you / Running / History / Alerts; `/inbox` and `/reviews` redirect here.
const reviews = createRoute({
  getParentRoute: () => root,
  path: '/reviews',
  beforeLoad: () => {
    throw redirect({ to: '/activity' });
  },
});

const inbox = createRoute({
  getParentRoute: () => root,
  path: '/inbox',
  beforeLoad: () => {
    throw redirect({ to: '/activity' });
  },
});

const lessonSearch = (s: Record<string, unknown>): { lesson?: string } => (typeof s['lesson'] === 'string' && s['lesson'] ? { lesson: s['lesson'] } : {});
const study = <P extends string>(path: P, name: 'StudyCoursePage' | 'StudyQuizPage' | 'StudyCardsPage' | 'StudyPrintPage') =>
  createRoute({ getParentRoute: () => root, path, component: lazyRouteComponent(() => import('@/routes/StudyCourse'), name), validateSearch: lessonSearch });

const redir = (path: string, to: string, search?: Record<string, string>) =>
  createRoute({
    getParentRoute: () => root,
    path,
    beforeLoad: () => {
      throw redirect({ to, search });
    },
  });

const welcome = createRoute({
  getParentRoute: () => root,
  path: '/welcome',
  component: lazyRouteComponent(() => import('@/routes/Welcome'), 'Welcome'),
});

const routeTree = root.addChildren([
  index,
  welcome,
  r('/today', Today),
  r('/chat', Chat),
  r('/chat/$sid', Chat),
  r('/archive', lazyRouteComponent(() => import('@/routes/Archive'), 'Archive')),
  search,
  browser,
  r('/mail', lazyRouteComponent(() => import('@/routes/Mail'), 'MailPage')),
  r('/calendar', lazyRouteComponent(() => import('@/routes/Calendar'), 'CalendarPage')),
  r('/apps', lazyRouteComponent(() => import('@/routes/Apps'), 'AppsPage')),
  r('/garden', lazyRouteComponent(() => import('@/routes/Garden'), 'GardenPage')),
  reviews,
  inbox,
  redir('/goals', '/threads'),
  r('/study', lazyRouteComponent(() => import('@/routes/Study'), 'StudyPage')),
  study('/study/$courseId', 'StudyCoursePage'),
  study('/study/$courseId/quiz', 'StudyQuizPage'),
  study('/study/$courseId/cards', 'StudyCardsPage'),
  study('/study/$courseId/print', 'StudyPrintPage'),
  r('/blog', lazyRouteComponent(() => import('@/routes/Blog'), 'BlogPage')),
  r('/blog/$postId', lazyRouteComponent(() => import('@/routes/Blog'), 'BlogPostRoute')),
  r('/research', lazyRouteComponent(() => import('@/routes/Research'), 'ResearchPage')),
  r('/research/$reportId', lazyRouteComponent(() => import('@/routes/Research'), 'ResearchReportRoute')),
  r('/build', lazyRouteComponent(() => import('@/routes/Build'), 'BuildPage')),
  r('/build/$jobId', lazyRouteComponent(() => import('@/routes/Build'), 'BuildJobRoute')),
  r('/todo', lazyRouteComponent(() => import('@/routes/Todo'), 'TodoPage')),
  redir('/notes', '/threads'),
  r('/threads', lazyRouteComponent(() => import('@/routes/Threads'), 'ThreadsPage')),
  r('/threads/$ref', lazyRouteComponent(() => import('@/routes/Threads'), 'ThreadRoute')),
  redir('/ideas', '/today'),
  r('/routines', lazyRouteComponent(() => import('@/routes/Routines'), 'RoutinesPage')),
  r('/watches', lazyRouteComponent(() => import('@/routes/Watches'), 'WatchesPage')),
  r('/documents', lazyRouteComponent(() => import('@/routes/Documents'), 'DocumentsPage')),
  redir('/finance', '/apps'),
  r('/computer', lazyRouteComponent(() => import('@/routes/Computer'), 'ComputerPage')),
  r('/activity', lazyRouteComponent(() => import('@/routes/Activity'), 'ActivityPage')),
  r('/tasks', lazyRouteComponent(() => import('@/routes/Tasks'), 'TasksPage')),
  r('/tasks/$id', lazyRouteComponent(() => import('@/routes/Tasks'), 'TaskDetail')),
  redir('/skills', '/settings/brain'),
  redir('/lessons', '/settings/brain'),
  redir('/memory', '/settings/brain'),
  redir('/usage', '/activity', { tab: 'usage' }),
  settings.addChildren([
    settingsIndex,
    child('/you', lazyRouteComponent(() => import('@/routes/settings/YouSettings'), 'YouSettings')),
    child('/voice', lazyRouteComponent(() => import('@/routes/settings/VoiceSettings'), 'VoiceSettings')),
    child('/models', lazyRouteComponent(() => import('@/routes/settings/ModelsSettings'), 'ModelsSettings')),
    child('/brain', lazyRouteComponent(() => import('@/routes/settings/BrainMemorySettings'), 'BrainMemorySettings')),
    child('/connections', lazyRouteComponent(() => import('@/routes/settings/ConnectionsSettings'), 'ConnectionsSettings')),
    child('/permissions', lazyRouteComponent(() => import('@/routes/settings/PermissionsSettings'), 'PermissionsSettings')),
    child('/study', lazyRouteComponent(() => import('@/routes/settings/StudySettings'), 'StudySettings')),
    child('/delegate', lazyRouteComponent(() => import('@/features/delegate/DelegateSettings'), 'DelegateSettings')),
    child('/backups', lazyRouteComponent(() => import('@/routes/settings/BackupsSettings'), 'BackupsSettings')),
    // Old section URLs keep working: they land on the section that absorbed them.
    oldSetting('/profile', '/settings/you'),
    oldSetting('/general', '/settings/you'),
    oldSetting('/assistant', '/settings/you'),
    oldSetting('/notifications', '/settings/you'),
    oldSetting('/memory', '/settings/brain'),
    oldSetting('/lessons', '/settings/brain'),
    oldSetting('/skills', '/settings/brain'),
    oldSetting('/mail', '/settings/connections'),
    oldSetting('/connectors', '/settings/connections'),
    oldSetting('/mcp', '/settings/connections'),
    oldSetting('/usage', '/activity', { tab: 'usage' }),
  ]),
]);

export const router = createRouter({ routeTree, basepath: '/app', defaultPreload: 'intent' });

declare module '@tanstack/react-router' {
  interface Register {
    router: typeof router;
  }
}
