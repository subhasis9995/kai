import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ReadAloud } from './ReadAloud';
import { mockFetch, renderWithClient } from '@/test/utils';
import { useUi } from '@/store/ui';

vi.mock('@tanstack/react-router', () => ({ Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a> }));

const reads: { chunks: string[]; voice: string; rate?: number; deviceName?: string }[] = [];
vi.mock('./instructor', () => ({
  Instructor: class {
    isPaused = false;
    read = vi.fn(async (chunks: string[], voice: string, rate: number, ev: { deviceName?: string } = {}) => {
      reads.push({ chunks, voice, rate, ...(ev.deviceName ? { deviceName: ev.deviceName } : {}) });
      return true;
    });
    stop = vi.fn();
    pause = vi.fn();
    resume = vi.fn();
  },
}));

const narration = {
  lesson: 'l1',
  sections: [
    { id: 's1', title: 'One', chunks: ['Let’s begin with One.'], text: '' },
    { id: 's2', title: 'Two', chunks: ['Now, Two.'], text: '' },
  ],
};
beforeEach(() => {
  localStorage.clear();
  useUi.getState().setVoice({ id: 'device', gender: 'female', rate: 1 });
  reads.length = 0;
});
afterEach(() => vi.unstubAllGlobals());

const mount = (over: Partial<Parameters<typeof ReadAloud>[0]> = {}) => {
  const onSection = vi.fn();
  mockFetch({ 'GET /api/study/courses/c1/lessons/l1/narration': () => narration, 'GET /api/study/narration/status': () => ({ natural: true, voices: {} }) });
  renderWithClient(<ReadAloud courseId="c1" lessonId="l1" sectionIds={['s1', 's2']} cur={0} variantOf={() => 'original'} onSection={onSection} {...over} />);
  return onSection;
};

describe('ReadAloud', () => {
  it('reads with the voice and speed chosen once in Settings, then moves on to the next page', async () => {
    useUi.getState().setVoice({ id: 'en-US-AriaNeural', gender: 'female', rate: 1.2 });
    const onSection = mount();
    fireEvent.click(screen.getByRole('button', { name: /listen/i }));
    await waitFor(() => expect(onSection).toHaveBeenCalledWith(1));
    expect(reads[0]).toMatchObject({ chunks: ['Let’s begin with One.'], voice: 'en-US-AriaNeural', rate: 1.2 });
    await waitFor(() => expect(reads[1]?.chunks).toEqual(['Now, Two.']));
  });

  it('uses the computer voice picked in Settings (for example a Google female voice)', async () => {
    useUi.getState().setVoice({ id: 'device', gender: 'female', rate: 0.9, deviceName: 'Google UK English Female' });
    mount();
    fireEvent.click(screen.getByRole('button', { name: /listen/i }));
    await waitFor(() => expect(reads[0]).toMatchObject({ voice: 'device', rate: 0.9, deviceName: 'Google UK English Female' }));
  });

  it('has no voice or speed pickers of its own, and does not run on when "keep going" is off', async () => {
    const onSection = mount();
    fireEvent.click(screen.getByRole('button', { name: /listen/i }));
    await screen.findByRole('group', { name: /listening options/i });
    expect(screen.queryByRole('combobox', { name: /^voice$/i })).toBeNull(); // the voice is global; only the speed is here
    expect(screen.getByRole('link', { name: /settings > voice/i })).toBeInTheDocument();
    await waitFor(() => expect(reads.length).toBe(2));
    fireEvent.click(screen.getByLabelText(/keep going/i));
    expect(JSON.parse(localStorage.getItem('kai.study.listen') ?? '{}')).toMatchObject({ auto: false });
    onSection.mockClear();
    reads.length = 0;
    fireEvent.click(screen.getByRole('button', { name: /listen/i }));
    await waitFor(() => expect(reads.map((r) => r.chunks)).toEqual([['Let’s begin with One.']]));
    expect(onSection).not.toHaveBeenCalled();
  });

  it('changes the speed from the Listen bar, and it is the same speed Settings > Voice uses', async () => {
    mount();
    fireEvent.click(screen.getByRole('button', { name: /listen/i }));
    fireEvent.change(await screen.findByRole('combobox', { name: /speed/i }), { target: { value: '1.4' } });
    expect(useUi.getState().voice.rate).toBe(1.4);
  });

  it('says so when the natural voice is not installed', async () => {
    mockFetch({ 'GET /api/study/courses/c1/lessons/l1/narration': () => narration, 'GET /api/study/narration/status': () => ({ natural: false, voices: {} }) });
    useUi.getState().setVoice({ id: 'en-IN-NeerjaNeural', gender: 'female', rate: 1 });
    renderWithClient(<ReadAloud courseId="c1" lessonId="l1" sectionIds={['s1']} cur={0} variantOf={() => 'original'} onSection={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: /listen/i }));
    expect(await screen.findByText(/natural Indian voice is not installed/i)).toBeInTheDocument();
  });
});
