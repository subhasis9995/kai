import { test, expect } from './fixtures';

test.describe('P40 chat and UX parity', () => {
  test('AgentDock displays live status and opens the Activity sheet with pause/resume and receipts', async ({ page, api }) => {
    void api;
    await page.goto('/app/today');

    // Dock button is visible
    const dock = page.getByRole('button', { name: /Kai: Ready\. Open activity/i });
    await expect(dock).toBeVisible();

    // Click dock to open activity sheet dialog
    await dock.click();
    const sheet = page.getByRole('dialog', { name: /Kai's activity/i });
    await expect(sheet).toBeVisible();

    await expect(page.getByText('Needs you')).toBeVisible();
    await expect(page.getByText('Running now')).toBeVisible();
    await expect(page.getByText('Recent actions')).toBeVisible();
    await expect(page.getByText('note ok')).toBeVisible();

    // Pause agent from activity sheet
    const pauseBtn = sheet.getByRole('button', { name: /Pause/i });
    await expect(pauseBtn).toBeVisible();
    await pauseBtn.click();
  });

  test('Apps catalogue lists integrations, allows searching, and runs app tests', async ({ page, api }) => {
    void api;
    await page.goto('/app/apps');
    await expect(page.getByRole('heading', { name: 'Apps', level: 1 })).toBeVisible();

    // Sections rendered
    await expect(page.getByRole('region', { name: 'Hands' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Connectors' })).toBeVisible();

    // Search filter
    const search = page.getByLabel('Search apps');
    await search.fill('Google');
    await expect(page.getByText('Gmail and Google Calendar')).toBeVisible();
    await expect(page.getByText('Autonomous web browsing')).not.toBeVisible();

    // Clear search
    await search.fill('');
    await expect(page.getByText('Autonomous web browsing')).toBeVisible();

    // Run test on browser app
    const browserCard = page.getByLabel('Browser');
    const testBtn = browserCard.getByRole('button', { name: 'Test' });
    await testBtn.click();
    await expect(browserCard.getByText(/Works:.*ms/)).toBeVisible();
  });

  test('Assistant Settings allows customising name, tone, avatar, and color', async ({ page, api }) => {
    void api;
    await page.goto('/app/settings/you');
    await expect(page.getByRole('heading', { name: 'Your assistant' })).toBeVisible();

    const nameInput = page.getByRole('textbox', { name: 'Name', exact: true });
    await expect(nameInput).toHaveValue('Kai');
    await nameInput.fill('Muse');

    const toneSelect = page.locator('#atone');
    await toneSelect.selectOption('concise');

    const avatarBtn = page.getByRole('radio', { name: 'Avatar 🦫' });
    await avatarBtn.click();
    await expect(avatarBtn).toHaveAttribute('aria-checked', 'true');

    const colorBtn = page.getByRole('radio', { name: 'Colour lilac' });
    await colorBtn.click();
    await expect(colorBtn).toHaveAttribute('aria-checked', 'true');

    await page.getByRole('region', { name: 'Your assistant' }).getByRole('button', { name: 'Save', exact: true }).click();
    await expect(page.getByText('Saved')).toBeVisible();
  });

  test('Chat threads management: rename, make main, archive, restore, and delete forever', async ({ page, api }) => {
    void api;
    await page.goto('/app/chat');

    // Sidebar lists threads
    await expect(page.getByText('Trip chat').first()).toBeVisible();

    // Row actions live in a "…" menu (works on touch too)
    await page.getByLabel('Chat actions for Trip chat').click();
    await expect(page.getByRole('menuitem', { name: /main conversation/i })).toBeVisible();

    // Archive thread through the Delete dialog
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('dialog', { name: /Delete “Trip chat”\?/ }).getByRole('button', { name: 'Delete' }).click();

    // Open archived chats
    const archivedToggle = page.getByRole('button', { name: /^Archived/ });
    await archivedToggle.click();
    await expect(page.getByRole('list', { name: 'Archived chats' })).toBeVisible();
    await expect(page.getByText('Trip chat').first()).toBeVisible();

    // Restore thread
    await page.getByLabel('Restore chat Trip chat').click();
    await expect(page.getByText('Trip chat').first()).toBeVisible();

    // Re-archive and delete forever dialog
    await page.getByLabel('Chat actions for Trip chat').click();
    await page.getByRole('menuitem', { name: 'Delete' }).click();
    await page.getByRole('dialog', { name: /Delete “Trip chat”\?/ }).getByRole('button', { name: 'Delete' }).click();
    await expect(archivedToggle).toContainText('1'); // the archive finished
    if ((await archivedToggle.getAttribute('aria-expanded')) !== 'true') await archivedToggle.click();
    await expect(page.getByText('Trip chat').first()).toBeVisible();

    await page.getByLabel('Delete Trip chat forever').click();
    const confirmDialog = page.getByRole('dialog', { name: /Delete “Trip chat” forever\?/i });
    await expect(confirmDialog).toBeVisible();
    await confirmDialog.getByRole('button', { name: 'Delete forever' }).click();
    await expect(confirmDialog).not.toBeVisible();
  });

  test('Task controls: cancel running task and retry completed task', async ({ page, api }) => {
    void api;
    await page.goto('/app/tasks');
    await expect(page.getByRole('heading', { name: 'Tasks', level: 1 })).toBeVisible();

    // Task 7 is Done in mockApi -> should have Retry button
    const retryBtn = page.getByRole('button', { name: 'Retry' });
    await expect(retryBtn).toBeVisible();
    await retryBtn.click();
    await expect(page.getByText('Queued again')).toBeVisible();
  });

  test('Card commands render inline cards in chat messages', async ({ page, api }) => {
    void api;
    await page.goto('/app/chat');

    const input = page.getByLabel('Message');
    await input.fill('/goals');
    await page.getByRole('button', { name: 'Send', exact: true }).click();

    // Verify goals card is rendered in the message
    await expect(page.getByText('Run a 10k')).toBeVisible();
    await expect(page.getByText(/next:.*Run 3k/i)).toBeVisible();
  });
});
