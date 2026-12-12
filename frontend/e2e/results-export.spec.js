import { readFile } from 'node:fs/promises';
import { test, expect } from '@playwright/test';
import { adminContext, api, createAssessment, hasAdmin, joinAs, unique } from './helpers.js';

const QUESTIONS_PER_PART = 25;

async function finishAttempt(browser, baseURL, joinCode, correctByPart) {
  const candidate = await browser.newContext({ baseURL });
  try {
    const { attempt, credentials } = await joinAs(candidate.request, joinCode);
    const started = await api(candidate.request, 'POST', '/candidate/start', {
      accept: true, consents: { rules: true },
    });
    expect(started.status, JSON.stringify(started.body)).toBe(200);

    const paper = await api(candidate.request, 'GET', '/candidate/aptitude/paper');
    expect(paper.status).toBe(200);
    const general = paper.body.questions.filter((q) => q.section === 'Data sufficiency');
    const technical = paper.body.questions.filter((q) => ['DBMS', 'JavaScript'].includes(q.section));
    expect(general).toHaveLength(QUESTIONS_PER_PART);
    expect(technical).toHaveLength(QUESTIONS_PER_PART);

    const answers = [general, technical].flatMap((part, partIndex) => part.map((question, index) => ({
      question_id: question.id,
      option: question.options.find(({ text }) => text === (index < correctByPart[partIndex] ? 'Correct' : 'Incorrect')).key,
      seconds: partIndex === 0 ? 0.1 : 0.2,
      visits: 1,
    })));
    const saved = await api(candidate.request, 'POST', '/candidate/aptitude/answers', { answers });
    expect(saved.status, JSON.stringify(saved.body)).toBe(200);
    const completed = await api(candidate.request, 'POST', '/candidate/rounds/aptitude/submit');
    expect(completed.status, JSON.stringify(completed.body)).toBe(200);
    expect(completed.body.status).toBe('completed');
    return { roll: credentials.roll_number, set: attempt.set.name, technicalId: technical[0].id };
  } finally {
    await candidate.close();
  }
}

async function downloadResults(page) {
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'Download results', exact: true }).click(),
  ]);
  expect(download.suggestedFilename()).toBe('walkwel-assessment-results.csv');
  return (await readFile(await download.path(), 'utf8')).replace(/^\uFEFF/, '');
}

test('results download separates historical aptitude and technical categories across sets', async ({ browser, baseURL }) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const admin = await adminContext(browser, baseURL);
  try {
    const suffix = unique();
    const questions = ['DBMS', 'JavaScript'].flatMap((technical) => [
      ...Array(QUESTIONS_PER_PART).fill('Data sufficiency'), ...Array(QUESTIONS_PER_PART).fill(technical),
    ]).map((category, index) => ({
      category, prompt: `Results export fixture ${suffix} question ${index + 1}`,
      options: ['Correct', 'Incorrect', 'Other option A', 'Other option B'], correct_index: 0,
    }));
    const imported = await api(admin.request, 'POST', '/admin/aptitude/import', { questions });
    expect(imported.status, JSON.stringify(imported.body)).toBe(201);
    expect(imported.body.ids).toHaveLength(questions.length);
    const entries = imported.body.ids.map((question_id) => ({ question_id, marks: 1 }));
    const assessment = await createAssessment(admin.request, {
      title: `Results export ${suffix}`, duration_minutes: 30, join_code: `RX-${suffix}`,
      sets: [
        { name: 'Set A', aptitude: entries.slice(0, QUESTIONS_PER_PART * 2) },
        { name: 'Set B', aptitude: entries.slice(QUESTIONS_PER_PART * 2) },
      ],
      rounds: { aptitude: { enabled: true }, coding: { enabled: false } },
      proctoring: { lockdown: false, camera: 'off', screen: 'off' },
    });
    const first = await finishAttempt(browser, baseURL, assessment.join_code, [18, 20]);
    const second = await finishAttempt(browser, baseURL, assessment.join_code, [25, 0]);
    expect(second.set).not.toBe(first.set);

    const page = await admin.newPage();
    await page.goto('/');
    await page.getByRole('button', { name: 'Reports & insights', exact: true }).first().click();
    await page.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(assessment.id);
    const originalCsv = await downloadResults(page);
    // The synthetic candidate fields contain no commas or line breaks.
    const [header, ...rows] = originalCsv.trimEnd().split(/\r?\n/).map((line) => line.split(','));
    expect(header.slice(3, 11)).toEqual([
      'Aptitude marks (out of 25)', 'Technical aptitude marks (out of 25)',
      'Aptitude + technical total (out of 50)', 'Coding marks', 'Written approach marks', 'Total marks (out of 50)',
      'Avg seconds per aptitude question', 'Avg seconds per technical question',
    ]);
    expect(rows).toHaveLength(2);
    const byRoll = Object.fromEntries(rows.map((row) => [row[1], row.slice(3, 11)]));
    expect(byRoll[first.roll]).toEqual(['18', '20', '38', '', '', '38', '0.1', '0.2']);
    expect(byRoll[second.roll]).toEqual(['25', '0', '25', '', '', '25', '0.1', '0.2']);

    const originalQuestion = questions[imported.body.ids.indexOf(first.technicalId)];
    const renamed = await api(admin.request, 'PUT', `/admin/aptitude/questions/${first.technicalId}`, {
      ...originalQuestion, category: 'General',
    });
    expect(renamed.status, JSON.stringify(renamed.body)).toBe(200);
    expect(renamed.body.category).toBe('General');
    expect(await downloadResults(page)).toBe(originalCsv);
  } finally {
    await admin.close();
  }
});
