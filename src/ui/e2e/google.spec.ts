import { expect, test, mockApi } from './fixtures';

test.describe('connectors, mail and calendar', () => {
  test('Google wizard shows the setup steps and saves the client securely', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/settings/connectors');
    await expect(page.getByText('How to get your own Google sign-in')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Connect Google' })).toBeDisabled(); // needs a client first
    await page.getByLabel('Client ID').fill('1234-abc.apps.googleusercontent.com');
    await page.getByLabel('Client secret').fill('s3cret');
    await page.locator('form').first().getByRole('button', { name: 'Save' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/google/client')).toBe(true);
    await expect(page.getByRole('button', { name: 'Connect Google' })).toBeEnabled();
    await expect(page.getByLabel('Client secret')).toHaveValue('');   // the secret is not kept in the page
  });

  test('IMAP preset fills the servers and the password is cleared after saving', async ({ page }) => {
    const api = await mockApi(page);
    await page.goto('/app/mail');
    await page.getByRole('button', { name: 'Connect Mailbox' }).click();
    await page.getByRole('button', { name: 'Other Mailbox (IMAP)' }).click();
    await page.getByLabel('Mail Provider Preset').selectOption({ label: 'Fastmail' });
    await expect(page.getByLabel('IMAP Host')).toHaveValue('imap.fastmail.com');
    await page.getByLabel('Email Address').fill('me@fastmail.com');
    await page.getByLabel('App Password').fill('app-pass');
    await page.getByRole('button', { name: 'Save Mailbox' }).click();
    await expect.poll(() => api.posts.some((p) => p.url === '/api/mail/accounts/imap' && JSON.stringify(p.body).includes('me@fastmail.com'))).toBe(true);
    await expect(page.getByLabel('App Password')).toHaveCount(0); // dialog closes; the password is not kept
  });

  test('Mail: a mailbox that is not connected shows a call to action', async ({ page }) => {
    await mockApi(page);
    await page.goto('/app/mail');
    await expect(page.getByText('Connect a mailbox', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Connect Mailbox' })).toBeVisible();
  });

  test('Calendar shows this week events', async ({ page }) => {
    const api = await mockApi(page);
    api.google.connected = true;
    api.google.scopes = ['calendar.read', 'mail.read'];
    api.google.email = 'me@example.com';
    await page.goto('/app/calendar');
    await expect(page.getByText('Dentist')).toBeVisible();
    await expect(page.getByText('10:00–11:00')).toBeVisible();
    await page.getByRole('button', { name: 'Next week' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Calendar' })).toBeVisible();
  });
});
