import { expect, test, message, mockApi, card } from './fixtures';

test.describe('shell and navigation', () => {
  test('sidebar navigates between every section without a page reload', async ({ page, api }) => {
    void api;
    await page.goto('/app/');
    await expect(page).toHaveURL(/\/app\/today$/);
    await page.evaluate(() => ((window as unknown as { __kept: boolean }).__kept = true));
    for (const [name, path] of [['Archive', 'archive'], ['Activity', 'activity'], ['Settings', 'settings'], ['Threads', 'threads'], ['Study', 'study'], ['Mail', 'mail'], ['Apps & Tools', 'apps'], ['Chat', 'chat'], ['Today', 'today']] as const) {
      await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name, exact: true }).click();
      await expect(page).toHaveURL(new RegExp(`/app/${path}`));
      await expect(page.locator('main')).toBeVisible();
    }
    expect(await page.evaluate(() => (window as unknown as { __kept?: boolean }).__kept)).toBe(true); // same document: no reload, no flicker
    await expect(page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Today' })).toHaveAttribute('aria-current', 'page');
  });

  test('keyboard shortcuts: g c opens chat, Ctrl+K opens search palette', async ({ page, api }) => {
    void api;
    await page.goto('/app/today');
    await page.keyboard.press('g');
    await page.keyboard.press('c');
    await expect(page).toHaveURL(/\/app\/chat$/);
    await page.keyboard.press('Control+k');
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.getByRole('combobox', { name: /Search pages, cards/ }).fill('parliament');
    await expect(page.getByRole('button', { name: /Parliament passes bill/ })).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toBeHidden();
  });

  test('token meter is always visible in the sidebar', async ({ page, api }) => {
    void api;
    await page.goto('/app/today');
    await expect(page.getByText('Claude today')).toBeVisible();
    await expect(page.getByText(/1,200 \(no cap\) tokens/)).toBeVisible();
  });
});

test.describe('today and cards', () => {
  test('cards render with sources; starring calls the API', async ({ page, api }) => {
    await page.goto('/app/today');
    await expect(page.getByRole('region', { name: 'News' }).getByLabel('Parliament passes bill', { exact: true })).toBeVisible();
    await expect(page.getByRole('link', { name: 'Source 1: Parliament passes bill' })).toHaveAttribute('href', 'https://a.example');
    await page.getByRole('button', { name: 'Star Parliament passes bill' }).click();
    await expect.poll(() => api.posts.some((p) => /cards\/1\/star$/.test(p.url))).toBe(true);
  });

  test('one News card: the top bar picks the section, the bottom arrows turn its stories and run on into the next section', async ({ page }) => {
    const src = (n: number, t = 'Story') => ({ n, title: `${t} ${n}`, url: `https://${t}${n}.example`, source: 'The Hindu', summary: `${t} text ${n}`, image: '' });
    await mockApi(page, { cards: [card({ sources: [src(1), src(2)] }), card({ id: 2, uid: 'u2', category: 'tech', title: 'Tech', sources: [src(1, 'Chip'), src(2, 'Chip')] })] });
    await page.goto('/app/today');
    const news = page.getByRole('region', { name: 'News' });
    await expect(news.getByRole('tab', { name: /India/ })).toHaveAttribute('aria-selected', 'true');
    await expect(news.getByText('India · 1 / 2')).toBeVisible();
    await expect(news.getByRole('link', { name: 'Source 1: Story 1' })).toHaveAttribute('href', 'https://Story1.example');
    await news.getByRole('button', { name: 'Next in India' }).click();
    await expect(news.getByText('Story text 2')).toBeVisible();
    await news.getByRole('button', { name: 'Next section: Tech' }).click();
    await expect(news.getByRole('tab', { name: /Tech/ })).toHaveAttribute('aria-selected', 'true');
    await expect(news.getByText('Chip text 1')).toBeVisible();
    await news.getByRole('tab', { name: /India/ }).click();
    await expect(news.getByText('India · 2 / 2')).toBeVisible();          // each section remembers its page
    await news.getByRole('button', { name: 'Brief' }).click();
    await expect(news.getByText('Point one')).toBeVisible();
  });

  test('empty day shows guidance', async ({ page }) => {
    await mockApi(page, { cards: [] });
    await page.goto('/app/today');
    await expect(page.getByText(/Press "Refresh brief"/)).toBeVisible();
  });
});

test.describe('chat', () => {
  test('sending a message streams a reply with a tier badge; the chat page keeps its URL', async ({ page, api }) => {
    await page.goto('/app/chat');
    const dock = page.getByRole('region', { name: 'Chat' });
    await dock.getByLabel('Message').fill('what is the capital of Japan?');
    await dock.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(dock.getByText('Tokyo is the capital.')).toBeVisible();
    await expect(dock.getByText('web', { exact: true })).toBeVisible();
    expect(api.posts.some((p) => /messages$/.test(p.url) && (p.body as { client_id: string }).client_id.length > 8)).toBe(true);
  });

  test('voice: mic records with a fake device, transcript fills the composer and is sent on request', async ({ page, api }) => {
    await page.goto('/app/chat');
    const dock = page.getByRole('region', { name: 'Chat' });
    await dock.getByRole('button', { name: 'Talk to Kai' }).click();
    await expect(dock.getByRole('button', { name: 'Stop recording' })).toBeVisible();
    await page.waitForTimeout(800);
    await dock.getByRole('button', { name: 'Stop recording' }).click();
    await expect(dock.getByLabel('Message')).toHaveValue('what is the capital of Japan'); // the transcript lands in the composer; the person sends it
    await dock.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(dock.getByText('Tokyo is the capital.')).toBeVisible({ timeout: 10_000 });
    expect(api.posts.some((p) => p.url === '/api/voice/stt')).toBe(true);
    expect(api.posts.some((p) => /messages$/.test(p.url) && (p.body as { text: string }).text === 'what is the capital of Japan')).toBe(true);
  });

  test('clicking a task card opens the log in the right-hand panel and does not navigate', async ({ page }) => {
    await mockApi(page, { messages: [message({ id: 5, kind: 'task', content: 'x', task_id: 7 })] });
    await page.goto('/app/chat/s1');
    await page.getByTestId('task-card-7').getByRole('button', { name: 'Task #7' }).click();
    const panel = page.getByRole('complementary', { name: 'Task 7' });
    await expect(panel).toBeVisible();
    await expect(panel.getByText('Write file')).toBeVisible();
    await expect(panel.getByText('plan it').first()).toBeVisible();
    await expect(page).toHaveURL(/\/app\/chat\/s1$/);
    await panel.getByRole('tab', { name: /Files/ }).click();
    await panel.getByRole('button', { name: 'hello.py' }).click();
    await expect(panel.getByText('print("hi")')).toBeVisible();
    await panel.getByRole('button', { name: 'Close task panel' }).click();
    await expect(panel).toBeHidden();
  });
});

test.describe('memory, usage, settings', () => {
  test('editing a memory saves through the dialog', async ({ page, api }) => {
    await page.goto('/app/settings/brain');
    await page.getByRole('tab', { name: 'Memories' }).click();
    await page.getByRole('button', { name: 'Edit' }).click();
    await page.getByLabel('Memory text').fill('User likes masala chai');
    await page.getByRole('dialog').getByRole('button', { name: 'Save' }).click();
    await expect.poll(() => api.posts.some((p) => /memory\/1$/.test(p.url))).toBe(true);
  });

  test('forgetting a memory needs an explicit confirmation dialog', async ({ page, api }) => {
    await page.goto('/app/settings/brain');
    await page.getByRole('tab', { name: 'Memories' }).click();
    await page.getByRole('button', { name: 'Forget' }).click();
    await expect(page.getByRole('dialog', { name: 'Forget this for good?' })).toBeVisible();
    expect(api.posts.some((p) => /memory\/1/.test(p.url) && p.url.includes('DELETE'))).toBe(false);
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
    await expect(page.getByRole('dialog')).toBeHidden();
  });

  test('usage caps can be saved', async ({ page, api }) => {
    await page.goto('/app/activity?tab=usage');
    await page.getByLabel('Daily').fill('5000');
    await page.getByLabel('Monthly').fill('100000');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect.poll(() => api.posts.find((p) => p.url === '/api/usage/budget')?.body).toEqual({ daily: 5000, monthly: 100000 });
  });

  test('profile validation errors from the server are shown inline', async ({ page }) => {
    await mockApi(page, { profileError: true });
    await page.goto('/app/settings/profile');
    await page.getByLabel('Briefing time (24h)').fill('7am');
    await page.getByRole('button', { name: 'Save profile' }).click();
    await expect(page.getByRole('alert')).toContainText('brief_time must be HH:MM');
  });
});

test.describe('resilience', () => {
  test('a failing API shows an error state with retry instead of a blank page', async ({ page }) => {
    await mockApi(page);
    await page.route('**/api/cards*', (r) => r.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ error: { code: 'INTERNAL', message: 'Something went wrong.', hint: 'See logs', cid: 'req-9' } }) }));
    await page.goto('/app/today');
    await expect(page.getByRole('alert')).toContainText('Something went wrong.');
    await expect(page.getByRole('button', { name: 'Try again' })).toBeVisible();
  });

  test('unknown client routes fall back to the app (SPA), not a 404', async ({ page, api }) => {
    void api;
    const res = await page.goto('/app/chat/does-not-exist');
    expect(res?.status()).toBe(200);
    await expect(page.getByRole('navigation', { name: 'Main' })).toBeVisible();
  });
});
