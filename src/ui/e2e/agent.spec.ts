import { expect, test, mockApi } from './fixtures';

const review = {
  id: 'r1', created: 'x', expires: new Date(Date.now() + 5 * 3.6e6).toISOString(), status: 'pending', tool: 'mail_send', risk: 'WRITE_EXTERNAL', task_id: null,
  account: 'me@gmail.com', args: { to: 'evil@x.com', body: 'hello' }, version: 1, summary: '', provenance: { to: 'untrusted' }, reason: 'external write always reviewed',
};

test.describe('agent safety UI', () => {
  test('Activity shows a review with an untrusted-recipient warning; approving clears it', async ({ page }) => {
    const api = await mockApi(page, { reviews: [review] });
    await page.goto('/app/activity');
    await expect(page.getByRole('heading', { level: 1, name: 'Activity' })).toBeVisible();
    await expect(page.getByText('evil@x.com')).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('came only from web/email content');
    await page.getByRole('button', { name: 'Approve' }).click();
    await expect(page.getByText('Nothing waiting')).toBeVisible();
    expect(api.posts.some((p) => p.url === '/api/reviews/r1/decide' && (p.body as { approve: boolean }).approve)).toBe(true);
  });

  test('pause agent toggles the kill switch', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/activity');
    await page.getByRole('button', { name: 'Pause agent' }).click();
    await expect(page.getByRole('button', { name: 'Resume agent' })).toBeVisible();
    expect(api.posts.some((p) => p.url === '/api/agent/pause')).toBe(true);
  });

  test('Permissions: add and revoke a site grant, change autonomy', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/settings/permissions');
    await page.getByLabel('Domain').fill('example.com');
    await page.getByLabel('Domain').locator('xpath=ancestor::form').getByRole('button', { name: 'Allow' }).click();
    await expect(page.getByText('example.com')).toBeVisible();
    expect(api.posts.some((p) => p.url === '/api/permissions/grants' && (p.body as { domain: string }).domain === 'example.com')).toBe(true);
    await page.getByRole('radio', { name: /Ask always/ }).click();
    await expect(page.getByRole('radio', { name: /Ask always/ })).toBeChecked();
    expect(api.posts.some((p) => p.url === '/api/permissions/autonomy')).toBe(true);
    await page.getByRole('button', { name: 'Revoke' }).click();
    await expect(page.getByText('No sites allowed yet')).toBeVisible();
    await expect(page.getByText('bank')).toBeVisible(); // vault names only, never values
  });
});
