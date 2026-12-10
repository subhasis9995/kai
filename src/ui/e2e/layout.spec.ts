import { test, expect } from './fixtures';

const PAGES = ['/app/today', '/app/chat', '/app/tasks', '/app/activity', '/app/apps'];

test.describe('fixed app shell', () => {
  for (const size of [{ width: 1280, height: 720 }, { width: 800, height: 600 }, { width: 390, height: 780 }]) {
    for (const path of PAGES) {
      test(`the page itself never scrolls: ${path} at ${size.width}x${size.height}`, async ({ page, api }) => {
        void api;
        await page.setViewportSize(size);
        await page.goto(path);
        await page.waitForLoadState('networkidle');
        const over = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
        expect(over).toBeLessThanOrEqual(0);
      });
    }
  }

  test('the composer stays on screen in Chat', async ({ page, api }) => {
    void api;
    await page.setViewportSize({ width: 1024, height: 640 });
    await page.goto('/app/chat');
    const box = await page.getByLabel('Message').boundingBox();
    expect(box!.y + box!.height).toBeLessThanOrEqual(640);
  });
});
