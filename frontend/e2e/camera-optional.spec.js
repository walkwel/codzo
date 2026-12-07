// Change: the camera is optional by default. A candidate can start without turning
// it on; only an administrator's "Required" makes it strict.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

function body(suffix, proctoring) {
  return {
    title: `Camera rule ${suffix}`,
    duration_minutes: 40,
    join_code: `CAM-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
    proctoring: { lockdown: false, single_monitor: false, ...proctoring },
    ready_page: { headline: 'Camera check' },
  };
}

test('the camera is optional by default and strict only when the administrator requires it', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const adminPage = await admin.newPage();
  watchErrors(adminPage, errors, 'admin: ');
  // A lab desktop: no camera permission and no camera device.
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  try {
    // 1. The assessment editor offers Optional (default) and Required (strict).
    await adminPage.goto('/');
    await adminPage.getByRole('button', { name: 'Create assessment', exact: true }).first().click();
    const dialog = adminPage.getByRole('dialog', { name: 'Create an opportunity' });
    await dialog.getByLabel('Assessment title').fill(`Editor defaults ${unique()}`);
    await dialog.getByRole('tab', { name: /Secure window/ }).click();
    const rules = dialog.getByRole('radiogroup', { name: 'Camera' });
    await expect(rules.getByRole('radio', { name: /Optional/ })).toBeChecked();
    await expect(rules.locator('label.active')).toContainText('Default');
    await expect(rules.locator('label').filter({ hasText: 'Required' })).toContainText('Strict');
    await expect(rules).not.toContainText('When available');
    await captureSurface(adminPage, testInfo, 'camera-editor-default', [1440, 1024, 390]);
    await dialog.getByRole('button', { name: 'Close dialog' }).click();

    // 2. An assessment whose policy does not mention the camera gets the default.
    const suffix = unique();
    const optional = await createAssessment(admin.request, body(suffix, {}));
    expect(optional.proctoring.camera).toBe('optional');
    await joinAs(lab.request, optional.join_code);
    await candidate.goto('/');
    await expect(candidate.getByRole('heading', { name: 'System check', exact: true })).toBeVisible();
    await expect(candidate.getByText('Camera · optional', { exact: true })).toBeVisible();
    const start = candidate.getByRole('button', { name: 'Start assessment', exact: true });
    await candidate.getByRole('checkbox', { name: /I will complete this assessment on my own/ }).check();
    await expect(start).toBeEnabled();
    await expect(candidate.getByText(/Still needed/)).toHaveCount(0);
    await captureSurface(candidate, testInfo, 'camera-optional-ready-page', [1440, 390]);
    await start.click();
    await expect(candidate.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible();
    const attempt = (await api(lab.request, 'GET', '/candidate/attempt')).body;
    expect(attempt.status).toBe('in_progress');

    // 3. The live monitor shows who started without a camera, as information.
    const board = (await api(admin.request, 'GET', `/admin/monitor?assessment_id=${optional.id}`)).body;
    const row = board.candidates.find((r) => r.id === attempt.id);
    expect(row.camera_mode).toBe('optional');
    expect(row.camera_missing).toBe(true);
    const detail = (await api(admin.request, 'GET', `/admin/monitor/${attempt.id}`)).body;
    const started = detail.events.find((e) => e.kind === 'camera_unavailable');
    expect(started.severity).toBe('info');
    await adminPage.getByRole('button', { name: 'Live monitor', exact: true }).click();
    await adminPage.getByRole('combobox', { name: 'Choose assessment to monitor' }).selectOption(optional.id);
    await expect(adminPage.locator('.camera-bar')).toContainText('Camera · Optional');
    await expect(adminPage.locator('.camera-bar')).toContainText('1 candidate started without a camera');
    await adminPage.getByRole('button', { name: 'Camera access', exact: true }).click();
    const access = adminPage.getByRole('dialog', { name: 'Camera access' });
    await expect(access.getByRole('radio', { name: /Optional/ })).toBeChecked();
    await expect(access).toContainText('Choose “Required” to make the camera strict.');
    await captureSurface(adminPage, testInfo, 'camera-access-optional', [1440, 390]);
    await access.getByRole('button', { name: 'Close', exact: true }).click();

    // 4. "Required" is still strict: the same computer cannot start.
    await candidate.context().clearCookies();
    const strict = await createAssessment(admin.request, body(unique(), { camera: 'required' }));
    await joinAs(lab.request, strict.join_code);
    await candidate.goto('/');
    await expect(candidate.getByRole('heading', { name: 'System check', exact: true })).toBeVisible();
    await candidate.getByRole('checkbox', { name: /I will complete this assessment on my own/ }).check();
    await candidate.getByRole('checkbox', { name: /periodic camera photos/ }).check();
    await expect(candidate.getByRole('button', { name: 'Start assessment', exact: true })).toBeDisabled();
    await expect(candidate.getByText(/Still needed: camera/)).toBeVisible();
    const refused = await api(lab.request, 'POST', '/candidate/start', { accept: true, consents: { rules: true, camera: true }, client: { camera_ready: false } });
    expect(refused.status).toBe(422);
    expect(refused.body.detail).toContain('camera is required');
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
    await lab.close();
  }
});
