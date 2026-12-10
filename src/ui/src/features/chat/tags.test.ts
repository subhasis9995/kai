import { expect, test } from 'vitest';
import { atQuery, parseTagged, withoutAt, withTag } from './tags';

test('a tag becomes a slash word in front of the message and back again', () => {
  expect(withTag({ kind: 'agent', name: 'reviewer' }, 'check my plan')).toBe('/agent run reviewer check my plan');
  expect(withTag({ kind: 'skill', name: 'cite-sources' }, 'x')).toBe('/skill run cite-sources x');
  expect(withTag(null, 'hello')).toBe('hello');
  expect(parseTagged('/agent run reviewer check my plan\nplease')).toEqual({ tag: { kind: 'agent', name: 'reviewer' }, rest: 'check my plan\nplease' });
  expect(parseTagged('/skill run cite-sources')).toEqual({ tag: { kind: 'skill', name: 'cite-sources' }, rest: '' });
  expect(parseTagged('/skill list')).toBeNull();
  expect(parseTagged('please /agent run x')).toBeNull();
});

test('@ is a trigger only at the end of a word boundary', () => {
  expect(atQuery('@rev')).toBe('rev');
  expect(atQuery('ask @')).toBe('');
  expect(atQuery('mail me@example.com')).toBeNull();
  expect(atQuery('hello @rev now')).toBeNull();
  expect(withoutAt('ask @rev')).toBe('ask ');
  expect(withoutAt('@rev')).toBe('');
});
