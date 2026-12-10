import { expect, mockApi, test } from './fixtures';
import type { Page, Route } from '@playwright/test';

const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

const lessonRow = (id: string, title: string, status: string, over: Record<string, unknown> = {}) => ({ id, module: 'm1', idx: 0, title, goal: `goal of ${title}`, status, words: 200, time_min: 8, general: 0, version: 1, error: null, done: false, ...over });
const sections = (title: string) => [
  { id: 'why', title: 'Why it matters', blocks: [{ type: 'callout', tone: 'tip', text: `${title} is the road between containers.` }] },
  { id: 'how', title: 'How it works', blocks: [{ type: 'diagram', mermaid: 'flowchart LR\n  A[Web] --> B[Bridge]\n  B --> C[Database]', alt: 'Web and database joined by a bridge' }, { type: 'code', lang: 'python', filename: 'demo.py', text: "print('hi')", output: 'hi', checked: 'ran' }] },
  { id: 'try', title: 'Try it', blocks: [{ type: 'exercise', prompt: 'List the networks.', hint: 'docker network ls', solution: 'Run docker network ls.' }] },
];

/** A course that is still being written: lesson 1 ready, lesson 2 writing, lesson 3 queued. Calling `finish()` makes lesson 2 ready, as the poll would show. */
async function mockStudy(page: Page) {
  const st = { lesson2: 'writing', progress: {} as Record<string, unknown>, posts: [] as { url: string; body: unknown }[], focus: [] as unknown[] };
  const course = () => ({
    id: 'c1', session: 's1', topic: 'docker', subject: 'Docker networking', title: 'Docker Networking from Scratch', mode: 'technical', level: 'beginner', lang: 'en', status: st.lesson2 === 'ready' ? 'done' : 'writing',
    step: st.lesson2 === 'ready' ? 'Done' : 'Writing lesson 2 of 3: Bridge networks', summary: 'How containers talk.', objectives: ['Explain bridges'], est_cost: 1, cost: 0.2, budget: 3, partial: 0, error: null, flags: {},
    created: '2026-10-09T10:00:00+00:00', updated: '2026-10-09T10:00:00+00:00', finished: null, lesson_count: 3, ready_count: st.lesson2 === 'ready' ? 3 : 1, done_count: 0, progress: 0.4,
    modules: [{ id: 'm1', idx: 0, title: 'Basics', summary: '', status: 'writing', lessons: [lessonRow('l1', 'What is a container network', 'ready'), lessonRow('l2', 'Bridge networks', st.lesson2, { idx: 1 }), lessonRow('l3', 'Publishing ports', 'todo', { idx: 2 })] }],
    sources: [{ id: 's1', url: 'https://docs.example.com/net', title: 'Docker networking overview', trust: 'official', fetched: 'x' }], events: [],
  });
  await page.route('**/api/study/**', async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    let body: unknown = null;
    try { body = req.postDataJSON(); } catch { /* none */ }
    if (req.method() !== 'GET') st.posts.push({ url: path, body });
    if (path === '/api/study/courses' && req.method() === 'GET') return json(route, { courses: [course()] });
    if (path === '/api/study/cards/due') return json(route, { count: 0, cards: [] });
    if (path === '/api/study/courses/c1') return json(route, course());
    if (path === '/api/study/courses/c1/progress') return json(route, { progress: st.progress });
    if (path === '/api/study/courses/c1/weak') return json(route, { lessons: [] });
    if (path === '/api/study/courses/c1/session') return json(route, { session: 's1' });
    if (path.startsWith('/api/study/focus/')) { st.focus.push(body); return route.fulfill({ status: req.method() === 'DELETE' ? 204 : 200, contentType: 'application/json', body: req.method() === 'DELETE' ? '' : '{}' }); }
    if (path === '/api/study/courses/c1/priority') return json(route, { ok: true });
    if (path.startsWith('/api/study/courses/c1/lessons/')) {
      const id = path.split('/').pop()!;
      const title = id === 'l1' ? 'What is a container network' : 'Bridge networks';
      return json(route, { ...lessonRow(id, title, id === 'l1' ? 'ready' : st.lesson2), course: 'c1', sections: sections(title), variants: {} });
    }
    return json(route, { detail: `no study mock for ${path}` }, 404);
  });
  return st;
}

test.describe('study', () => {
  test('the course appears in the library, opens, and reads one section at a time with a diagram, code and an exercise', async ({ page, api }) => {
    void api;
    await mockStudy(page);
    await page.goto('/app/study');
    await expect(page.getByRole('heading', { level: 1, name: 'Study' })).toBeVisible();
    await expect(page.getByLabel('Course Docker Networking from Scratch')).toBeVisible();
    await page.getByRole('link', { name: /start reading/i }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'What is a container network' })).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Why it matters' })).toBeVisible();
    await page.getByRole('button', { name: /^next/i }).click();
    await expect(page.getByRole('heading', { name: 'How it works' })).toBeVisible();
    await expect(page.getByTestId('diagram').locator('svg.flowchart')).toBeVisible();          // Mermaid drew it
    await expect(page.getByText('ran OK')).toBeVisible();
    await page.keyboard.press('ArrowRight');
    await expect(page.getByRole('heading', { name: 'Try it' })).toBeVisible();
    await page.getByRole('button', { name: /show hint/i }).click();
    await expect(page.getByText('docker network ls', { exact: true })).toBeVisible();
  });

  test('a lesson that is still being written shows a waiting state, then reads once it is ready', async ({ page, api }) => {
    void api;
    const st = await mockStudy(page);
    await page.goto('/app/study/c1?lesson=l2');
    await expect(page.getByText('Writing this lesson now…')).toBeVisible();
    await expect(page.getByTestId('writing-banner')).toBeVisible();
    st.lesson2 = 'ready';
    await expect(page.getByRole('heading', { name: 'Why it matters' })).toBeVisible({ timeout: 15_000 });      // the 2.5 s poll picks it up
    await expect(page.getByTestId('writing-banner')).toBeHidden();
  });

  test('opening a lesson that is not written yet asks for it to be written next', async ({ page, api }) => {
    void api;
    const st = await mockStudy(page);
    await page.goto('/app/study/c1?lesson=l3');
    await expect.poll(() => st.posts.some((p) => p.url === '/api/study/courses/c1/priority' && (p.body as { lesson: string }).lesson === 'l3')).toBe(true);
    await expect(page.getByText('This lesson is next in line.')).toBeVisible();
  });

  test('the chat tells the server which lesson and section is open, and clears it when you leave', async ({ page, api }) => {
    void api;
    const st = await mockStudy(page);
    await page.setViewportSize({ width: 1700, height: 900 });
    await page.goto('/app/study/c1?lesson=l1');
    await page.getByRole('button', { name: /^Chat/ }).click();
    await expect(page.getByRole('complementary', { name: 'Ask about this lesson' })).toBeVisible();
    await expect(page.getByTestId('focus-chip')).toContainText('Lesson 1 of 3');
    await page.getByRole('button', { name: /^next/i }).click();
    await expect.poll(() => st.focus.some((f) => (f as { section?: string } | null)?.section === 'how')).toBe(true);
    await page.getByRole('link', { name: 'Study', exact: true }).first().click();
    await expect(page).toHaveURL(/\/app\/study$/);
  });

  test('the study screens have no accessibility violations', async ({ page, api }) => {
    void api;
    await mockStudy(page);
    const { default: AxeBuilder } = await import('@axe-core/playwright');
    await page.goto('/app/study');
    await expect(page.getByLabel('Course Docker Networking from Scratch')).toBeVisible();
    expect((await new AxeBuilder({ page }).disableRules(['color-contrast']).analyze()).violations).toEqual([]);
    await page.goto('/app/study/c1?lesson=l1');
    await expect(page.getByRole('heading', { level: 1, name: 'What is a container network' })).toBeVisible();
    expect((await new AxeBuilder({ page }).disableRules(['color-contrast']).analyze()).violations).toEqual([]);
  });

  test('moving to the next section is fast (under 100 ms to paint)', async ({ page, api }) => {
    void api;
    await mockStudy(page);
    await page.goto('/app/study/c1?lesson=l1');
    await page.getByRole('button', { name: /^next/i }).click();
    await expect(page.getByRole('heading', { name: 'How it works' })).toBeVisible();
    await expect(page.getByTestId('diagram').locator('svg.flowchart')).toBeVisible();
    const ms = await page.evaluate(async () => {
      const next = [...document.querySelectorAll('button')].find((b) => /^next/i.test(b.textContent ?? ''))!;
      const t0 = performance.now();
      next.click();
      await new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => r())));
      return performance.now() - t0;
    });
    await expect(page.getByRole('heading', { name: 'Try it' })).toBeVisible();
    expect(ms).toBeLessThan(100);
  });

  test('on a phone the lessons, the reading and the chat are three tabs', async ({ page, api }) => {
    void api;
    await mockStudy(page);
    await page.setViewportSize({ width: 390, height: 800 });
    await page.goto('/app/study/c1?lesson=l1');
    await expect(page.getByRole('tab', { name: /read/i })).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByRole('heading', { level: 1, name: 'What is a container network' })).toBeVisible();
    await page.getByRole('tab', { name: /lessons/i }).click();
    await expect(page.getByRole('navigation', { name: 'Lessons' })).toBeVisible();
    await page.getByRole('tab', { name: /ask/i }).click();
    await expect(page.getByRole('complementary', { name: 'Ask about this lesson' })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  });
});

void mockApi;
