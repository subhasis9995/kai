import { render, screen, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { AnswerSend, AnswerView } from './AnswerView';
import { SourcesRow } from './SourcesRow';
import { copyText, linkCites, normaliseSources, splitLegacySources } from './sources';
import type { AnswerViewData } from './types';
import { Markdown } from '@/lib/markdown';

vi.mock('@tanstack/react-router', () => ({ Link: ({ children, to }: { children: React.ReactNode; to: string }) => <a href={to}>{children}</a> }));

const SRC = [
  { n: 1, title: 'Howrah to Puri Trains - redBus', url: 'https://www.redbus.in/train-tickets/howrah-to-puri-trains', host: 'redbus.in' },
  { n: 2, title: 'RailYatri', url: 'https://www.railyatri.in/howrah-jn-to-puri-trains', host: 'railyatri.in' },
];

const LEGACY = `Fastest is 6 h 50 m [2].

Sources:
[1] Howrah to Puri Trains | 55 Trains - redBus - https://www.redbus.in/train-tickets/howrah-to-puri-trains
[2] HOWRAH JN (HWH) to PURI (PURI) Trains - RailYatri - https://www.railyatri.in/howrah-jn-to-puri-trains`;

describe('sources', () => {
  it('splits a legacy Sources block off older replies', () => {
    const { text, sources } = splitLegacySources(LEGACY);
    expect(text).toBe('Fastest is 6 h 50 m [2].');
    expect(sources.map((s) => s.host)).toEqual(['redbus.in', 'railyatri.in']);
    expect(sources[0]!.title).toBe('Howrah to Puri Trains | 55 Trains - redBus');
  });
  it('leaves text without a sources block alone', () => {
    expect(splitLegacySources('Sources: none here').sources).toEqual([]);
  });
  it('normalises meta sources and drops unsafe urls', () => {
    expect(normaliseSources([{ n: 1, title: 'A', url: 'https://a.com/x' }, { url: 'javascript:x' }])).toEqual([{ n: 1, title: 'A', url: 'https://a.com/x', host: 'a.com' }]);
  });
  it('copies text with sources as markdown links', () => {
    expect(copyText('x', SRC.slice(0, 1))).toBe('x\n\nSources:\n[1] [Howrah to Puri Trains - redBus](https://www.redbus.in/train-tickets/howrah-to-puri-trains)');
  });
  it('links [n] markers only for known sources', () => {
    expect(linkCites('a [1] b [9]', SRC)).toBe(`a [1](${SRC[0]!.url}) b [9]`);
  });
});

describe('citations render as chips, never URLs', () => {
  it('inline [n] becomes a superscript link and the row shows hosts', () => {
    const { container } = render(
      <div>
        <Markdown sources={SRC}>{linkCites('Fastest is 6 h [2].', SRC)}</Markdown>
        <SourcesRow sources={SRC} />
      </div>,
    );
    const sup = container.querySelector('sup.cite a')!;
    expect(sup.textContent).toBe('2');
    expect(sup.getAttribute('href')).toBe(SRC[1]!.url);
    expect(screen.getByText('redbus.in')).toBeTruthy();
    expect(container.textContent).not.toMatch(/https?:\/\//);
  });
  it('a bare autolinked URL shows its host', () => {
    const { container } = render(<Markdown>{'see https://docs.python.org/3/whatsnew/'}</Markdown>);
    expect(container.textContent).toBe('see docs.python.org');
  });
  it('collapses more than 4 sources', () => {
    const many = Array.from({ length: 6 }, (_, i) => ({ n: i + 1, title: `T${i}`, url: `https://s${i}.com`, host: `s${i}.com` }));
    render(<SourcesRow sources={many} />);
    expect(screen.getByText('+2 more')).toBeTruthy();
    fireEvent.click(screen.getByText('+2 more'));
    expect(screen.getByText('s5.com')).toBeTruthy();
  });
});

const VIEW: AnswerViewData = {
  v: 1,
  by: 'local',
  shape: 'mixed',
  blocks: [
    { type: 'headline', text: 'About 21 trains run daily [1]', value: '6 h 50 m' },
    { type: 'stats', items: [{ label: 'Distance', value: '500 km' }, { label: 'Trains', value: '21' }] },
    { type: 'table', columns: ['Train', 'Duration'], rows: [['Vande Bharat [2]', '6 h 50 m'], ['Puri Exp', '8 h']] },
    { type: 'chart', kind: 'bar', labels: ['2023', '2024', '2025'], series: [{ name: 'Revenue', values: [10, 20, 30] }], unit: 'cr' },
    { type: 'steps', items: [{ title: 'Book', detail: 'on IRCTC' }, { title: 'Board' }] },
    { type: 'callout', tone: 'warn', text: 'Timings change.' },
    { type: 'choices', question: 'Which class?', items: ['Sleeper', 'AC 3'] },
    { type: 'followups', items: ['Best overnight train?'] },
  ],
};

describe('AnswerView', () => {
  it('renders every block kind in the view', () => {
    const { container } = render(<AnswerView view={VIEW} sources={SRC} />);
    expect(screen.getByText('6 h 50 m', { selector: 'span' })).toBeTruthy();
    expect(screen.getByText('500 km')).toBeTruthy();
    expect(container.querySelector('table')).toBeTruthy();
    expect(container.querySelector('svg[role="img"]')).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toContain('Timings change.');
    expect(container.querySelectorAll('sup.cite').length).toBe(2);
    expect(container.textContent).not.toMatch(/https?:\/\//);
  });
  it('choices and followups send a message', () => {
    const send = vi.fn();
    render(
      <AnswerSend.Provider value={send}>
        <AnswerView view={VIEW} sources={SRC} />
      </AnswerSend.Provider>,
    );
    fireEvent.click(screen.getByText('AC 3'));
    fireEvent.click(screen.getByText(/Best overnight train/));
    expect(send.mock.calls).toEqual([['AC 3'], ['Best overnight train?']]);
  });
  it('prose stays whole with a title', () => {
    render(<AnswerView view={{ v: 1, by: 'rules', shape: 'prose', blocks: [{ type: 'prose', title: 'The Fox', sections: [{ text: 'Once upon a time.' }] }] }} sources={[]} />);
    expect(screen.getByRole('heading', { name: 'The Fox' })).toBeTruthy();
    expect(screen.getByText('Once upon a time.')).toBeTruthy();
  });
  it('long views collapse after 8 blocks', () => {
    const blocks = Array.from({ length: 11 }, (_, i) => ({ type: 'markdown' as const, text: `para ${i}` }));
    render(<AnswerView view={{ v: 1, by: 'rules', shape: 'mixed', blocks }} sources={[]} />);
    expect(screen.queryByText('para 10')).toBeNull();
    fireEvent.click(screen.getByText('Show 3 more'));
    expect(screen.getByText('para 10')).toBeTruthy();
  });
});

describe('table cells', () => {
  it('hides empty columns and shows a dash for a missing value', () => {
    const { container } = render(
      <AnswerView
        view={{ v: 1, by: 'rules', shape: 'structured', blocks: [{ type: 'table', columns: ['Train', 'Arrives', 'Fare'], rows: [['Vande Bharat', '13:00', '-'], ['Dhauli', '-', '-']] }] }}
        sources={[]}
      />,
    );
    expect([...container.querySelectorAll('th')].map((t) => t.textContent)).toEqual(['Train', 'Arrives']);
    expect(container.querySelector('li')).toBeNull();
    expect(container.textContent).toContain('—');
  });
});
