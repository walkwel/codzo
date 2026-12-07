// Change: the candidate sees a live count of the secure-window violations made so far
// ("2 / 3") in both round headers and on the break between rounds, so they know how close
// an automatic submission is. The server owns the count; the page only shows it.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const WIDTHS = [1440, 1280, 1024, 820, 412, 390, 360];

// The candidate's webcam: a painted canvas stream (the same stand-in rounds.spec.js uses). The
// camera matters here because its header chip shares the narrow header with the violation count.
function paintedCamera() {
  const original = navigator.mediaDevices?.getUserMedia?.bind(navigator.mediaDevices);
  if (!original) return;
  navigator.mediaDevices.getUserMedia = async (constraints) => {
    if (!constraints?.video) return original(constraints);
    const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 480 });
    const g = canvas.getContext('2d');
    setInterval(() => {
      g.fillStyle = '#1c2675';
      g.fillRect(0, 0, 640, 480);
    }, 100);
    return canvas.captureStream(10);
  };
}

// Ready page: accept every consent (waiting for the page to render them first), turn the
// camera on when the assessment has one, then start.
async function startAssessment(candidate, { camera = false } = {}) {
  await candidate.goto('/');
  const consents = candidate.locator('.consents input[type=checkbox]');
  await consents.first().waitFor();
  for (const box of await consents.all()) await box.check();
  if (camera) {
    await candidate.getByRole('button', { name: 'Enable camera', exact: true }).click();
    await expect(candidate.locator('.camera-preview')).toBeVisible();
  }
  await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
}

// Leaving full screen opens the countdown; returning closes it. Each one is a violation.
async function breakAndRestore(candidate) {
  await candidate.evaluate(() => document.exitFullscreen());
  await expect(candidate.locator('.lock-overlay')).toBeVisible();
  return async () => {
    await candidate.getByRole('button', { name: 'Return to secure window', exact: true }).click();
    await expect(candidate.locator('.lock-overlay')).toHaveCount(0);
  };
}

test('the candidate sees a live violation count in both rounds and between them', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const questionIds = [];
  for (const [prompt, options, correct] of [
    ['What is 15% of 240?', ['32', '34', '36', '38'], 2],
    ['Next in the series 2, 6, 12, 20, ?', ['28', '30', '32', '36'], 1],
  ]) {
    const made = await api(admin.request, 'POST', '/admin/aptitude/questions', {
      category: 'Quantitative aptitude', prompt: `${prompt} (${suffix})`, options, correct_index: correct,
      difficulty: 'Medium', explanation: `Worked solution ${suffix}.`,
    });
    expect(made.status, JSON.stringify(made.body)).toBeLessThan(300);
    questionIds.push(made.body.id);
  }
  const assessment = await createAssessment(admin.request, {
    title: `Violation counter ${suffix}`,
    duration_minutes: 40,
    join_code: `VIO-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: {
      aptitude: { enabled: true, duration_minutes: 10, same_for_all_sets: true, questions: questionIds.map((id) => ({ question_id: id, marks: 1 })) },
      coding: { enabled: true, duration_minutes: 25 },
    },
    proctoring: { lockdown: true, grace_seconds: 15, max_violations: 3, camera: 'required', screen: 'off', block_clipboard: false,
                  single_monitor: false, chromium_only: false, single_session: true },
    ready_page: {},
  });

  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 }, permissions: ['camera'] });
  await lab.addInitScript(paintedCamera);
  const candidate = await lab.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  try {
    await joinAs(lab.request, assessment.join_code);
    await startAssessment(candidate, { camera: true });
    await expect(candidate.locator('.question-card')).toBeVisible({ timeout: 20_000 });
    expect(await candidate.evaluate(() => Boolean(document.fullscreenElement))).toBe(true);

    // 1. Aptitude round: the count starts at zero, calm.
    const header = candidate.locator('.candidate-header .violation-chip');
    await expect(header).toContainText('0 / 3');
    await expect(header).toHaveClass(/\bok\b/);
    await expect(header).toHaveAttribute('title', /0 of 3 violations used/);
    await captureSurface(candidate, testInfo, 'violation-counter-aptitude-0', WIDTHS);

    // 2. Each break raises it at once, and it stays on screen after the candidate returns.
    let restore = await breakAndRestore(candidate);
    await expect(header).toContainText('1 / 3');
    await restore();
    await expect(header).toContainText('1 / 3');
    await expect(header).toHaveClass(/\bwarn\b/);
    await captureSurface(candidate, testInfo, 'violation-counter-aptitude-1', WIDTHS);
    restore = await breakAndRestore(candidate);
    await expect(header).toContainText('2 / 3');
    await restore();
    restore = await breakAndRestore(candidate);
    await expect(header).toContainText('3 / 3');
    await expect(candidate.locator('.lock-card')).toContainText('Final warning');
    await restore();

    // 3. At the limit it turns to a final warning: the next break submits the test.
    await expect(header).toHaveClass(/\bfinal\b/);
    await expect(header).toHaveAttribute('title', /Final warning: 3 of 3 violations used/);
    await captureSurface(candidate, testInfo, 'violation-counter-aptitude-3', WIDTHS);

    // 4. The count belongs to the whole attempt: it is still shown between the rounds ...
    await candidate.getByRole('button', { name: 'Submit round', exact: true }).first().click();
    await candidate.getByRole('dialog', { name: 'Submit the aptitude round?' }).getByRole('button', { name: 'Submit round', exact: true }).click();
    const between = candidate.locator('.transition-card .violation-chip');
    await expect(between).toBeVisible();
    await expect(between).toContainText('3 / 3');
    await captureSurface(candidate, testInfo, 'violation-counter-between-rounds', WIDTHS);

    // 5. ... and in the coding round's header.
    await candidate.getByRole('button', { name: /Begin coding round/ }).click();
    await expect(candidate.getByRole('textbox', { name: 'Python solution editor' })).toBeVisible({ timeout: 60_000 });
    await candidate.getByRole('dialog', { name: 'Coding round tour' }).getByRole('button', { name: 'Skip tour', exact: true }).click();
    await expect(candidate.getByRole('dialog', { name: 'Coding round tour' })).toHaveCount(0);
    const coding = candidate.locator('.candidate-header .violation-chip');
    await expect(coding).toContainText('3 / 3');
    await expect(coding).toHaveClass(/\bfinal\b/);
    await captureSurface(candidate, testInfo, 'violation-counter-coding', WIDTHS);

    // 6. The number on screen is the server's own count. (No reload here: reloading the test
    // page is itself a violation, and a fourth would submit the test.)
    expect((await (await candidate.request.get('/api/platform/candidate/attempt')).json()).flow.violations).toBe(3);
    expect(errors.filter((e) => !/409|422/.test(e))).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});

test('there is no violation count when the secure window is off', async ({ browser, baseURL }) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  const assessment = await createAssessment(admin.request, {
    title: `No secure window ${suffix}`,
    duration_minutes: 40,
    join_code: `OFF-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
    proctoring: { lockdown: false, single_monitor: false, camera: 'off' },
    ready_page: {},
  });
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  try {
    await joinAs(lab.request, assessment.join_code);
    await startAssessment(candidate);
    await expect(candidate.getByRole('textbox', { name: 'Python solution editor' })).toBeVisible({ timeout: 60_000 });
    await expect(candidate.locator('.violation-chip')).toHaveCount(0);
  } finally {
    await lab.close();
    await admin.close();
  }
});
