import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const RAN = 'def two_sum(nums, target):\n    return [9, 9]\n';
const CHANGED = 'def two_sum(nums, target):\n    seen = {}\n    for i, value in enumerate(nums):\n'
  + '        if target - value in seen:\n            return [seen[target - value], i]\n'
  + '        seen[value] = i\n    return []\n';
const SUBMITTED = 'def two_sum(nums, target):\n    return [0, 1]\n';

async function ok(pending) {
  const response = await pending;
  expect(response.status, JSON.stringify(response.body)).toBeLessThan(300);
  return response.body;
}

// The problem's card alone (the report scrolls inside its dialog, so a page screenshot misses it).
async function captureCard(page, dialog, testInfo, name) {
  const directory = process.env.WALKWEL_E2E_SCREENSHOT_DIR;
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
    const card = dialog.locator('.latest-solution').first();
    // Nothing in the card is wider than the card (long code wraps).
    const overflow = await card.evaluate((element) => element.scrollWidth - element.clientWidth);
    expect(overflow, `${name} at ${width}px should fit its card`).toBeLessThanOrEqual(1);
    await card.screenshot({
      path: directory ? `${directory}/${name}-${width}.png` : testInfo.outputPath(`${name}-${width}.png`), animations: 'disabled',
    });
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

async function openReport(page, name) {
  await page.goto('/');
  await page.locator('.sidebar').getByRole('button', { name: 'Candidates', exact: true }).click();
  await page.getByRole('button', { name: `View report for ${name}` }).click();
  const dialog = page.getByRole('dialog', { name });
  const tab = dialog.locator('.report-tabs button', { hasText: 'Latest solutions' });
  await tab.click();
  return dialog;
}

test('a candidate report shows code that was saved or run but never submitted, without marks', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  const lab = [];
  try {
    const assessment = await createAssessment(admin.request, {
      title: `Saved work ${suffix}`, duration_minutes: 45, allow_written: true,
      sets: [{ name: 'Campus', problems: [{ problem_id: 'two-sum', points: 50 }] }],
      proctoring: { lockdown: false, camera: 'off', screen: 'off' },
    });
    const student = async (name, steps) => {
      const context = await browser.newContext({ baseURL });
      lab.push(context);
      await joinAs(context.request, assessment.join_code, { name, roll_number: `SW-${name.split(' ')[0]}-${suffix}` });
      await steps(context.request);
    };
    const draft = (request, code, language = 'python') =>
      ok(api(request, 'PUT', '/candidate/problems/two-sum/draft', { language, code }));
    const send = (request, mode, code, key) =>
      ok(api(request, 'POST', '/candidate/submissions', { problem_id: 'two-sum', language: 'python', mode, code, idempotency_key: key }));

    await student(`Changed ${suffix}`, async (request) => {
      await send(request, 'run', RAN, `run-${suffix}-a`);
      await draft(request, CHANGED); // kept typing after the run
    });
    await student(`Typed ${suffix}`, async (request) => {
      await draft(request, CHANGED);
      await draft(request, 'Keep a hash map of values seen so far.', 'written');
    });
    await student(`Submitted ${suffix}`, async (request) => {
      await send(request, 'submit', SUBMITTED, `submit-${suffix}-c`);
      await draft(request, CHANGED); // changed afterwards: not shown, the submission counts
    });

    const page = await admin.newPage();
    const errors = [];
    watchErrors(page, errors);

    // Ran, then changed the code: both versions, neither marked.
    let dialog = await openReport(page, `Changed ${suffix}`);
    let code = dialog.locator('.latest-solution-answer').filter({ has: page.locator('.latest-solution-kind', { hasText: 'Code' }) });
    await expect(code.locator('.latest-solution-kind small')).toHaveText('Not submitted');
    await expect(code.locator('.latest-solution-answer-score')).toContainText('0.0');
    await expect(code.locator('.saved-work-note')).toContainText('Not submitted · not marked.');
    const latest = code.locator('.saved-work-detail', { hasText: 'Latest saved code' });
    await expect(latest.locator('summary .badge')).toHaveText('Edited after the last run');
    await latest.locator('summary').click();
    await expect(latest.locator('pre')).toHaveText(CHANGED.trimEnd());
    const atRun = code.locator('.saved-work-detail', { hasText: 'Code at last run' });
    await atRun.locator('summary').click();
    await expect(atRun.locator('pre')).toHaveText(RAN.trimEnd());
    await expect(atRun).toContainText('Run checks the example tests only; it never counts.');
    await expect(dialog.locator('.latest-solution-score')).toContainText('0.0');
    await captureCard(page, dialog, testInfo, 'saved-work-ran-then-changed-card');
    await captureSurface(page, testInfo, 'saved-work-ran-then-changed', [1440, 390]);

    // Never ran: the saved code says so; the saved written approach shows on the written row.
    dialog = await openReport(page, `Typed ${suffix}`);
    code = dialog.locator('.latest-solution-answer').filter({ has: page.locator('.latest-solution-kind', { hasText: 'Code' }) });
    await expect(code.locator('.saved-work-detail summary .badge')).toHaveText('Not run');
    await expect(code.locator('.saved-work-detail', { hasText: 'Code at last run' })).toHaveCount(0);
    const writtenRow = dialog.locator('.latest-solution-answer').filter({ has: page.locator('.latest-solution-kind', { hasText: 'Written approach' }) });
    const savedWritten = writtenRow.locator('.saved-work-detail', { hasText: 'Saved written approach' });
    await savedWritten.locator('summary').click();
    await expect(savedWritten.locator('pre')).toHaveText('Keep a hash map of values seen so far.');
    await captureCard(page, dialog, testInfo, 'saved-work-not-run-card');
    await captureSurface(page, testInfo, 'saved-work-not-run', [1440, 390]);

    // Submitted: the card is as before; a later change is not shown.
    dialog = await openReport(page, `Submitted ${suffix}`);
    code = dialog.locator('.latest-solution-answer').filter({ has: page.locator('.latest-solution-kind', { hasText: 'Code' }) });
    await expect(code.locator('.submission-detail summary b')).toHaveText('Submitted code & test results');
    await expect(code.locator('.saved-work')).toHaveCount(0);
    await expect(dialog.locator('.saved-work')).toHaveCount(0);

    expect(errors).toEqual([]);
  } finally {
    for (const context of lab) await context.close();
    await admin.close();
  }
});
