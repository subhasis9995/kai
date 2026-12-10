import { expect, test } from './fixtures';

test.describe('P41 Extensibility (MCP & Skills Registry)', () => {
  test('Skills Registry: lists versioned skills, test-runs in sandbox, and views history diff', async ({ page, api }) => {
    void api;
    await page.goto('/app/settings/brain');
    await page.getByRole('tab', { name: 'Skills' }).click();

    // 1. Skill list displays provenance and version
    await expect(page.getByText('python-tdd')).toBeVisible();
    await expect(page.getByText('v2')).toBeVisible();
    await expect(page.getByText(/Created by agent/i)).toBeVisible();

    // 2. Test-run button
    await page.getByRole('button', { name: 'Test-run' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await expect(page.getByText(/Ran in AppContainer Sandbox/i)).toBeVisible();
    await page.getByRole('button', { name: 'Dismiss' }).click();
    await expect(page.getByRole('dialog')).not.toBeVisible();

    // 3. History & Diff
    await page.getByRole('button', { name: 'History & Diff' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await expect(page.getByText('Version History: python-tdd')).toBeVisible();
    await expect(page.getByText('current', { exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Diff vs Current' })).toBeVisible();
    await page.getByLabel('Close').click();
    await expect(page.getByRole('dialog')).not.toBeVisible();
  });

  test('MCP Settings: external server management and loopback token controls', async ({ page, api }) => {
    void api;
    await page.goto('/app/settings/connections');
    await page.getByRole('button', { name: /^Tools \(MCP\)/ }).click();

    // 1. External servers list
    await expect(page.getByRole('heading', { name: 'External MCP Servers' })).toBeVisible();
    await expect(page.getByText('GitHub Tools')).toBeVisible();
    await expect(page.getByText('connected', { exact: true })).toBeVisible();
    await expect(page.getByText('mcp_github_create_issue')).toBeVisible();

    // 2. Kai Loopback Server
    await expect(page.getByRole('heading', { name: 'Kai MCP Server' })).toBeVisible();
    await expect(page.getByText('http://127.0.0.1:8787/api/mcp')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Copy', exact: true })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Regenerate' })).toBeVisible();

    // Click Regenerate
    await page.getByRole('button', { name: 'Regenerate' }).click();
    await expect(page.getByText('New token generated')).toBeVisible();

    // 3. Add Server Modal
    await page.getByRole('button', { name: 'Add Server' }).click();
    await expect(page.getByRole('dialog')).toBeVisible();
    await page.getByPlaceholder('e.g. GitHub Tools').fill('Slack MCP');
    await page.getByPlaceholder('e.g. npx -y @modelcontextprotocol/server-github').fill('python -m slack_mcp');
    await page.getByRole('button', { name: 'Test Connection' }).click();
    await expect(page.getByText(/Discovered 1 tool/i)).toBeVisible();
    await page.getByRole('button', { name: 'Add Server', exact: true }).click();
    await expect(page.getByRole('dialog')).not.toBeVisible();
  });
});
