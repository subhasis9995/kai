import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import { MessageBubble } from './MessageBubble';

const msg = (content: string) => ({ id: 1, role: 'user', kind: 'text', content, ts: '2026-12-04T10:00:00Z', task_id: null, meta: null, client_id: 'c' }) as never;

test('a message sent to an agent shows a chip and the task, not the raw slash words', () => {
  render(<MessageBubble m={msg('/agent run reviewer check my plan')} tasks={{}} />);
  expect(screen.getByTitle('Sent to the agent reviewer')).toHaveTextContent('reviewer');
  expect(screen.getByText(/check my plan/)).toBeInTheDocument();
  expect(screen.queryByText(/\/agent run/)).toBeNull();
});

test('an ordinary message is untouched', () => {
  render(<MessageBubble m={msg('/skills')} tasks={{}} />);
  expect(screen.getByText('/skills')).toBeInTheDocument();
});
