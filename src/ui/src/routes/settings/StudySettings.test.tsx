import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { StudySettings } from './StudySettings';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const settings = (over = {}) => ({ enabled: true, budget_usd: 3, confirm_usd: 1.5, max_lessons: 24, concurrency: 2, images: false, default_mode: '', default_level: '', image_backend: false,
  caps: { budget_usd: 20, max_lessons: 60, concurrency: 4 }, ...over });
const usage = { courses: [{ course: 'c1', title: 'Docker Networking from Scratch', calls: 14, tokens: 52000, cost_usd: 0.42 }], total_usd: 0.42 };

describe('StudySettings', () => {
  it('shows the limits and saves changes', async () => {
    const calls = mockFetch({ 'GET /api/study/settings': () => settings(), 'GET /api/study/usage': () => usage, 'PUT /api/study/settings': () => settings({ budget_usd: 5 }) });
    renderWithClient(<StudySettings />);
    const budget = await screen.findByLabelText(/spending limit per course/i);
    expect(budget).toHaveValue(3);
    fireEvent.change(budget, { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText(/default teaching style/i), { target: { value: 'technical' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toMatchObject({ budget_usd: 5, default_mode: 'technical', confirm_usd: 1.5, concurrency: 2 }));
  });

  it('refuses a number outside its cap and does not allow illustrations without an image model', async () => {
    mockFetch({ 'GET /api/study/settings': () => settings(), 'GET /api/study/usage': () => usage });
    renderWithClient(<StudySettings />);
    fireEvent.change(await screen.findByLabelText(/spending limit per course/i), { target: { value: '500' } });
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
    expect(screen.getByText(/outside its allowed range/i)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: /make illustrations/i })).toBeDisabled();
    expect(screen.getByText(/no image model is set up/i)).toBeInTheDocument();
  });

  it('lists what each course has cost', async () => {
    mockFetch({ 'GET /api/study/settings': () => settings({ image_backend: true, images: true }), 'GET /api/study/usage': () => usage });
    renderWithClient(<StudySettings />);
    expect(await screen.findByText('Docker Networking from Scratch')).toBeInTheDocument();
    expect(screen.getAllByText('$0.42')).toHaveLength(2);
    expect(screen.getByRole('switch', { name: /make illustrations/i })).not.toBeDisabled();
  });
});
