import { test as base, expect, type Page, type Route } from '@playwright/test';

export { expect };

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

export const meter = { daily_used: 1200, daily_cap: 0, daily_pct: 0, monthly_used: 1200, monthly_cap: 0, monthly_pct: 0, level: 'ok', local_today: 300, cost_today: 0, cost_month: 0 };
export const card = (over: Record<string, unknown> = {}) => ({
  id: 1, uid: 'u1', day: new Date().toISOString().slice(0, 10), kind: 'news', category: 'politics', title: 'Parliament passes bill', body: '- Point one [1]\n\n**Headlines**\n- [A](https://a.example)',
  sources: [{ n: 1, title: 'A', url: 'https://a.example', source: 'The Hindu' }], tier: 'local', tokens: 0, starred: 0, read: 0, dismissed: 0, created_at: 'x', ...over,
});
export const session = { id: 's1', title: 'Trip chat', task_id: null, created_at: 'x', updated_at: 'x', archived: 0 };
export const message = (over: Record<string, unknown> = {}) => ({ id: 1, session: 's1', role: 'assistant', kind: 'text', content: 'hi', task_id: null, ts: '2026-09-25T10:00:00Z', client_id: null, meta: null, ...over });
export const task = { id: 7, channel: 'web', sender: 'me', message: 'write hello.py', status: 'Done', plan: JSON.stringify([{ step: 'Write file', weight: 'heavy' }]), result: 'Created hello.py', cloud_tokens: 900, created_at: 'x', done_at: 'x', workspace: 'C:/w' };

/** Mocks the whole backend with in-memory state. Tests can override or inspect through the returned object. */
export async function mockApi(page: Page, opts: { cards?: unknown[]; messages?: unknown[]; profileError?: boolean; reviews?: unknown[] } = {}) {
  const files: { id: string; [k: string]: unknown }[] = [];
  const state = { cards: opts.cards ?? [card()], messages: opts.messages ?? [], posts: [] as { url: string; body: unknown }[], memories: [{ id: 1, text: 'User likes chai', kind: 'preference', pinned: 0, deleted: 0, confidence: 0.9, created_at: 'x', updated_at: 'x', use_count: 0 }], budgets: { daily: 0, monthly: 0 }, imapUser: '', inbox: [{ id: 1, ts: '2026-09-26T10:00:00Z', category: 'watch', title: 'Widget price', body: 'Price is 18.00', link: '/watches', read: 0, urgent: 0 }, { id: 2, ts: '2026-09-26T09:00:00Z', category: 'needs_you', title: 'Approve the reply', body: '', link: '/activity', read: 0, urgent: 1 }] as unknown as { id: number; read: number; [k: string]: unknown }[], goals: [{ id: 1, title: 'Run a 10k', outcome: 'Finish a race', target_date: '2026-12-31', status: 'active', progress: 0, milestones: [{ id: 10, title: 'Run 3k', due: '2026-09-01', status: 'open', overdue: true }, { id: 11, title: 'Run 5k', due: '2026-11-15', status: 'open', overdue: false }], links: [], overdue: 1, days_left: 96, next_milestone: null }] as unknown as { id: number; milestones: { id: number; status: string }[]; [k: string]: unknown }[], watches: [{ id: 4, name: 'Widget price', kind: 'price_below', params: {}, interval_min: 60, status: 'paused', paused_reason: 'paused after 6 failed checks: page returned HTTP 503', fail_count: 6, last_check: '2026-09-26T09:00:00Z', next_check: 'x', last_value: '18.00', alerts: 2 }] as Record<string, unknown>[], ideas: [{ id: 1, title: 'Reply to Boss: Quarterly numbers', body: 'No reply from you yet.', kind: 'mail', status: 'new', evidence: [{ kind: 'mail', ref: 't1', quote: 'Can you send the summary by EOD?', from: 'Boss' }], action: { type: 'task', prompt: 'Draft a reply' }, result: '' }] as Record<string, unknown>[], routines: [] as Record<string, unknown>[],  docs: [{ id: 'd1', name: 'slip.pdf', mime: 'application/pdf', size: 2048, source: 'mail', source_ref: 'm1', pages: 2, created: '2026-09-26T10:00:00Z' }] as Record<string, unknown>[], job: { id: 'j1', status: 'needs_input', source_doc: 'd1', filled_doc: null, thread_id: 't1', reply_to: 'teacher@school.example', subject: 'Re: Permission slip', fields: [{ name: 'student_name', type: 'text', value: null, required: true, readonly: false, fillable: true, page: 0, rects: [] }], review_id: null, error: '', created: 'x' } as Record<string, unknown>, finance: null as Record<string, unknown> | null,  google: { client_configured: false, connected: false, email: null as string | null, status: 'none', scopes: [] as string[], redirect_uri: 'http://127.0.0.1:8787/api/google/callback' }, takeover: [] as string[], run: { id: 'r1', trace: [], allowed_domains: [], goal: 'find the price', status: 'needs_user', final: '', session_id: 's1', review_id: null, reason: 'please solve the captcha', steps: 2, escalated: 0, tainted: 1, created: '2026-09-26T10:00:00Z', updated: 'x' } as Record<string, unknown>, paused: false, autonomy: 'ask_external', grants: [] as { domain: string; kind: string; ts: string }[], reviews: (opts.reviews ?? []) as unknown[], identity: { name: 'Kai', tone: '', avatar: '🪁', color: 'sky', colors: ['sky', 'sand', 'lilac', 'mint', 'rose'] }, threads: [{ id: 's1', title: 'Trip chat', archived: 0, updated_at: '2026-09-26T10:00:00Z', is_main: true }] as { id: string; title: string; archived: number; updated_at: string; is_main?: boolean }[], mainThread: 's1' as string | null, archivedThreads: [] as { id: string; title: string; archived: number; updated_at: string }[], apps: [{ id: 'browser', name: 'Browser', group: 'Hands', description: 'Autonomous web browsing', status: 'ready', detail: 'Edge active', capabilities: [{ tool: 'browser_open', risk: 'READ' }], manage_link: '/browser', testable: true }, { id: 'computer', name: 'Computer', group: 'Hands', description: 'Sandboxed code execution', status: 'ready', detail: 'AppContainer', capabilities: [{ tool: 'run_command', risk: 'WRITE_LOCAL' }], manage_link: '/computer', testable: true }, { id: 'google', name: 'Google', group: 'Connectors', description: 'Gmail and Google Calendar', status: 'needs_setup', detail: 'Connect OAuth', capabilities: [{ tool: 'mail_send', risk: 'WRITE_EXTERNAL' }], manage_link: '/settings/connectors', testable: true }, { id: 'documents', name: 'Documents', group: 'Tools', description: 'PDF form filling and document store', status: 'ready', detail: 'Store ok', capabilities: [{ tool: 'pdf_fill', risk: 'WRITE_LOCAL' }], manage_link: '/documents', testable: true }, { id: 'finance', name: 'Finance', group: 'Tools', description: 'Bank statement analysis', status: 'ready', detail: 'Ready', capabilities: [{ tool: 'finance_import', risk: 'WRITE_LOCAL' }], manage_link: '/finance', testable: false }, { id: 'automation', name: 'Automation', group: 'Hands', description: 'Goals, watches, routines, inbox', status: 'ready', detail: 'Engine active', capabilities: [{ tool: 'create_goal', risk: 'WRITE_LOCAL' }], manage_link: '/goals', testable: true }] as Record<string, unknown>[] };
  await page.route((u) => u.pathname.startsWith('/api/') || u.pathname.startsWith('/tasks'), async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const m = req.method();
    let body: unknown = null;
    try { body = req.postDataJSON(); } catch { /* not json */ }
    if (m !== 'GET') state.posts.push({ url: path, body });
    if (path === '/api/events') return route.fulfill({ status: 200, contentType: 'text/event-stream', body: ': ok\n\n' });
    if (path === '/api/usage/meter') return json(route, meter);
    if (path === '/api/jobs') return json(route, { jobs: [{ name: 'morning_brief', at: '07:30', enabled: true, last_run_day: '2026-09-25', last_status: 'ok', last_error: null, last_run_at: null, attempts: 0, running: false }] });
    if (path === '/api/cards' && m === 'GET') return json(route, { cards: state.cards, counts: { count: state.cards.length, unread: 1 } });
    if (path === '/api/cards/days') return json(route, { days: [{ day: '2026-09-25', count: 1, unread: 1, starred: 0 }] });
    if (/\/api\/cards\/\d+\/(star|read|dismiss)$/.test(path)) return json(route, card({ starred: 1 }));
    if (/\/api\/cards\/\d+\/discuss$/.test(path)) return json(route, { session_id: 'card-1' });
    if (path === '/api/chat/threads' && m === 'GET') return json(route, { threads: state.threads, main: state.mainThread });
    if (path === '/api/chat/main' && m === 'POST') return json(route, { id: state.mainThread });
    if (path === '/api/chat/archived' && m === 'GET') return json(route, { threads: state.archivedThreads });
    if (/^\/api\/chat\/sessions\/[^/]+\/main$/.test(path) && m === 'PUT') {
      const sid = path.split('/')[4] ?? null;
      state.mainThread = sid;
      state.threads = state.threads.map((t) => ({ ...t, is_main: t.id === sid }));
      return json(route, { main: sid });
    }
    if (/^\/api\/chat\/sessions\/[^/]+\/restore$/.test(path) && m === 'POST') {
      const sid = path.split('/')[4];
      const found = state.archivedThreads.find((t) => t.id === sid);
      if (found) {
        state.archivedThreads = state.archivedThreads.filter((t) => t.id !== sid);
        state.threads = [...state.threads, { ...found, archived: 0 }];
      }
      return json(route, { archived: 0 });
    }
    if (/^\/api\/chat\/sessions\/[^/]+\/permanent$/.test(path) && m === 'DELETE') {
      const sid = path.split('/')[4];
      state.archivedThreads = state.archivedThreads.filter((t) => t.id !== sid);
      return json(route, { ok: true });
    }
    if (/^\/api\/chat\/sessions\/[^/]+\/export\.md$/.test(path)) {
      return route.fulfill({
        status: 200,
        contentType: 'text/markdown',
        headers: { 'Content-Disposition': 'attachment; filename="chat.md"' },
        body: '# Trip chat\n\n**You**: Plan a trip\n\n**Kai**: Here is your itinerary',
      });
    }
    if (/^\/api\/chat\/sessions\/[^/]+$/.test(path) && m === 'PATCH') {
      const sid = path.split('/')[4];
      const title = (body as { title: string }).title;
      state.threads = state.threads.map((t) => (t.id === sid ? { ...t, title } : t));
      return json(route, { id: sid, title });
    }
    if (/^\/api\/chat\/sessions\/[^/]+$/.test(path) && m === 'DELETE') {
      const sid = path.split('/')[4];
      const found = state.threads.find((t) => t.id === sid);
      if (found) {
        state.threads = state.threads.filter((t) => t.id !== sid);
        state.archivedThreads = [...state.archivedThreads, { ...found, archived: 1 }];
      }
      return route.fulfill({ status: 204 });
    }
    if (path === '/api/chat/sessions' && m === 'GET') return json(route, { sessions: state.threads });
    if (path === '/api/chat/sessions' && m === 'POST') {
      const b = body as { title?: string } | null;
      const newSid = `s${state.threads.length + 1}`;
      const newTh = { id: newSid, title: b?.title || 'New chat', archived: 0, updated_at: '2026-09-26T10:00:00Z', is_main: false };
      state.threads = [...state.threads, newTh];
      return json(route, { id: newSid });
    }
    if (/\/api\/chat\/sessions\/[^/]+\/messages$/.test(path) && m === 'GET') return json(route, { session, messages: state.messages, tasks: { '7': { id: 7, status: 'Done', message: 'write hello.py', cloud_tokens: 900, done_steps: 1, total_steps: 1, result: 'Created hello.py', approval: null } } });
    if (/\/api\/chat\/sessions\/[^/]+\/messages$/.test(path) && m === 'POST') {
      const text = (body as { text: string }).text;
      const user = message({ id: 10, role: 'user', content: text, client_id: (body as { client_id: string }).client_id });
      let replyContent = 'Tokyo is the capital.';
      let replyMeta: Record<string, unknown> | null = { tier: 'web', local_tokens: 20, ext_tokens: 0, steps: ['searched'], sources: [] };
      if (text.startsWith('/goals')) {
        replyContent = 'Here are your goals:';
        replyMeta = { cards: [{ type: 'goal', title: 'Run a 10k', next: 'Run 3k' }] };
      } else if (text.startsWith('/reviews')) {
        replyContent = 'Pending reviews:';
        replyMeta = { cards: [{ type: 'review', summary: 'To: a@b.co | Subject: hi', tool: 'mail_send' }] };
      } else if (text.startsWith('/docs')) {
        replyContent = 'Recent documents:';
        replyMeta = { cards: [{ type: 'document', title: 'slip.pdf' }] };
      }
      const reply = message({ id: 11, content: replyContent, meta: replyMeta });
      state.messages = [...state.messages, user, reply];
      const lines = [{ type: 'user', message: user }, { type: 'status', text: 'Searching the web…' }, { type: 'delta', text: replyContent }, { type: 'final', message: reply }].map((e) => JSON.stringify(e)).join('\n') + '\n';
      return route.fulfill({ status: 200, contentType: 'application/x-ndjson', body: lines });
    }
    if (path === '/api/approvals') return json(route, { approvals: [] });
    if (path === '/tasks' || path === '/api/tasks') return json(route, [task]);
    if (path === '/api/memory' && m === 'GET') return json(route, { memories: state.memories, share_claude: false });
    if (path === '/api/memory/style') return json(route, { text: 'You like short answers.', locked: false, updated: null });
    if (/^\/api\/memory\/\d+$/.test(path) && m === 'PUT') { state.memories = state.memories.map((x) => ({ ...x, text: (body as { text: string }).text })); return json(route, state.memories[0]); }
    if (path === '/api/usage') return json(route, { summary: { today: { external_tokens: 1200, local_tokens: 300, cost_usd: 0.02, calls: 4 }, month: { external_tokens: 1200, local_tokens: 300, cost_usd: 0.02, calls: 4 } }, budget: { ...meter, daily_cap: state.budgets.daily, monthly_cap: state.budgets.monthly }, by_day: [], by_feature: [] });
    if (path === '/api/usage/budget') { state.budgets = body as typeof state.budgets; return json(route, { ...meter, daily_cap: state.budgets.daily, monthly_cap: state.budgets.monthly }); }
    if (path === '/api/audit') return json(route, { events: [] });
    if (path === '/api/health') return json(route, { status: 'ok', breakers: { local: { state: 'closed', fails: 0 } }, budget: 'ok', recent_errors: [], resources: { threads: ['MainThread'], thread_count: 1, rss_mb: 80, models: { resident: ['ollama:qwen3'] } } });
    if (path === '/api/profile' && m === 'GET') return json(route, { name: 'Sub', city: 'Kolkata', state: '', country: 'India', timezone: 'Asia/Kolkata', languages: ['en', 'bn'], brief_language: 'en', interests: [], topics: ['local'], brief_time: '07:30', tone: 'warm' });
    if (path === '/api/profile' && m === 'PUT') return opts.profileError ? json(route, { error: { code: 'VALIDATION', message: 'brief_time must be HH:MM (24h).', hint: 'Example: 07:30', cid: 'req-1' } }, 400) : json(route, body);
    if (path === '/api/profile/options') return json(route, { languages: { en: 'English', bn: 'Bengali' }, tones: ['warm', 'concise'], timezones: ['Asia/Kolkata', 'UTC'] });
    if (path === '/api/voice/status') return json(route, { model: 'small', installed: true, downloading: false, loaded: true, error: null, approx_mb: 470, languages: ['en', 'bn'] });
    if (path === '/api/voice/stt') return json(route, { text: 'what is the capital of Japan', language: 'en', duration: 2.1 });
    if (/\/api\/tasks\/\d+\/files$/.test(path)) return json(route, { workspace: 'C:/w', files: [{ path: 'hello.py', size: 20 }] });
    if (/\/api\/tasks\/\d+\/file$/.test(path)) return json(route, { kind: 'code', content: 'print("hi")', size: 11, truncated: false });
    if (/^\/tasks\/\d+\/trace$/.test(path) || /\/api\/tasks\/\d+\/trace$/.test(path)) return json(route, [{ task_id: 7, seq: 1, agent: 'manager', thought: 'plan it', action: null, observation: null, ts: 'x' }]);
    if (/^\/tasks\/\d+$/.test(path)) return json(route, task);
    if (path === '/api/search') return json(route, { cards: [{ id: 1, day: '2026-09-25', kind: 'news', title: 'Parliament passes bill', snippet: 'Point one' }], memories: [], chats: [], tasks: [], total: 1 });
    if (path === '/api/skills') return json(route, { skills: [{ name: 'python-tdd', description: 'tdd', version: 2, status: 'active', uses: 4, success_rate: 0.75, hash: 'abcdef123456', provenance: { created_by: 'agent', source_task_id: 10 } }] });
    if (path === '/api/skills/python-tdd' && m === 'GET') return json(route, { name: 'python-tdd', text: '# TDD\nWrite test first.', version: 2, status: 'active', uses: 4, success_rate: 0.75 });
    if (path === '/api/skills/python-tdd/versions') return json(route, { versions: [{ version: 2, hash: 'abcdef123456', is_current: true }, { version: 1, hash: '098765fedcba', is_current: false }] });
    if (path === '/api/skills/python-tdd/diff') return json(route, { diff: '--- v1\n+++ v2\n@@ -1 +1 @@\n-Write test\n+Write test first.' });
    if (path === '/api/skills/python-tdd/rollback') return json(route, { name: 'python-tdd', version: 3, status: 'active' });
    if (path === '/api/skills/python-tdd/test-run') return json(route, { ok: true, output: 'Verified OK (Ran in AppContainer Sandbox)', sandbox: true });
    if (path === '/api/mcp/servers' && m === 'GET') return json(route, { servers: [{ id: 'github', name: 'GitHub Tools', transport: 'stdio', command: ['npx', 'server-github'], default_risk: 'WRITE_EXTERNAL', read_only: false, enabled: true, timeout: 30, connected: true, tools: ['mcp_github_create_issue', 'mcp_github_read_file'], tool_count: 2 }] });
    if (path === '/api/mcp/servers' && m === 'POST') return json(route, { id: 'custom', name: 'Custom', transport: 'stdio', command: [], default_risk: 'WRITE_EXTERNAL', read_only: false, enabled: true, timeout: 30, connected: false });
    if (path === '/api/mcp/servers/test') return json(route, { ok: true, tools: [{ name: 'test_tool' }] });
    if (/\/api\/mcp\/servers\/[^/]+\/toggle/.test(path)) return json(route, { id: 'github', name: 'GitHub Tools', enabled: false, connected: false });
    if (/\/api\/mcp\/servers\/[^/]+$/.test(path) && m === 'DELETE') return json(route, { ok: true });
    if (path === '/api/mcp/config' && m === 'GET') return json(route, { enabled: true, token: 'mcp-secret-token-12345', exposed_tools: null, available_tools: [{ name: 'read_file', description: 'Read a file', risk: 'READ' }], endpoint: '/api/mcp' });
    if (path === '/api/mcp/token/regenerate') return json(route, { token: 'new-regenerated-token-67890' });
    if (path === '/api/lessons') return json(route, { lessons: [] });
    if (path === '/api/autostart') return json(route, { enabled: false, command: null, current: false });
    if (path === '/api/notify/mute') return json(route, { muted: false });
    if (path === '/api/settings/output') return json(route, { path: 'C:/w', custom: false });
    if (path === '/api/reviews' && m === 'GET') return json(route, { reviews: state.reviews });
    if (/^\/api\/reviews\/[^/]+\/decide$/.test(path)) { state.reviews = []; return json(route, { status: 'ok', reason: '', error_code: null, receipt_id: 'rc1' }); }
    if (path === '/api/receipts') return json(route, { receipts: [{ id: 'rc0', ts: '2026-09-26T10:00:00Z', tool: 'note', risk: 'WRITE_LOCAL', outcome: 'ok', summary: 'note ok', undo: null, undone: 0, task_id: null }] });
    if (path === '/api/agent/state') return json(route, { paused: state.paused, reason: '', pending_reviews: state.reviews.length, tools: 6 });
    if (path === '/api/agent/activity' && m === 'GET') {
      const st = state.paused ? 'paused' : state.reviews.length ? 'needs_you' : 'idle';
      const hd = state.paused ? 'Paused' : state.reviews.length ? 'Approval needed' : 'Ready';
      return json(route, {
        status: st,
        headline: hd,
        paused: state.paused,
        reason: state.paused ? 'Paused by user' : '',
        running: [],
        needs_you: state.reviews.map((r: any) => ({ kind: 'review', id: r.id, title: `Approve ${r.tool}`, link: '/activity' })),
        reviews: state.reviews,
        receipts: [{ id: 'rc0', ts: '2026-09-26T10:00:00Z', tool: 'note', risk: 'WRITE_LOCAL', outcome: 'ok', summary: 'note ok', undo: null, undone: 0, task_id: null }],
      });
    }
    if (path === '/api/identity' && m === 'GET') return json(route, state.identity);
    if (path === '/api/identity' && m === 'PUT') { state.identity = { ...state.identity, ...(body as object) }; return json(route, state.identity); }
    if (path === '/api/apps' && m === 'GET') return json(route, { apps: state.apps });
    if (/^\/api\/apps\/[^/]+\/test$/.test(path) && m === 'POST') {
      const id = path.split('/')[3];
      if (id === 'google') return json(route, { ok: false, detail: 'Not connected', ms: 5 });
      return json(route, { ok: true, detail: 'Works', ms: 14 });
    }
    if (/^\/api\/tasks\/\d+\/cancel$/.test(path) && m === 'POST') {
      const id = Number(path.split('/')[3]);
      return json(route, { id, status: 'Failed', result: 'Cancelled by you.' });
    }
    if (/^\/api\/tasks\/\d+\/retry$/.test(path) && m === 'POST') {
      return json(route, { id: 99, status: 'Queued', message: 'write hello.py' });
    }
    if (path === '/api/agent/pause' || path === '/api/agent/resume') { state.paused = path.endsWith('pause'); return json(route, { paused: state.paused, reason: '', pending_reviews: 0, tools: 6 }); }
    if (path === '/api/permissions' && m === 'GET') return json(route, { grants: state.grants, autonomy: state.autonomy, levels: ['ask_always', 'ask_external', 'trusted_routines'], paused: state.paused, vault: ['bank'], desktop_apps: [] });
    if (path === '/api/permissions/autonomy' && m === 'PUT') { state.autonomy = (body as { level: string }).level; return json(route, { autonomy: state.autonomy }); }
    if (path === '/api/permissions/grants' && m === 'POST') { state.grants = [...state.grants, { ...(body as object), ts: 'x' } as never]; return json(route, { grants: state.grants }); }
    if (path === '/api/permissions/grants' && m === 'DELETE') { state.grants = []; return json(route, { removed: 1 }); }
    if (path === '/api/browser/sessions' && m === 'GET') return json(route, { sessions: [{ id: 's1', url: 'https://news.example/', title: 'News', status: 'active' }], saved: [], takeover: state.takeover });
    if (path === '/api/browser/sessions/s1/screenshot') return route.fulfill({ status: 200, contentType: 'image/jpeg', body: Buffer.from('/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAAMCAgMCAgMDAwMEAwMEBQgFBQQEBQoHBwYIDAoMDAsKCwsNDhIQDQ4RDgsLEBYQERMUFRUVDA8XGBYUGBIUFRT/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q==', 'base64') });
    if (path === '/api/browser/sessions/s1/takeover') { state.takeover = (body as { active: boolean }).active ? ['s1'] : []; return json(route, { takeover: state.takeover }); }
    if (path === '/api/browser/sessions/s1/input') return json(route, { id: 's1' });
    if (path === '/api/browser/runs' && m === 'GET') return json(route, { runs: [state.run] });
    if (path === '/api/browser/runs' && m === 'POST') { state.run = { ...state.run, id: 'r2', goal: (body as { goal: string }).goal, status: 'running', final: '' }; return json(route, state.run); }
    if (path === '/api/browser/runs/r1' || path === '/api/browser/runs/r2') return json(route, state.run);
    if (path === '/api/browser/runs/r1/resume') { state.run = { ...state.run, status: 'done', final: 'Continued and finished.' }; return json(route, state.run); }
    if (path === '/api/computer/status') return json(route, { active: 'appcontainer', backends: [{ name: 'appcontainer', available: true, reason: 'ok', isolation: 'kernel', network: false }], workspace: 'C:/w', used_bytes: 2048, quota_bytes: 1048576, jobs: [] });
    if (path === '/api/computer/files') return json(route, { path: '', entries: [{ name: 'today.md', path: 'today.md', dir: false, size: 12, mtime: 1 }], used_bytes: 2048, quota_bytes: 1048576 });
    if (path === '/api/computer/file' && m === 'GET') return json(route, { path: 'today.md', content: '# Today', truncated: false });
    if (path === '/api/computer/file' && m === 'PUT') return json(route, { path: 'today.md', size: 9 });
    if (path === '/api/computer/run') return json(route, { exit_code: 0, ok: true, stdout: '42\n', stderr: '', timed_out: false, truncated: false, duration_ms: 9, backend: 'appcontainer' });
    if (path === '/api/computer/history') return json(route, { commands: [{ id: 1, ts: '2026-09-26T10:00:00Z', command: 'python a.py', exit_code: 0, backend: 'appcontainer', duration_ms: 9, timed_out: 0, stdout_tail: '42', stderr_tail: '' }] });
    if (path === '/api/google/status') return json(route, { ...state.google, available_scopes: ['mail.read', 'mail.compose', 'mail.send', 'mail.modify', 'calendar.read', 'calendar.write'] });
    if (path === '/api/google/client' && m === 'PUT') { state.google = { ...state.google, client_configured: true }; return json(route, state.google); }
    if (path === '/api/mail/status') return json(route, { provider: state.google.connected ? 'gmail' : 'imap', account: state.google.connected ? 'google:me@example.com' : state.imapUser ? `imap:${state.imapUser}` : '', imap: state.imapUser ? { user: state.imapUser, imap_host: 'imap.x' } : {}, gmail: state.google });
    if (path === '/api/mail/accounts/imap' && m === 'POST') return json(route, { accounts: [], active_account_id: '' });
    if (path === '/api/mail/imap' && m === 'PUT') { state.imapUser = (body as { user: string }).user; return json(route, { provider: 'imap', account: `imap:${state.imapUser}`, imap: { user: state.imapUser }, gmail: state.google }); }
    if (path === '/api/google/mail') return json(route, { messages: [{ id: 'm1', thread_id: 't1', from: 'School <office@school.example>', to: 'me@example.com', cc: '', subject: 'Permission slip', date: 'Mon', snippet: 'Please sign and return', attachments: [] }] });
    if (path === '/api/google/mail/threads/t1') return json(route, { messages: [{ id: 'm1', thread_id: 't1', from: 'School <office@school.example>', to: 'me@example.com', cc: '', subject: 'Permission slip', date: 'Mon', snippet: '', body: 'Please sign and return by Friday. <script>alert(1)</script>', attachments: [{ id: 'a1', filename: 'slip.pdf', mime: 'application/pdf', size: 10 }] }] });
    if (path === '/api/google/calendar') { const d = new Date(); d.setHours(10, 0, 0, 0); const iso = (x: Date) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}T${String(x.getHours()).padStart(2, '0')}:00:00`; const e = new Date(d); e.setHours(11); return json(route, { events: [{ id: 'e1', summary: 'Dentist', location: 'Clinic', start: { dateTime: iso(d) }, end: { dateTime: iso(e) }, attendees: [], link: '' }] }); }
    if (path === '/api/documents' && m === 'GET') return json(route, { documents: state.docs, total_bytes: 1000 });
    if (path === '/api/documents/upload') { const d = { id: 'd2', name: 'bank.csv', mime: 'text/csv', size: 10, source: 'upload', source_ref: '', pages: null, created: 'x' }; state.docs = [...state.docs, d]; return json(route, d); }
    if (path === '/api/documents/d1/inspect') return json(route, { pages: 2, page_sizes: [[612, 792], [612, 792]], scanned: false, text_preview: 'Permission Slip', fields: [{ name: 'student_name', type: 'text', value: null, required: true, readonly: false, fillable: true, page: 0, rects: [[72, 690, 272, 710]] }, { name: 'transport', type: 'radio', value: null, required: false, readonly: false, fillable: true, options: [{ value: 'bus', label: 'bus' }, { value: 'car', label: 'car' }], page: 0, rects: [[72, 570, 86, 584]] }] });
    if (/^\/api\/documents\/d1\/page\/\d+$/.test(path)) return route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==', 'base64') });
    if (path === '/api/documents/d1/fill') return json(route, { document: { id: 'd3', name: 'slip-filled.pdf', mime: 'application/pdf', size: 10, source: 'filled', source_ref: 'd1', pages: 2, created: 'x' }, report: { filled: ['student_name'], skipped: [] } });
    if (path === '/api/pdfjobs' && m === 'GET') return json(route, { jobs: [state.job] });
    if (path === '/api/pdfjobs/j1/values') { state.job = { ...state.job, status: 'preview', filled_doc: 'd3' }; return json(route, state.job); }
    if (path === '/api/pdfjobs/j1/reply') { state.job = { ...state.job, status: 'awaiting_review', review_id: 'r9' }; return json(route, state.job); }
    if (path === '/api/finance/summary') return state.finance ? json(route, state.finance) : json(route, { error: { code: 'NOT_FOUND', message: 'no transactions yet', hint: 'Import a bank statement CSV first', cid: 'x' } }, 404);
    if (path === '/api/finance/import') { state.finance = { currency: 'INR', other_currencies: {}, count: 15, income_cents: 18000000, spending_cents: 5761700, net_cents: 12238300, period: { from: '2026-06-01', to: '2026-08-15' }, by_category: [{ category: 'Health', cents: 4500000, pct: 78.1 }, { category: 'Groceries', cents: 780000, pct: 13.5 }], by_month: [{ month: '2026-06', income: 6000000, spending: 390000, net: 5610000 }], top_merchants: [{ merchant: 'TOWN HOSPITAL', cents: 4500000, n: 1 }], recurring: [{ merchant: 'NETFLIX COM', cents: 64900, count: 3, last: '2026-08-05', yearly_cents: 778800 }], anomalies: [], budgets: [{ category: 'Health', month: '2026-08', budget_cents: 2000000, spent_cents: 4500000, pct: 225, over: true }], uncategorised: 1 }; return json(route, { import_id: 1, added: 15, duplicates_skipped: 0, error_count: 1, errors: [{ line: 9, reason: 'unrecognised date', raw: 'x' }], assumptions: ['dates like 03/04/2026 are ambiguous; read as day/month/year'] }); }
    if (path === '/api/finance/transactions' && m === 'GET') return json(route, { transactions: [{ id: 1, date: '2026-08-15', description: 'TOWN HOSPITAL', merchant: 'TOWN HOSPITAL', cents: -4500000, currency: 'INR', category: 'Health' }, { id: 2, date: '2026-07-20', description: 'MYSTERY SHOP 5', merchant: 'MYSTERY SHOP', cents: -12000, currency: 'INR', category: '' }] });
    if (/^\/api\/finance\/transactions\/\d+\/category$/.test(path)) return json(route, { updated: 1, merchant: 'MYSTERY SHOP', remembered: true });
    if (path === '/api/finance/budgets') return json(route, { budgets: [] });
    if (path === '/api/inbox/counts') return json(route, { unread: state.inbox.filter((i) => !i.read).length, badge: state.inbox.filter((i) => !i.read).length });
    if (path === '/api/inbox' && m === 'GET') return json(route, { items: state.inbox, counts: { unread: state.inbox.filter((i) => !i.read).length, badge: state.inbox.filter((i) => !i.read).length, by_category: {} } });
    if (/^\/api\/inbox\/\d+\/(read|dismiss)$/.test(path)) { const id = Number(path.split('/')[3]); state.inbox = path.endsWith('dismiss') ? state.inbox.filter((i) => i.id !== id) : state.inbox.map((i) => (i.id === id ? { ...i, read: 1 } : i)); return json(route, { unread: state.inbox.filter((i) => !i.read).length, badge: 0 }); }
    if (path === '/api/inbox/read-all') { state.inbox = state.inbox.map((i) => ({ ...i, read: 1 })); return json(route, { unread: 0, badge: 0 }); }
    if (path === '/api/inbox/prefs' && m === 'GET') return json(route, { categories: { watch: { badge: true, toast: true, voice: false, digest: false, sinks: [] }, needs_you: { badge: true, toast: true, voice: false, digest: false, sinks: [] } }, quiet_start: '22:00', quiet_end: '07:00', quiet_enabled: true, labels: { watch: 'Page and price watches', needs_you: 'Things waiting for you (approvals, hand-offs)' } });
    if (path === '/api/inbox/prefs' && m === 'PUT') return json(route, { categories: {}, quiet_start: '22:00', quiet_end: '07:00', quiet_enabled: true, labels: {} });
    if (path === '/api/goals' && m === 'GET') return json(route, { goals: state.goals });
    if (path === '/api/goals' && m === 'POST') { const b = body as { title: string; milestones?: string[] }; const g = { id: 2, title: b.title, outcome: '', target_date: '', status: 'active', progress: 0, milestones: (b.milestones ?? []).map((t, i) => ({ id: 20 + i, title: t, due: '', status: 'open', overdue: false })), links: [], overdue: 0, days_left: null, next_milestone: null }; state.goals = [...state.goals, g]; return json(route, g); }
    if (/^\/api\/milestones\/\d+$/.test(path)) { state.goals = state.goals.map((g) => ({ ...g, milestones: g.milestones.map((x) => (x.id === Number(path.split('/')[3]) ? { ...x, status: (body as { done: boolean }).done ? 'done' : 'open' } : x)), progress: 0.5 })); return json(route, state.goals[0]); }
    if (/^\/api\/goals\/\d+\/milestones$/.test(path)) return json(route, state.goals[0]);
    if (path === '/api/watches' && m === 'GET') return json(route, { watches: state.watches });
    if (path === '/api/watches' && m === 'POST') { const b = body as { kind: string; params: Record<string, unknown> }; const w = { id: 5, name: `Price below ${b.params['threshold']}`, kind: b.kind, params: b.params, interval_min: 60, status: 'active', paused_reason: '', fail_count: 0, last_check: null, next_check: 'x', last_value: '', alerts: 0 }; state.watches = [...state.watches, w]; return json(route, w); }
    if (/^\/api\/watches\/\d+\/(check|pause|resume)$/.test(path)) return json(route, state.watches[0]);
    if (path === '/api/ideas' && m === 'GET') return json(route, { ideas: state.ideas });
    if (path === '/api/ideas/refresh') return json(route, { new: [] });
    if (/^\/api\/ideas\/\d+\/accept$/.test(path)) { state.ideas = []; return json(route, { id: 1, status: 'accepted', result: 'task #12' }); }
    if (/^\/api\/ideas\/\d+\/dismiss$/.test(path)) { state.ideas = []; return json(route, { id: 1, status: 'dismissed' }); }
    if (path === '/api/routines' && m === 'GET') return json(route, { routines: state.routines });
    if (path === '/api/routines/parse') { const r = { id: 3, name: 'Morning digest', status: 'draft', trigger: { type: 'daily', at: '08:00', weekdays: [0, 1, 2, 3, 4] }, steps: [], summary: 'Summarize unread mail and email it to me', risks: [{ tool: 'mail_search', risk: 'READ', asks_first: false }, { tool: 'mail_send', risk: 'WRITE_EXTERNAL', asks_first: true }], last_run: null, last_status: '', run_count: 0 }; state.routines = [...state.routines, r]; return json(route, r); }
    if (/^\/api\/routines\/\d+\/status$/.test(path)) { state.routines = state.routines.map((r) => ({ ...r, status: (body as { status: string }).status })); return json(route, state.routines[0]); }
    if (/^\/api\/routines\/\d+\/run$/.test(path)) return json(route, { run_id: 1, status: 'awaiting_review', log: [] });
    if (/^\/api\/routines\/\d+\/runs$/.test(path)) return json(route, { runs: [{ id: 1, ts: '2026-09-26T08:00:00Z', status: 'awaiting_review', log: [{ step: 1, tool: 'mail_search', status: 'ok', detail: '', review_id: null }, { step: 2, tool: 'mail_send', status: 'review', detail: 'external write always reviewed', review_id: 'r1' }] }] });
    if (/^\/api\/chat\/sessions\/[^/]+\/attachments$/.test(path) && m === 'GET') return json(route, { attachments: files });
    if (/^\/api\/chat\/sessions\/[^/]+\/attachments$/.test(path) && m === 'POST') {
      const name = /filename="([^"]+)"/.exec(route.request().postData() ?? '')?.[1] ?? 'file.txt';
      const a = { id: `a${files.length + 1}`, name, size: 2048, pages: null, chunks: 3, created: 'x', duplicate: false };
      files.push(a);
      return json(route, a);
    }
    if (/^\/api\/chat\/sessions\/[^/]+\/attachments\/[^/]+$/.test(path) && m === 'DELETE') {
      files.splice(0, files.length, ...files.filter((f) => !path.endsWith(`/${f.id}`)));
      return route.fulfill({ status: 204 });
    }
    return json(route, { detail: `unmocked ${m} ${path}` }, 404);
  });
  return state;
}

export const test = base.extend<{ api: Awaited<ReturnType<typeof mockApi>> }>({
  api: async ({ page }, use) => { await use(await mockApi(page)); },
});
