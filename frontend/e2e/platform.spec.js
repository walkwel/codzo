import { test, expect } from '@playwright/test';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const adminUsername = process.env.WALKWEL_E2E_ADMIN_USERNAME;
const adminPassword = process.env.WALKWEL_E2E_ADMIN_PASSWORD;
const acceptedPython = readFileSync(fileURLToPath(new URL('../../problems/two-sum/solutions/accepted.py', import.meta.url)), 'utf8');
const seedPack = JSON.parse(readFileSync(fileURLToPath(new URL('../../docs/problem-import-example.json', import.meta.url)), 'utf8'));

async function captureSurface(page, testInfo, name, widths = [1440, 1280, 390]) {
  const screenshotDirectory = process.env.WALKWEL_E2E_SCREENSHOT_DIR;
  if (screenshotDirectory) mkdirSync(screenshotDirectory, { recursive: true });
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
    await page.evaluate(() => document.fonts.ready);
    const layout = await page.evaluate(() => ({
      viewport: innerWidth,
      document: document.documentElement.scrollWidth,
      clippedButtons: [...document.querySelectorAll('button.btn, a.btn')].filter(button => {
        const box = button.getBoundingClientRect();
        const style = getComputedStyle(button);
        return box.width > 0 && box.height > 0 && box.right > 0 && box.left < innerWidth &&
          style.visibility !== 'hidden' && button.scrollWidth > button.clientWidth + 2;
      }).map(button => button.textContent.trim()),
    }));
    expect(layout.document, `${name} at ${width}px should fit the viewport`).toBeLessThanOrEqual(layout.viewport + 1);
    expect(layout.clippedButtons, `${name} at ${width}px should show complete action labels`).toEqual([]);
    await page.screenshot({
      path: screenshotDirectory ? join(screenshotDirectory, `${name}-${width}.png`) : testInfo.outputPath(`${name}-${width}.png`),
      fullPage: true,
      animations: 'disabled',
    });
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

async function adminLogin(page, testInfo) {
  await page.goto('/admin');
  await expect(page.getByLabel('Username', { exact: true })).toBeVisible();
  await captureSurface(page, testInfo, 'admin-login');
  await page.getByLabel('Username', { exact: true }).fill(adminUsername);
  await page.getByLabel('Password', { exact: true }).fill(adminPassword);
  await page.getByRole('button', { name: 'Enter your workspace' }).click();
  await expect(page.getByRole('heading', { name: /A good day to find great talent/ })).toBeVisible();
}

async function replaceEditor(page, source) {
  const editor = page.getByRole('textbox', { name: 'Python solution editor', exact: true });
  await expect(editor).toBeVisible();
  // Monaco renders code lines over its one-pixel input area. Keyboard focus
  // exercises the real editor without clicking through its presentation layer.
  await editor.focus();
  await page.keyboard.press('ControlOrMeta+A');
  // Native paste lets Monaco preserve a multiline Python program's indentation.
  await page.evaluate(value => navigator.clipboard.writeText(value), source);
  await page.keyboard.press('ControlOrMeta+V');
  await expect(page.getByText('All changes saved', { exact: true })).toBeVisible();
}

test('administrator authoring, real candidate evaluation, recovery and reporting', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(300_000);
  test.skip(!adminUsername || !adminPassword, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const adminContext = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidateContext = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 }, permissions: ['clipboard-read', 'clipboard-write'] });
  const admin = await adminContext.newPage();
  const candidate = await candidateContext.newPage();
  const browserErrors = [];
  for (const page of [admin, candidate]) {
    page.on('pageerror', error => browserErrors.push(error.message));
    page.on('console', message => {
      if (message.type() === 'error') browserErrors.push(message.text());
    });
  }
  const suffix = Date.now().toString(36).toUpperCase();
  const title = `Browser campus round ${suffix}`;
  const joinCode = `E2E-${suffix}`;
  const candidateName = `Browser Candidate ${suffix}`;
  const rollNumber = `E2E-ROLL-${suffix}`;
  const pin = `private-${suffix}-pin`;

  try {
    await adminLogin(admin, testInfo);
    await captureSurface(admin, testInfo, 'admin-overview');
    await admin.setViewportSize({ width: 390, height: 844 });
    await admin.getByRole('button', { name: 'Open navigation', exact: true }).click();
    await expect(admin.locator('.sidebar')).toHaveClass(/sidebar-open/);
    await captureSurface(admin, testInfo, 'admin-mobile-navigation', [390]);
    // The drawer closes through the same navigation action used on a phone.
    await admin.setViewportSize({ width: 390, height: 844 });
    await admin.locator('.sidebar').getByRole('button', { name: 'Overview', exact: true }).click();
    await expect(admin.locator('.sidebar')).not.toHaveClass(/sidebar-open/);
    await admin.setViewportSize({ width: 1440, height: 1000 });
    await admin.getByRole('button', { name: 'Create assessment', exact: true }).first().click();
    let dialog = admin.getByRole('dialog', { name: 'Create an opportunity' });
    await dialog.getByLabel('Assessment title').fill(title);
    await dialog.getByLabel('Description', { exact: true }).fill('Real browser and go-judge verification round');
    await dialog.getByLabel('Overall duration (minutes)').fill('30');
    await dialog.getByLabel('Access code').fill(joinCode);
    await captureSurface(admin, testInfo, 'assessment-details-dialog');
    // A coding-only drive: the aptitude round is switched off and coding gets the whole time.
    await dialog.getByRole('button', { name: 'Next: Rounds' }).click();
    await dialog.getByLabel('Include Round 1 · Aptitude & Technical Questionnaire').uncheck();
    await dialog.getByLabel('Round duration (minutes)').fill('30');
    await captureSurface(admin, testInfo, 'assessment-rounds-dialog');
    await dialog.getByRole('button', { name: 'Next: Question sets' }).click();
    // Each problem can be in only one set: this rehearsal keeps one set
    // (set-exclusive.spec.js covers several).
    for (const setName of ['Set C', 'Set B']) {
      await dialog.locator('.sets-nav').getByRole('button', { name: new RegExp(`^${setName}`) }).click();
      await dialog.getByRole('button', { name: 'Remove this set', exact: true }).click();
    }
    await expect(dialog.locator('.sets-nav > button')).toHaveText([/^Set A/, /Add set/]);
    for (const [problemTitle, points] of [['Two Sum', '70'], ['Valid Parentheses', '30']]) {
      await dialog.locator('.pick-problem').filter({ has: admin.getByText(problemTitle, { exact: true }) }).getByRole('checkbox').check();
      await dialog.getByRole('spinbutton', { name: `Points for ${problemTitle}`, exact: true }).fill(points);
    }
    await captureSurface(admin, testInfo, 'assessment-sets-dialog');
    // This rehearsal pastes into the editor from the system clipboard and has no camera,
    // so the secure window, webcam snapshots and clipboard blocking are switched off.
    await dialog.getByRole('button', { name: 'Next: Secure window' }).click();
    await dialog.getByLabel('Enable the secure window').uncheck();
    await dialog.getByRole('radio', { name: /Not included/ }).check();
    await dialog.getByRole('checkbox', { name: /Block copy, paste and right-click/ }).uncheck();
    await captureSurface(admin, testInfo, 'assessment-secure-dialog');
    await dialog.getByRole('button', { name: 'Next: Ready page' }).click();
    await captureSurface(admin, testInfo, 'assessment-ready-dialog');
    await dialog.getByRole('button', { name: 'Save draft assessment' }).click();
    await expect(dialog).toBeHidden();
    let card = admin.locator('.assessment-card').filter({ has: admin.getByRole('heading', { name: title, exact: true }) });
    await expect(card).toBeVisible();

    // Editing the saved draft validates persistence and revision-aware updates.
    await card.getByRole('button', { name: 'Edit', exact: true }).click();
    dialog = admin.getByRole('dialog', { name: 'Edit your assessment' });
    await expect(dialog.getByLabel('Assessment title')).toHaveValue(title);
    await dialog.getByLabel('Candidate instructions').fill('Work independently. Only your latest submission for each problem counts.');
    await dialog.getByRole('tab', { name: /Question sets/ }).click();
    await expect(dialog.getByRole('spinbutton', { name: 'Points for Two Sum', exact: true })).toHaveValue('70');
    await dialog.getByRole('button', { name: 'Save draft', exact: true }).click();
    await expect(dialog).toBeHidden();
    await card.getByRole('button', { name: 'Publish', exact: true }).click();
    await admin.getByRole('dialog', { name: 'Publish assessment' }).getByRole('button', { name: 'Publish assessment', exact: true }).click();
    await expect(card.getByText('published', { exact: true })).toBeVisible();
    await captureSurface(admin, testInfo, 'admin-assessments');

    await admin.getByRole('button', { name: 'Coding test library', exact: true }).click();
    await admin.getByRole('button', { name: 'Import / author problem' }).click();
    dialog = admin.getByRole('dialog', { name: 'Great problems, without the busywork' });
    const pack = { ...seedPack, id: `browser-import-${suffix.toLowerCase()}`, title: `Imported browser problem ${suffix}` };
    await dialog.getByLabel('Problem pack JSON').fill(JSON.stringify(pack, null, 2));
    await dialog.getByRole('button', { name: 'Validate & preview' }).click();
    await expect(dialog.getByText('Ready to import', { exact: true })).toBeVisible();
    await captureSurface(admin, testInfo, 'problem-import-preview');
    await dialog.getByRole('button', { name: 'Add to coding test library' }).click();
    await expect(admin.getByRole('button', { name: pack.title, exact: true })).toBeVisible();
    await captureSurface(admin, testInfo, 'admin-problem-library');
    await admin.getByRole('button', { name: 'Workspace guide', exact: true }).click();
    await expect(admin.locator('.guide-grid')).toBeVisible();
    await captureSurface(admin, testInfo, 'admin-workspace-guide');

    await candidate.goto('/');
    await expect(candidate.getByLabel('Assessment code')).toBeVisible();
    await captureSurface(candidate, testInfo, 'candidate-entry');
    await candidate.getByLabel('Assessment code').fill(joinCode);
    await candidate.getByLabel('Full name', { exact: true }).fill(candidateName);
    await candidate.getByLabel('Roll / admission number').fill(rollNumber);
    await candidate.getByLabel('Course / program').fill('B.Tech Computer Science');
    await candidate.getByLabel('Phone number').fill('+91 98765 43210');
    await candidate.getByLabel('Email address').fill(`candidate-${suffix.toLowerCase()}@example.edu`);
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    // The ready page: instructions first; the timer starts only with Start assessment.
    const start = candidate.getByRole('button', { name: 'Start assessment', exact: true });
    await expect(start).toBeDisabled();
    await expect(candidate.getByText('Work independently. Only your latest submission for each problem counts.')).toBeVisible();
    await captureSurface(candidate, testInfo, 'candidate-ready');
    await candidate.getByRole('checkbox', { name: /I will complete this assessment on my own/ }).check();
    await start.click();
    await expect(candidate.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible();
    // The coding round opens with its guided tour; the candidate may skip it.
    const tour = candidate.getByRole('dialog', { name: 'Coding round tour' });
    await expect(tour).toBeVisible();
    await captureSurface(candidate, testInfo, 'candidate-coding-tour', [1440, 390]);
    await tour.getByRole('button', { name: 'Skip tour', exact: true }).click();
    await expect(tour).toHaveCount(0);

    // Presentation controls must remain usable with the responsive editor.
    const wasDark = await candidate.locator('.monaco-wrap').evaluate(element => element.classList.contains('dark-editor'));
    await candidate.getByRole('button', { name: 'Toggle editor theme', exact: true }).click();
    await expect.poll(() => candidate.locator('.monaco-wrap').evaluate(element => element.classList.contains('dark-editor'))).toBe(!wasDark);
    await candidate.getByRole('button', { name: 'Toggle editor theme', exact: true }).click();
    await expect.poll(() => candidate.locator('.monaco-wrap').evaluate(element => element.classList.contains('dark-editor'))).toBe(wasDark);
    await candidate.getByRole('combobox', { name: 'Editor font size', exact: true }).selectOption('16');
    await expect(candidate.getByRole('combobox', { name: 'Editor font size', exact: true })).toHaveValue('16');
    await candidate.getByRole('button', { name: 'Execution limits', exact: true }).click();
    await expect(candidate.locator('.limits-display')).toContainText('CPU limit per test');
    await candidate.getByRole('button', { name: 'Test results', exact: true }).click();
    const initialAttempt = await (await candidate.request.get('/api/platform/candidate/attempt')).json();
    await replaceEditor(candidate, acceptedPython);
    await expect.poll(async () => {
      const saved = await (await candidate.request.get('/api/platform/candidate/problems/two-sum/draft?language=python')).json();
      return saved.code;
    }, { timeout: 20_000 }).toBe(acceptedPython);
    await candidate.reload();
    await expect(candidate.getByRole('textbox', { name: 'Python solution editor' })).toBeVisible();
    const resumedAttempt = await (await candidate.request.get('/api/platform/candidate/attempt')).json();
    expect(resumedAttempt.id).toBe(initialAttempt.id);
    expect(resumedAttempt.deadline).toBe(initialAttempt.deadline);
    expect(resumedAttempt.set.name).toBe(initialAttempt.set.name);

    await candidate.getByRole('combobox', { name: 'Programming language' }).selectOption('cpp');
    await expect(candidate.getByRole('textbox', { name: 'C++ solution editor' })).toBeVisible();
    await candidate.getByRole('combobox', { name: 'Programming language' }).selectOption('python');
    await candidate.locator('.question-list').getByRole('button', { name: /Valid Parentheses/ }).click();
    await expect(candidate.getByRole('heading', { name: 'Valid Parentheses', exact: true })).toBeVisible();
    await candidate.locator('.question-list').getByRole('button', { name: /Two Sum/ }).click();
    await expect(candidate.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible();

    // These button clicks enqueue the actual retained compiler, not a fake judge.
    const waitForRun = candidate.waitForResponse(response => response.url().endsWith('/api/platform/candidate/submissions') && response.request().method() === 'POST');
    await candidate.getByRole('button', { name: 'Run code', exact: true }).click();
    const run = await (await waitForRun).json();
    await expect.poll(async () => {
      const response = await candidate.request.get(`/api/platform/candidate/submissions/${run.id}`);
      return (await response.json()).status;
    }, { timeout: 90_000 }).toBe('completed');
    await expect(candidate.locator('.result-summary')).toContainText('accepted', { timeout: 20_000 });
    // Submit using the narrow layout, after running examples on desktop.
    await candidate.setViewportSize({ width: 390, height: 844 });
    const waitForSubmit = candidate.waitForResponse(response => response.url().endsWith('/api/platform/candidate/submissions') && response.request().method() === 'POST');
    await candidate.getByRole('button', { name: 'Submit solution', exact: true }).click();
    const submission = await (await waitForSubmit).json();
    // The candidate is told the latest submission is the one that counts.
    await expect(candidate.locator('.submit-toast')).toContainText('Your latest solution is submitted');
    await expect(candidate.locator('.submit-toast')).toContainText('Only your latest submission for this problem counts');
    await expect.poll(async () => {
      const response = await candidate.request.get(`/api/platform/candidate/submissions/${submission.id}`);
      const current = await response.json();
      return current.status === 'completed' ? current.result.verdict : current.status;
    }, { timeout: 90_000 }).toBe('ACCEPTED');
    await expect(candidate.locator('.result-summary')).toContainText('accepted', { timeout: 20_000 });
    await expect(candidate.locator('.result-context')).toContainText('Latest submission');
    await captureSurface(candidate, testInfo, 'candidate-editor', [1440, 1280, 390, 375]);

    await admin.getByRole('button', { name: 'Candidates', exact: true }).click();
    await admin.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(initialAttempt.assessment.id);
    await expect(admin.getByRole('button', { name: candidateName, exact: true })).toBeVisible();
    await captureSurface(admin, testInfo, 'admin-candidates');

    await admin.getByRole('button', { name: 'Reports & insights', exact: true }).click();
    await admin.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(initialAttempt.assessment.id);
    await expect(admin.getByRole('button', { name: candidateName, exact: true })).toBeVisible();
    await captureSurface(admin, testInfo, 'admin-reports');
    await admin.getByRole('button', { name: candidateName, exact: true }).click();
    dialog = admin.getByRole('dialog', { name: candidateName });
    await expect(dialog.locator('.candidate-report-summary')).toContainText('70.0');
    const submittedDetail = dialog.locator('.submission-detail').filter({ hasText: 'submit' });
    await submittedDetail.locator(':scope > summary').click();
    await expect(submittedDetail.locator(':scope > div > pre').first()).toContainText('class Solution');
    await captureSurface(admin, testInfo, 'candidate-solution-report-dialog');
    await dialog.getByRole('button', { name: 'Manage candidate', exact: true }).click();
    await dialog.getByLabel('Hiring decision').selectOption('shortlisted');
    await dialog.getByLabel('Private review note', { exact: true }).fill('Reviewed submitted source; invite for a technical interview.');
    await dialog.getByRole('button', { name: 'Save hiring review', exact: true }).click();
    await expect(dialog.getByText('Hiring review saved.', { exact: true })).toBeVisible();
    await dialog.getByLabel('Additional minutes', { exact: true }).fill('2');
    await dialog.getByLabel('Reason for extension', { exact: true }).fill('Verified browser rehearsal interruption');
    await dialog.getByRole('button', { name: 'Grant time extension', exact: true }).click();
    await expect(dialog.getByText('The candidate deadline was updated.', { exact: true })).toBeVisible();
    await captureSurface(admin, testInfo, 'candidate-management-dialog');
    const supportedAttempt = await (await candidate.request.get('/api/platform/candidate/attempt')).json();
    expect(supportedAttempt.deadline).toBeGreaterThan(initialAttempt.deadline);
    await dialog.getByRole('button', { name: 'Close dialog' }).click();
    const csvResponse = await admin.request.get(`/api/platform/admin/reports.csv?assessment_id=${initialAttempt.assessment.id}`);
    expect(csvResponse.status()).toBe(200);
    expect(await csvResponse.text()).toContain(rollNumber);
    // The results sheet: one plain row per student.
    const results = await admin.request.get(`/api/platform/admin/reports.csv?assessment_id=${initialAttempt.assessment.id}&layout=results`);
    expect(results.status()).toBe(200);
    const [header, row] = (await results.text()).replace(/^﻿/, '').trim().split(/\r?\n/);
    expect(header).toMatch(/^Name,Roll number,Email,Aptitude marks,Technical aptitude marks,Aptitude \+ technical total,Coding marks/);
    expect(row).toContain(rollNumber);

    await candidate.getByRole('button', { name: 'Finish test', exact: true }).click();
    await candidate.getByRole('dialog', { name: 'Ready to call it a test?' }).getByRole('button', { name: 'Finish assessment', exact: true }).click();
    await expect(candidate.getByRole('heading', { name: 'You showed up. You solved.', exact: true })).toBeVisible();
    const late = await candidate.request.post('/api/platform/candidate/submissions', { data: {
      problem_id: 'two-sum', language: 'python', code: acceptedPython, mode: 'submit', idempotency_key: `late-${suffix}`,
    } });
    expect(late.status()).toBe(409);
    await captureSurface(candidate, testInfo, 'candidate-completed');
    expect(browserErrors).toEqual([]);
  } finally {
    await adminContext.close();
    await candidateContext.close();
  }
});

test('entry page remains usable on a small screen', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/');
  await expect(page.getByRole('button', { name: 'Join assessment', exact: true })).toBeVisible();
  await expect(page.getByLabel('Assessment code')).toBeVisible();
  const horizontalOverflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  expect(horizontalOverflow).toBe(false);
  await page.screenshot({ path: testInfo.outputPath('entry-mobile.png'), fullPage: true });
});
