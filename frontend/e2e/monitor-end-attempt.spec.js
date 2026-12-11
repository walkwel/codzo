// Change: "End this attempt now" in the live monitor has its own audited reason and a
// confirmation step. Before, it was disabled until a reason was typed in the "Add time"
// form above it, which nothing on screen said.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

test('an administrator ends a suspicious attempt with its own reason and a confirmation', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(180_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const adminPage = await admin.newPage();
  watchErrors(adminPage, errors, 'admin: ');
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  try {
    const assessment = await createAssessment(admin.request, {
      title: `End attempt ${suffix}`,
      duration_minutes: 40,
      join_code: `END-${suffix}`,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
      rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
      proctoring: { lockdown: false, single_monitor: false, camera: 'off' },
      ready_page: { headline: 'End attempt check' },
    });
    const { credentials } = await joinAs(lab.request, assessment.join_code);
    await candidate.goto('/');
    await candidate.getByRole('checkbox', { name: /I will complete this assessment on my own/ }).check();
    await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
    await expect(candidate.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible();

    // The live monitor: open the candidate and their actions.
    await adminPage.goto('/');
    await adminPage.getByRole('button', { name: 'Live monitor', exact: true }).first().click();
    await adminPage.getByRole('combobox', { name: 'Choose assessment to monitor' }).selectOption(assessment.id);
    await adminPage.locator('.monitor-tile').filter({ hasText: credentials.name }).click();
    const live = adminPage.getByRole('dialog', { name: credentials.name });
    await live.getByRole('button', { name: 'Actions', exact: true }).click();

    const end = live.locator('form.danger-zone');
    const endButton = end.getByRole('button', { name: 'End attempt', exact: true });
    // Waits for its own reason; the "Add time" reason no longer enables it.
    await expect(endButton).toBeDisabled();
    await live.getByRole('textbox', { name: 'Reason (audited)' }).fill('Verified power cut in lab 3');
    await expect(endButton).toBeDisabled();
    const reason = end.getByRole('textbox', { name: 'Why end it (audited)' });
    await reason.fill('Using a phone');
    await expect(endButton).toBeEnabled();

    // First click asks; "Keep going" changes nothing. On a lab desktop (1366×768) the
    // question opens below the fold, so it is scrolled into view.
    await adminPage.setViewportSize({ width: 1366, height: 768 });
    await endButton.click();
    const confirm = end.getByRole('alert');
    await expect(confirm).toContainText(`End ${credentials.name}'s attempt now?`);
    await expect(confirm.getByRole('button', { name: 'Yes, end attempt', exact: true })).toBeInViewport({ ratio: 1 });
    await expect(confirm.getByRole('button', { name: 'Keep going', exact: true })).toBeInViewport({ ratio: 1 });
    await captureSurface(adminPage, testInfo, 'monitor-end-attempt-confirm', [1440, 1024, 390]);
    await confirm.getByRole('button', { name: 'Keep going', exact: true }).click();
    await expect(end.getByRole('alert')).toHaveCount(0);
    expect((await api(lab.request, 'GET', '/candidate/attempt')).body.status).toBe('in_progress');
    // Editing the reason after asking withdraws the question.
    await endButton.click();
    await reason.fill('Using a mobile phone after two warnings');
    await expect(end.getByRole('alert')).toHaveCount(0);

    await endButton.click();
    await end.getByRole('button', { name: 'Yes, end attempt', exact: true }).click();
    await expect(live.getByText('The attempt was ended and submitted.')).toBeVisible();
    await expect(live.locator('form.danger-zone')).toHaveCount(0);  // only offered while in progress

    // The server ended it with the reason; the candidate is told.
    const detail = (await api(admin.request, 'GET', `/admin/monitor/${(await api(lab.request, 'GET', '/candidate/attempt')).body.id}`)).body;
    expect(detail.candidate.status).toBe('terminated');
    expect(detail.events.map((e) => e.detail).join(' ')).toContain('Using a mobile phone after two warnings');
    await candidate.reload();
    await expect(candidate.getByText('Your test was ended by the placement team.')).toBeVisible();
    // The candidate's page may hear "this attempt has finished" (409) once it has ended: expected.
    expect(errors.filter((e) => !(e.startsWith('candidate: ') && /status of 409/.test(e)))).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});
