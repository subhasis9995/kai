import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Files } from './Files';
import { Terminal } from './Terminal';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const entries = [
  { name: 'a.txt', path: 'a.txt', dir: false, size: 3, mtime: 1 },
  { name: 'b.txt', path: 'b.txt', dir: false, size: 3, mtime: 1 },
  { name: 'src', path: 'src', dir: true, size: 0, mtime: 1 },
];

describe('Files', () => {
  it('lists the workspace, shows usage, and opens a file into the editor', async () => {
    mockFetch({
      'GET /api/computer/files': () => ({ path: '', entries, used_bytes: 2048, quota_bytes: 1048576 }),
      'GET /api/computer/file': () => ({ path: 'a.txt', content: 'hello', truncated: false }),
    });
    renderWithClient(<Files />);
    await userEvent.click(await screen.findByRole('button', { name: 'a.txt' }));
    expect(await screen.findByDisplayValue('hello')).toBeInTheDocument();
    expect(screen.getByText(/2\.0 KB of 1\.0 MB/)).toBeInTheDocument();
  });

  it('a slow response for an earlier file never overwrites the file opened later', async () => {
    let releaseA: (v: unknown) => void = () => undefined;
    const slowA = new Promise((r) => (releaseA = r));
    mockFetch({
      'GET /api/computer/files': () => ({ path: '', entries, used_bytes: 0, quota_bytes: 1000 }),
      'GET /api/computer/file': async (url) => {
        if (url.includes('a.txt')) {
          await slowA;
          return { path: 'a.txt', content: 'CONTENT OF A', truncated: false };
        }
        return { path: 'b.txt', content: 'CONTENT OF B', truncated: false };
      },
    });
    renderWithClient(<Files />);
    await userEvent.click(await screen.findByRole('button', { name: 'a.txt' }));
    await userEvent.click(screen.getByRole('button', { name: 'b.txt' }));
    expect(await screen.findByDisplayValue('CONTENT OF B')).toBeInTheDocument();
    releaseA(null);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.getByLabelText('File contents')).toHaveValue('CONTENT OF B');
  });

  it('save is disabled until the text changes, then writes the new content', async () => {
    const calls = mockFetch({
      'GET /api/computer/files': () => ({ path: '', entries, used_bytes: 0, quota_bytes: 1000 }),
      'GET /api/computer/file': () => ({ path: 'a.txt', content: 'x', truncated: false }),
      'PUT /api/computer/file': () => ({ path: 'a.txt', size: 2 }),
    });
    renderWithClient(<Files />);
    await userEvent.click(await screen.findByRole('button', { name: 'a.txt' }));
    const save = await screen.findByRole('button', { name: 'Save' });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByLabelText('File contents'), 'y');
    expect(save).toBeEnabled();
    await userEvent.click(save);
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ path: 'a.txt', content: 'xy' }));
  });

  it('deleting asks for confirmation first', async () => {
    const calls = mockFetch({
      'GET /api/computer/files': () => ({ path: '', entries, used_bytes: 0, quota_bytes: 1000 }),
      'DELETE /api/computer/file': () => ({ deleted: 'b.txt', files: 1 }),
    });
    renderWithClient(<Files />);
    await userEvent.click(await screen.findByRole('button', { name: 'Delete b.txt' }));
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);
    await userEvent.click(await screen.findByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE' && c.url.includes('b.txt'))).toBe(true));
  });
});

describe('Terminal', () => {
  it('runs a command and shows stdout with the exit code and backend', async () => {
    mockFetch({ 'POST /api/computer/run': () => ({ exit_code: 0, ok: true, stdout: '42\n', stderr: '', timed_out: false, truncated: false, duration_ms: 12, backend: 'appcontainer' }) });
    renderWithClient(<Terminal />);
    await userEvent.type(screen.getByRole('textbox', { name: 'Command' }), 'python a.py{Enter}');
    expect(await screen.findByText(/\$ python a\.py/)).toBeInTheDocument();
    expect(screen.getByLabelText('Terminal output').textContent).toContain('[exit 0 · 12 ms · appcontainer]');
  });

  it('a rejected command is shown as an error message in the terminal', async () => {
    mockFetch({ 'POST /api/computer/run': () => new Response(JSON.stringify({ error: { code: 'VALIDATION', message: "'bash' is not allowed in the sandbox", hint: '' } }), { status: 400, headers: { 'Content-Type': 'application/json' } }) });
    renderWithClient(<Terminal />);
    await userEvent.type(screen.getByRole('textbox', { name: 'Command' }), 'bash -c ls{Enter}');
    expect(await screen.findByText(/is not allowed in the sandbox/)).toBeInTheDocument();
  });
});
