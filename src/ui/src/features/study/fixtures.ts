import type { StudyCourse, StudyLesson, StudyLessonRow } from '@/api/studyHooks';

export const row = (over: Partial<StudyLessonRow> = {}): StudyLessonRow => ({
  id: 'l1', module: 'm1', idx: 0, title: 'What is a container network', goal: 'name the parts', status: 'ready', words: 210, time_min: 8, general: 0, version: 1, error: null, done: false, ...over,
});

export const course = (over: Partial<StudyCourse> = {}): StudyCourse => ({
  id: 'c1', session: 's1', topic: 'docker', subject: 'Docker networking', title: 'Docker Networking from Scratch', mode: 'technical', level: 'beginner', lang: 'en', status: 'done', step: 'Done',
  summary: 'How containers talk.', objectives: ['Explain bridge networks'], est_cost: 1, cost: 0.4, budget: 3, partial: 0, error: null, flags: {}, created: '2026-10-09T10:00:00+00:00',
  updated: '2026-10-09T10:10:00+00:00', finished: '2026-10-09T10:10:00+00:00', lesson_count: 3, ready_count: 3, done_count: 0, progress: 1,
  modules: [
    { id: 'm1', idx: 0, title: 'Basics', summary: '', status: 'ready', lessons: [row(), row({ id: 'l2', idx: 1, title: 'Bridge networks', goal: 'use the default bridge' })] },
    { id: 'm2', idx: 1, title: 'In practice', summary: '', status: 'ready', lessons: [row({ id: 'l3', module: 'm2', idx: 0, title: 'Publishing ports' })] },
  ],
  sources: [{ id: 's1', url: 'https://docs.example.com/networking', title: 'Docker networking overview', trust: 'official', fetched: '2026-10-09T10:00:00+00:00' }], ...over,
});

export const lesson = (over: Partial<StudyLesson> = {}): StudyLesson => ({
  id: 'l1', course: 'c1', module: 'm1', idx: 0, title: 'What is a container network', goal: 'name the parts', status: 'ready', words: 210, time_min: 8, general: 0, version: 1, error: null,
  sections: [
    { id: 'why', title: 'Why it matters', blocks: [{ type: 'callout', tone: 'tip', text: 'Containers need roads between them. [1]' }] },
    { id: 'core', title: 'The core idea', blocks: [{ type: 'markdown', text: 'A **bridge** joins containers.' }, { type: 'keypoints', items: [{ text: 'Bridges join containers' }] }] },
    { id: 'try', title: 'Try it', blocks: [{ type: 'exercise', prompt: 'List the networks.', hint: 'docker network ls', solution: 'Run docker network ls.' }] },
  ],
  variants: {}, ...over,
});
