import { expect, test, mockApi } from './fixtures';

test.describe('browser agent UI', () => {
  test('a run that needs you shows the reason; Done resumes it', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/browser');
    await expect(page.getByRole('heading', { level: 1, name: 'Browser' })).toBeVisible();
    await page.getByRole('button', { name: /^Runs/ }).click();   // runs live in a drawer (PRF-14)
    await expect(page.getByText('please solve the captcha').first()).toBeVisible();
    await page.getByRole('button', { name: 'Done' }).click();
    await expect(page.getByText('Continued and finished.')).toBeVisible();
    expect(api.posts.some((p) => p.url === '/api/browser/runs/r1/resume')).toBe(true);
  });

  test('take control forwards clicks and keys to the page in native coordinates, then gives control back', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/browser?session=s1');
    const view = page.getByRole('img', { name: /Live view/ });
    await expect(view).toBeVisible();
    await page.getByRole('button', { name: 'Take control' }).click();
    await expect(page.getByRole('button', { name: /Give control back/ })).toBeVisible();
    const box = (await view.boundingBox())!;
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await expect.poll(() => api.posts.filter((p) => p.url === '/api/browser/sessions/s1/input').length).toBeGreaterThan(0);
    const click = api.posts.find((p) => p.url === '/api/browser/sessions/s1/input' && (p.body as { kind: string }).kind === 'click')!;
    expect(Math.abs((click.body as { x: number }).x - 640)).toBeLessThan(3);
    expect(Math.abs((click.body as { y: number }).y - 400)).toBeLessThan(3);
    await page.getByRole('application', { name: 'Browser view' }).focus();
    await page.keyboard.type('hi');
    await expect.poll(() => api.posts.filter((p) => p.url === '/api/browser/sessions/s1/input').length).toBeGreaterThan(2);
    await page.getByRole('button', { name: /Give control back/ }).click();
    await expect(page.getByRole('button', { name: 'Take control' })).toBeVisible();
  });

  test('a goal typed on the Browser page continues in chat as a /browse request', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/browser');
    await page.getByLabel('What should the agent do?').fill('open example.com');
    await page.getByRole('button', { name: 'Continue in chat' }).click();
    await expect(page).toHaveURL(new RegExp('/app/chat'));
    await expect(page.getByLabel('Message')).toHaveValue('/browse open example.com');
  });

  test('Apps & Tools links to the Browser page', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/apps');
    await page.locator('a[href="/app/browser"]').first().click();
    await expect(page).toHaveURL(new RegExp('/app/browser'));
  });
});
