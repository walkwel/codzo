// Change: a closed assessment can be reopened. The same access code works again, and a
// candidate who was in the middle of the test continues with the time left at the close.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

test('a closed assessment can be reopened and an interrupted candidate continues', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const ids = [];
  for (const [prompt, options, correct] of [
    ['What is 15% of 240?', ['32', '34', '36', '38'], 2],
    ['Next in the series 2, 6, 12, 20, ?', ['28', '30', '32', '36'], 1],
  ]) {
    const made = await api(admin.request, 'POST', '/admin/aptitude/questions', {
      category: 'Quantitative aptitude', prompt: `${prompt} (${suffix})`, options, correct_index: correct, difficulty: 'Easy',
    });
    expect(made.status, JSON.stringify(made.body)).toBe(201);
    ids.push(made.body.id);
  }
  const title = `Reopen drive ${suffix}`;
  const assessment = await createAssessment(admin.request, {
    title, duration_minutes: 40, join_code: `RO-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: {
      aptitude: { enabled: true, duration_minutes: 10, same_for_all_sets: true, questions: ids.map((id) => ({ question_id: id, marks: 1 })) },
      coding: { enabled: true, duration_minutes: 25 },
    },
    proctoring: { lockdown: true, camera: 'off', screen: 'off', single_monitor: false, chromium_only: false, block_clipboard: false },
    ready_page: {},
  });

  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  const page = await admin.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  watchErrors(page, errors, 'admin: ');
  try {
    // A candidate is in the middle of the aptitude round, with one answer saved.
    await joinAs(lab.request, assessment.join_code);
    await candidate.goto('/');
    const consents = candidate.locator('.consents input[type=checkbox]');
    await consents.first().waitFor();
    for (const box of await consents.all()) await box.check();
    await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
    await expect(candidate.locator('.question-card')).toBeVisible({ timeout: 20_000 });
    await candidate.locator('.option').nth(1).click();
    await expect(candidate.locator('.save-pill')).toHaveText(/Saved/);
    const chosen = (await (await candidate.request.get('/api/platform/candidate/aptitude/paper')).json()).questions[0].answer;

    // The administrator closes it, as before.
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ hasText: title });
    await card.getByRole('button', { name: 'Close assessment', exact: true }).click();
    await page.getByRole('dialog', { name: 'Close assessment' }).getByRole('button', { name: 'Close assessment', exact: true }).click();
    await expect(card.getByRole('button', { name: 'Reopen', exact: true })).toBeVisible();
    await expect(card.getByRole('button', { name: 'Archive', exact: true })).toBeVisible();
    await expect(candidate.getByText('This assessment has been closed by the placement team.')).toBeVisible({ timeout: 30_000 });
    await captureSurface(page, testInfo, 'reopen-closed-card', [1440, 1024, 390]);

    // Reopen: the dialog explains what happens; no closing time was set, so the field is optional.
    await card.getByRole('button', { name: 'Reopen', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Reopen assessment' });
    await expect(dialog).toContainText('continues with the time they had left at that moment');
    await expect(dialog.getByLabel('Closing time')).toHaveValue('');
    await captureSurface(page, testInfo, 'reopen-dialog', [1440, 390]);
    await dialog.getByRole('button', { name: 'Reopen assessment', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole('alert')).toContainText(`is open again with access code ${assessment.join_code}`);
    await expect(page.getByRole('alert')).toContainText('1 candidate who was in the middle of the test can continue');
    await expect(card.getByRole('button', { name: 'Close assessment', exact: true })).toBeVisible();
    await expect(card.getByRole('button', { name: 'Reopen', exact: true })).toHaveCount(0);

    // The candidate's page notices by itself (no reload) and offers to resume.
    await expect(candidate.getByRole('button', { name: 'Resume assessment', exact: true })).toBeVisible({ timeout: 30_000 });
    await expect(candidate.locator('.ready-hero')).toContainText('Assessment reopened');
    await expect(candidate.locator('.ready-hero')).toContainText('the time you had left when it was closed');
    await captureSurface(candidate, testInfo, 'reopen-candidate-resume', [1440, 390]);
    for (const box of await candidate.locator('.consents input[type=checkbox]').all()) {
      if (!(await box.isChecked())) await box.check();
    }
    await candidate.getByRole('button', { name: 'Resume assessment', exact: true }).click();
    await expect(candidate.locator('.question-card')).toBeVisible({ timeout: 20_000 });
    const paper = await (await candidate.request.get('/api/platform/candidate/aptitude/paper')).json();
    expect(paper.questions[0].answer).toBe(chosen); // the saved answer is kept
    const attempt = await (await candidate.request.get('/api/platform/candidate/attempt')).json();
    expect(attempt.status).toBe('in_progress');
    expect(attempt.flow.violations).toBe(0);

    // A new candidate can join with the same access code.
    const newcomer = await browser.newContext({ baseURL });
    await joinAs(newcomer.request, assessment.join_code);
    await newcomer.close();
    expect(errors.filter((e) => !/409|422/.test(e))).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});

// A datetime-local value ("2026-12-10T10:00") in this computer's time zone, as the browser shows it.
const localInput = (ms) => {
  const d = new Date(ms);
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
};

test('a reopen can be scheduled with an opening and a closing time', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const made = await api(admin.request, 'POST', '/admin/aptitude/questions', {
    category: 'Quantitative aptitude', prompt: `What is 12 x 12? (${suffix})`, options: ['124', '144', '154', '164'], correct_index: 1, difficulty: 'Easy',
  });
  expect(made.status, JSON.stringify(made.body)).toBe(201);
  const title = `Scheduled reopen ${suffix}`;
  const assessment = await createAssessment(admin.request, {
    title, duration_minutes: 40, join_code: `SR-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: {
      aptitude: { enabled: true, duration_minutes: 10, same_for_all_sets: true, questions: [{ question_id: made.body.id, marks: 1 }] },
      coding: { enabled: true, duration_minutes: 25 },
    },
    proctoring: { lockdown: true, camera: 'off', screen: 'off', single_monitor: false, chromium_only: false, block_clipboard: false },
    ready_page: {},
  });
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  const page = await admin.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  watchErrors(page, errors, 'admin: ');
  try {
    // A candidate is in the middle of the aptitude round when the assessment is closed.
    await joinAs(lab.request, assessment.join_code);
    await candidate.goto('/');
    const consents = candidate.locator('.consents input[type=checkbox]');
    await consents.first().waitFor();
    for (const box of await consents.all()) await box.check();
    await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
    await expect(candidate.locator('.question-card')).toBeVisible({ timeout: 20_000 });
    expect((await api(admin.request, 'POST', `/admin/assessments/${assessment.id}/close`)).status).toBe(200);

    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ hasText: title });
    await card.getByRole('button', { name: 'Reopen', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Reopen assessment' });
    const opening = dialog.getByLabel('Opening time');
    const closing = dialog.getByLabel('Closing time');
    await expect(opening).toHaveValue('');
    await expect(dialog).toContainText('Leave empty to open it right away');
    const opensAt = Date.now() + 2 * 3600_000;
    // Closing before opening is caught on the form.
    await opening.fill(localInput(opensAt));
    await closing.fill(localInput(opensAt - 3600_000));
    await expect(dialog.locator('.field-error')).toContainText('The closing time must be after the opening time.');
    await expect(dialog.getByRole('button', { name: 'Reopen assessment', exact: true })).toBeDisabled();
    await closing.fill(localInput(opensAt + 2 * 3600_000));
    await expect(dialog.locator('.field-error')).toHaveCount(0);
    await expect(dialog).toContainText('Nobody can join or start before this time');
    await captureSurface(page, testInfo, 'reopen-scheduled-dialog', [1440, 390]);
    await dialog.getByRole('button', { name: 'Reopen assessment', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole('alert')).toContainText(`opens again on`);
    await expect(page.getByRole('alert')).toContainText('can continue once it opens');
    await expect(card.locator('.round-chip.scheduled')).toContainText('Opens');
    await captureSurface(page, testInfo, 'reopen-scheduled-card', [1440, 390]);

    // The candidate waits on the ready page: the opening time is shown and Resume is locked.
    await expect(candidate.locator('.opens-later')).toContainText('Opens on', { timeout: 30_000 });
    await expect(candidate.getByRole('button', { name: 'Resume assessment', exact: true })).toBeDisabled();
    await captureSurface(candidate, testInfo, 'reopen-scheduled-candidate', [1440, 390]);

    // Rescheduled to open now (an opening time already past): the candidate resumes.
    expect((await api(admin.request, 'POST', `/admin/assessments/${assessment.id}/close`)).status).toBe(200);
    const now = await api(admin.request, 'POST', `/admin/assessments/${assessment.id}/reopen`, {
      starts_at: new Date(Date.now() - 60_000).toISOString(),
    });
    expect(now.status, JSON.stringify(now.body)).toBe(200);
    // The page notices by itself; the rules are accepted again, as after any reopen.
    await expect(candidate.locator('.opens-later')).toHaveCount(0, { timeout: 30_000 });
    const resume = candidate.getByRole('button', { name: 'Resume assessment', exact: true });
    await expect(resume).toBeVisible();
    for (const box of await candidate.locator('.consents input[type=checkbox]').all()) {
      if (!(await box.isChecked())) await box.check();
    }
    await expect(resume).toBeEnabled();
    await resume.click();
    await expect(candidate.locator('.question-card')).toBeVisible({ timeout: 20_000 });
    expect(errors.filter((e) => !/409|422/.test(e))).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});
