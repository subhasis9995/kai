import { test, expect } from './fixtures';

test.describe('files in chat', () => {
  test('attach a file: chip appears, can be removed, and the composer stays fully visible', async ({ page, api }) => {
    void api;
    await page.setViewportSize({ width: 900, height: 600 });
    await page.goto('/app/chat/s1');
    const box = page.getByLabel('Message');
    await expect(box).toBeVisible();
    await page.locator('input[type=file]').setInputFiles({ name: 'trip.txt', mimeType: 'text/plain', buffer: Buffer.from('The trip costs 450 rupees per child.') });
    const list = page.getByRole('list', { name: 'Attached files' });
    await expect(list.getByText('trip.txt')).toBeVisible();
    await expect(page.getByText('Ask about trip.txt')).toBeVisible();   // empty chat + file: file-specific starters
    await list.getByRole('button', { name: 'Remove trip.txt' }).click();
    await expect(list).toHaveCount(0);
    const b = await box.boundingBox();
    expect(b!.y + b!.height).toBeLessThanOrEqual(600);
  });

  test('an unsupported file is refused before upload with a clear message', async ({ page, api }) => {
    void api;
    await page.goto('/app/chat/s1');
    await page.locator('input[type=file]').setInputFiles({ name: 'virus.exe', mimeType: 'application/octet-stream', buffer: Buffer.from('MZ') });
    await expect(page.getByText(/not supported/i)).toBeVisible();
    await expect(page.getByRole('list', { name: 'Attached files' })).toHaveCount(0);
  });

  test('text is never clipped: long placeholder and multi-line input stay readable', async ({ page, api }) => {
    void api;
    await page.setViewportSize({ width: 800, height: 600 });
    await page.goto('/app/chat/s1');
    const box = page.getByLabel('Message');
    await box.fill('line one\nline two\nline three\nline four');
    const h = await box.evaluate((el) => (el as HTMLTextAreaElement).clientHeight);
    expect(h).toBeGreaterThan(80);           // grew instead of hiding text
    const over = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    expect(over).toBeLessThanOrEqual(0);
  });
});
