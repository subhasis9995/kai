import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { StudyActions } from './StudyActions';
import { AnswerSend } from '@/features/chat/answer/AnswerView';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (orig) => ({ ...(await orig<Record<string, unknown>>()), useNavigate: () => navigate }));

describe('StudyActions', () => {
  it('each chip sends its text as an ordinary chat message', () => {
    const send = vi.fn();
    render(<AnswerSend.Provider value={send}><StudyActions actions={[{ label: 'Explain simpler', send: 'Explain this part simpler' }, { label: 'Quiz me on this', send: 'Quiz me on this lesson' }]} /></AnswerSend.Provider>);
    fireEvent.click(screen.getByRole('button', { name: 'Explain simpler' }));
    expect(send).toHaveBeenCalledWith('Explain this part simpler');
  });

  it('an Open button goes to the study page the reply made, and refuses any other address', () => {
    render(<AnswerSend.Provider value={vi.fn()}><StudyActions actions={[]} open="/study/c1/quiz?lesson=l1" /></AnswerSend.Provider>);
    fireEvent.click(screen.getByRole('button', { name: /open/i }));
    expect(navigate).toHaveBeenCalledWith({ to: '/study/c1/quiz', search: { lesson: 'l1' } });
    navigate.mockReset();
    render(<StudyActions actions={[]} open="https://evil.example/study" />);
    expect(screen.queryAllByRole('button', { name: /open/i })).toHaveLength(1);
  });

  it('renders nothing when there is nothing to show', () => {
    const { container } = render(<StudyActions actions={[]} />);
    expect(container).toBeEmptyDOMElement();
  });
});
