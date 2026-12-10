import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AnswerSend } from './answer/AnswerView';
import { SkillPreview } from './SkillPreview';

const preview = {
  name: 'standup-summary', passed: true, risk: 'READ',
  checks: { lint: true, review: true, routing: true, trial: false },
  actions: [
    { label: 'Approve', send: '/skill approve standup-summary' },
    { label: 'Try', send: '/skill try standup-summary <your request>' },
    { label: 'Discard', send: '/skill discard standup-summary' },
  ],
};

describe('SkillPreview', () => {
  it('shows each check and sends Approve / Discard as ordinary chat commands', () => {
    const send = vi.fn();
    render(<AnswerSend.Provider value={send}><SkillPreview preview={preview} /></AnswerSend.Provider>);
    expect(screen.getByText('Trial run')).toBeInTheDocument();
    expect(screen.getByText('Highest risk: READ')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(send).toHaveBeenCalledWith('/skill approve standup-summary');
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(send).toHaveBeenCalledWith('/skill discard standup-summary');
  });

  it('does not offer a button whose command still needs the user\'s own words', () => {
    render(<AnswerSend.Provider value={vi.fn()}><SkillPreview preview={preview} /></AnswerSend.Provider>);
    expect(screen.queryByRole('button', { name: 'Try' })).toBeNull();
  });

  it('renders nothing for an empty preview', () => {
    const { container } = render(<SkillPreview preview={{ name: 'x', passed: false }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
