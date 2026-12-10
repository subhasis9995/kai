import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AnswerSend } from './answer/AnswerView';
import { SkillPreview } from './SkillPreview';

// An agent draft reuses the skill preview card: its buttons are `/agent ...` chat commands, and Approve is only ever the person's click.
const preview = {
  name: 'tax-checker', passed: true, risk: 'READ',
  checks: { lint: true, review: true, routing: true, trial: true },
  actions: [
    { label: 'Approve', send: '/agent approve tax-checker' },
    { label: 'Try', send: '/agent try tax-checker <a task>' },
    { label: 'Edit', send: '/agent edit tax-checker <what to change>' },
    { label: 'Discard', send: '/agent discard tax-checker' },
  ],
};

describe('agent preview card', () => {
  it('sends Approve and Discard as /agent commands and hides buttons that still need the user\'s words', () => {
    const send = vi.fn();
    render(<AnswerSend.Provider value={send}><SkillPreview preview={preview} /></AnswerSend.Provider>);
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
    expect(send).toHaveBeenCalledWith('/agent approve tax-checker');
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(send).toHaveBeenCalledWith('/agent discard tax-checker');
    expect(screen.queryByRole('button', { name: 'Try' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
  });

  it('a draft that did not pass offers no Approve', () => {
    const failed = { ...preview, passed: false, actions: preview.actions.filter((a) => a.label === 'Discard') };
    render(<AnswerSend.Provider value={vi.fn()}><SkillPreview preview={failed} /></AnswerSend.Provider>);
    expect(screen.queryByRole('button', { name: 'Approve' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Discard' })).toBeInTheDocument();
  });
});
