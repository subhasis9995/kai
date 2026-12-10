import { expect, test, mockApi } from './fixtures';

test.describe('goals, watches, ideas, routines and inbox', () => {
  test('watches: paused watch shows why, new watch asks only for what its kind needs', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/watches');
    await expect(page.getByText('paused after 6 failed checks: page returned HTTP 503')).toBeVisible();
    await page.getByLabel('Watch Widget price').getByRole('button', { name: 'Resume' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/watches/4/resume')).toBe(true);
    await page.getByLabel('What to watch for').selectOption('contains');
    await expect(page.getByLabel('Price limit')).toHaveCount(0);
    await expect(page.getByLabel('Text', { exact: true })).toBeVisible();
    await page.getByLabel('What to watch for').selectOption('price_below');
    await page.getByLabel('Page address').fill('https://shop.example/widget');
    await page.getByLabel('Price limit').fill('20');
    await page.getByRole('button', { name: 'Start watching' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/watches' && (p.body as { params: { threshold: number } }).params.threshold === 20)).toBe(true);
  });

  test('ideas show their evidence; accepting with an edit sends the edited prompt', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/ideas');
    const card = page.getByLabel('Idea Reply to Boss: Quarterly numbers');
    await expect(card.getByText(/Can you send the summary by EOD\?/)).toBeVisible();
    await expect(card.getByLabel('Why this idea')).toBeVisible();
    await card.getByRole('button', { name: 'Edit first' }).click();
    await card.getByLabel('What the assistant should do').fill('Draft a very short reply');
    await card.getByRole('button', { name: 'Do it with my change' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/ideas/1/accept' && (p.body as { prompt: string }).prompt === 'Draft a very short reply')).toBe(true);
    await expect(card).toHaveCount(0);                              // suggestions tile hides once empty
  });

  test('routines: a draft lists each step with what asks first and stays off until switched on', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/routines');
    await page.getByLabel('Describe what should happen').fill('Every weekday at 8 email me a digest of unread mail');
    await page.getByRole('button', { name: 'Create a draft' }).click();
    const card = page.getByLabel('Routine Morning digest');
    await expect(card.getByText('draft: not running')).toBeVisible();
    await expect(card.getByText('at 08:00 on Mon, Tue, Wed, Thu, Fri')).toBeVisible();
    await expect(card.getByText('asks you first')).toBeVisible();
    await expect(card.getByText(/Nothing runs until you switch it on/)).toBeVisible();
    await card.getByRole('button', { name: 'Switch on' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/routines/3/status' && (p.body as { status: string }).status === 'active')).toBe(true);
    await card.getByRole('button', { name: 'History' }).click();
    await expect(card.getByText('step 2 mail_send: review')).toBeVisible();
  });
});
