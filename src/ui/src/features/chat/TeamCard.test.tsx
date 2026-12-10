import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AnswerSend } from './answer/AnswerView';
import { TeamCard } from './TeamCard';

const team = {
  id: 'tr_1', status: 'awaiting_plan', task: 'brainstorm names', cost_usd: 0.12,
  members: [
    { id: 'researcher-1', title: 'Researcher', status: 'done', skills: ['web-notes'] },
    { id: 'critic-x', title: 'Domain critic', status: 'running', step: 'reading', origin: 'drafted' },
    { id: 'synthesizer', title: 'Synthesizer', status: 'queued' },
  ],
  actions: [{ label: 'Start', send: '/team go tr_1' }, { label: 'Cancel', send: '/team cancel tr_1' }],
  offers: [{ kind: 'agent', text: 'Save the Domain critic?', command: '/agent promote tr_1 critic-x' }, { kind: 'skill', text: 'x', command: '/team save-skill <id>' }],
};

describe('TeamCard', () => {
  it('shows every agent, tags the drafted one and sends the buttons as chat commands', () => {
    const send = vi.fn();
    render(<AnswerSend.Provider value={send}><TeamCard team={team} /></AnswerSend.Provider>);
    expect(screen.getByText('Domain critic')).toBeInTheDocument();
    expect(screen.getByText('drafted for this run')).toBeInTheDocument();
    expect(screen.getByLabelText('running')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Start' }));
    expect(send).toHaveBeenCalledWith('/team go tr_1');
    fireEvent.click(screen.getByRole('button', { name: 'Save this agent' }));
    expect(send).toHaveBeenCalledWith('/agent promote tr_1 critic-x');
  });

  it('hides an offer whose command still needs the user\'s words', () => {
    render(<AnswerSend.Provider value={vi.fn()}><TeamCard team={team} /></AnswerSend.Provider>);
    expect(screen.queryByRole('button', { name: 'Save as a skill' })).toBeNull();
  });

  it('renders nothing for an empty team', () => {
    const { container } = render(<TeamCard team={{ id: 'x', status: 'running', task: '', members: [] }} />);
    expect(container).toBeEmptyDOMElement();
  });
});
