import { expect, test, mockApi } from './fixtures';

test.describe('computer UI', () => {
  test('shows the isolation badge, lists files and edits + saves one', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/computer');
    await expect(page.getByRole('heading', { level: 1, name: 'Computer' })).toBeVisible();
    await expect(page.getByText('kernel-isolated · no network')).toBeVisible();
    await page.getByRole('button', { name: 'today.md', exact: true }).click();
    const editor = page.getByLabel('File contents');
    await expect(editor).toHaveValue('# Today');
    await editor.fill('# Today\n- item');
    await page.getByRole('button', { name: 'Save' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/computer/file' && (p.body as { content: string }).content.includes('- item'))).toBe(true);
  });

  test('terminal runs a command and prints the result', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/computer');
    await page.getByRole('tab', { name: 'Terminal' }).click();
    await page.getByRole('textbox', { name: 'Command' }).fill('python a.py');
    await page.getByRole('button', { name: 'Run' }).click();
    await expect(page.getByLabel('Terminal output')).toContainText('42');
    await expect(page.getByLabel('Terminal output')).toContainText('appcontainer');
  });

  test('commands tab shows saved receipts', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/computer');
    await page.getByRole('tab', { name: 'Commands' }).click();
    await expect(page.getByText('python a.py')).toBeVisible();
  });

  test('Apps & Tools links to the Computer page', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/apps');
    await page.locator('a[href="/app/computer"]').first().click();
    await expect(page).toHaveURL(new RegExp('/app/computer'));
  });
});
