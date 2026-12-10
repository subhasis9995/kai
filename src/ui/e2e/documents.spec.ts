import { expect, test, mockApi } from './fixtures';

test.describe('documents and finance', () => {
  test('viewer shows the page, highlights fields and fills a copy through the typed form', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/documents');
    await page.getByRole('button', { name: /slip\.pdf/ }).first().click();
    await expect(page.getByRole('img', { name: /slip\.pdf, page 1/ })).toBeVisible();
    await expect(page.getByText('Page 1 of 2')).toBeVisible();
    await expect(page.locator('[data-field="student_name"]')).toBeVisible();
    await page.getByRole('button', { name: 'Next page' }).click();
    await expect(page.getByText('Page 2 of 2')).toBeVisible();
    const form = page.getByRole('complementary', { name: 'Form' });
    await expect(form.getByRole('button', { name: 'Fill a copy' })).toBeDisabled();
    await form.getByLabel(/student_name/).fill('Ada Lovelace');
    await form.getByLabel('bus').check();
    await form.getByRole('button', { name: 'Fill a copy' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/documents/d1/fill' && (p.body as { values: Record<string, unknown> }).values['student_name'] === 'Ada Lovelace')).toBe(true);
  });

  test('a PDF job walks from answers to a reply that waits for approval in Activity', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/documents');
    const job = page.getByLabel('PDF job');
    await expect(job.getByText('needs your answers')).toBeVisible();
    await job.getByLabel(/student_name/).fill('Ada');
    await job.getByRole('button', { name: 'Fill a copy' }).click();
    await expect(job.getByText('check the filled copy')).toBeVisible();
    await expect(job.getByRole('button', { name: 'Open filled copy' })).toBeVisible();
    await job.getByRole('button', { name: 'Prepare reply for approval' }).click();
    await expect(job.getByText('waiting for your approval')).toBeVisible();
    await expect(job.getByRole('link', { name: 'Review and approve it' })).toBeVisible();
    expect(api.posts.some((p) => p.url === '/api/pdfjobs/j1/reply')).toBe(true);
  });

  test('Apps & Tools links to the Documents page', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/apps');
    await page.locator('a[href="/app/documents"]').first().click();
    await expect(page).toHaveURL(new RegExp('/app/documents'));
  });
});
