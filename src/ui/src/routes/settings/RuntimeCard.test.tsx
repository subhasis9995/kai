import { fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LocalModelCard, RuntimeCard } from './ModelsSettings';
import { VoiceSettings } from './VoiceSettings';
import { mockFetch, renderWithClient } from '@/test/utils';

afterEach(() => vi.unstubAllGlobals());

const modes = [
  { id: 'hybrid', label: 'Local + Claude', hint: 'h', spends: true, needs_local: true },
  { id: 'claude_only', label: 'Claude only', hint: 'c', spends: true, needs_local: false },
  { id: 'local_only', label: 'Local only (free)', hint: 'l', spends: false, needs_local: true },
];

describe('RuntimeCard', () => {
  it('shows the current mode and switches to Claude only with one click', async () => {
    const calls = mockFetch({
      'GET /api/models/runtime': () => ({ mode: 'hybrid', modes, embeddings: { provider: 'ollama', model: 'nomic-embed-text' } }),
      'PUT /api/models/runtime': () => ({ mode: 'claude_only', modes, embeddings: { provider: 'ollama', model: 'nomic-embed-text' } }),
    });
    renderWithClient(<RuntimeCard />);
    expect(await screen.findByRole('radio', { name: /local \+ claude/i })).toBeChecked();
    fireEvent.click(screen.getByRole('radio', { name: /claude only/i }));
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ mode: 'claude_only' }));
    expect(await screen.findByRole('radio', { name: /claude only/i })).toBeChecked();
    expect(screen.getByRole('note')).toHaveTextContent(/local models are switched off/i);
  });
});

describe('VoiceSettings', () => {
  it('offers women and men in English and Bengali and remembers the pick', async () => {
    mockFetch({
      'GET /api/voice/status': () => ({
        model: 'small',
        installed: true,
        downloading: false,
        loaded: false,
        languages: ['en', 'bn'],
        sizes: { tiny: 75, base: 145, small: 470, medium: 1500 },
      }),
      'GET /api/voice/tts/voices': () => ({
        available: true,
        online: true,
        voices: [
          { id: 'en-IN-NeerjaNeural', label: 'Neerja', lang: 'en', locale: 'en-IN', gender: 'female', note: 'Indian English' },
          { id: 'en-IN-PrabhatNeural', label: 'Prabhat', lang: 'en', locale: 'en-IN', gender: 'male', note: 'Indian English' },
          { id: 'bn-IN-TanishaaNeural', label: 'Tanishaa', lang: 'bn', locale: 'bn-IN', gender: 'female', note: 'Bengali' },
        ],
      }),
    });
    renderWithClient(<VoiceSettings />);
    expect(await screen.findByText('English · women')).toBeInTheDocument();
    expect(screen.getByText('Bengali · women')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: /neerja/i }));
    expect(JSON.parse(localStorage.getItem('kai.voice') ?? '{}')).toMatchObject({ id: 'en-IN-NeerjaNeural', gender: 'female' });
  });
});

describe('LocalModelCard', () => {
  it('picks one local model for every job and hides embedding models', async () => {
    const inst = (name: string, capabilities: string[]) => ({ name, provider: 'ollama', size_bytes: 1e9, params: '', quant: '', family: '', loaded: false, capabilities, fit: {}, roles: [] });
    const calls = mockFetch({
      'GET /api/models/roles': () => ({ providers: ['ollama'], roles: [], default: { provider: 'ollama', model: 'qwen3:4b' } }),
      'GET /api/models/installed': () => ({ models: [inst('qwen3:4b', ['completion']), inst('gemma4:12b', ['completion']), inst('nomic-embed-text:latest', ['embedding'])] }),
      'PUT /api/models/default-local': () => ({ default: { provider: 'ollama', model: 'gemma4:12b' }, roles: {} }),
    });
    renderWithClient(<LocalModelCard />);
    const sel = await screen.findByLabelText('Local model');
    expect(screen.queryByText(/nomic-embed-text/)).toBeNull();
    fireEvent.change(sel, { target: { value: 'gemma4:12b' } });
    await waitFor(() => expect(calls.find((c) => c.method === 'PUT')?.body).toEqual({ provider: 'ollama', model: 'gemma4:12b' }));
  });
});
