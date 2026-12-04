// Change: on the finished-test page, "Leave workspace" is a quiet action at the very
// end of the page and never signs out without a confirmation (the top "Sign out" asks too).
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

test('the finished page asks before leaving and keeps "Leave workspace" quiet and last', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const candidateContext = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const page = await candidateContext.newPage();
  watchErrors(page, errors);
  try {
    const suffix = unique();
    const assessment = await createAssessment(admin.request, {
      title: `Leave confirmation ${suffix}`,
      duration_minutes: 30,
      join_code: `LEAVE-${suffix}`,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    });
    const { credentials } = await joinAs(candidateContext.request, assessment.join_code);
    const finished = await api(candidateContext.request, 'POST', '/candidate/finalize');
    expect(finished.status).toBe(200);
    expect(finished.body.status).toBe('completed');

    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'You showed up. You solved.', exact: true })).toBeVisible();

    // Quiet: a plain text action, not a filled button, placed after everything else.
    const leave = page.getByRole('button', { name: 'Leave workspace', exact: true });
    await expect(leave).toBeVisible();
    await expect(leave).not.toHaveClass(/btn-primary|btn\b/);
    await expect(page.getByRole('button', { name: 'Request to continue', exact: true })).toBeVisible();
    const order = await page.evaluate(() => {
      const card = document.querySelector('.completion-card');
      const items = [...card.querySelectorAll('.resume-request, .completion-signoff, .completion-leave')];
      return items.map((el) => el.className.split(' ')[0]);
    });
    expect(order).toEqual(['resume-request', 'completion-signoff', 'completion-leave']);
    const style = await leave.evaluate((el) => {
      const s = getComputedStyle(el);
      return { background: s.backgroundColor, color: s.color, weight: s.fontWeight, size: parseFloat(s.fontSize) };
    });
    expect(style.background).toMatch(/rgba\(0, 0, 0, 0\)|transparent/);
    expect(style.size).toBeLessThanOrEqual(13.5);
    // Nothing on the page is focused by default; the request form stays the main action.
    expect(await leave.evaluate((el) => el === document.activeElement)).toBe(false);
    await captureSurface(page, testInfo, 'completion-leave-page', [1440, 1280, 390, 360]);

    // 1. Clicking it only asks. "Stay on this page" keeps the candidate signed in.
    await leave.click();
    let dialog = page.getByRole('dialog', { name: 'Leave the workspace?' });
    await expect(dialog).toBeVisible();
    await expect(dialog).toContainText('Your submitted answers are safe.');
    await expect(dialog).toContainText('same assessment code, roll number and PIN');
    // The safe choice has focus, so Enter never signs out by accident.
    expect(await page.evaluate(() => document.activeElement?.getAttribute('aria-label'))).toBe('Close dialog');
    await captureSurface(page, testInfo, 'completion-leave-dialog', [1440, 390]);
    await dialog.getByRole('button', { name: 'Stay on this page', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    await expect(page.getByRole('heading', { name: 'You showed up. You solved.', exact: true })).toBeVisible();
    expect((await api(candidateContext.request, 'GET', '/session')).body.role).toBe('candidate');

    // 2. Escape and the close button also keep the candidate here.
    await leave.click();
    await expect(dialog).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await leave.click();
    await dialog.getByRole('button', { name: 'Close dialog', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect((await api(candidateContext.request, 'GET', '/session')).body.role).toBe('candidate');

    // 3. The top "Sign out" asks the same question.
    await page.locator('.entry-nav').getByRole('button', { name: 'Sign out', exact: true }).click();
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: 'Stay on this page', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect((await api(candidateContext.request, 'GET', '/session')).body.role).toBe('candidate');

    // 4. With a request to continue pending, the dialog says so before leaving.
    await page.getByRole('textbox', { name: 'Reason for your request' }).fill('My browser closed during the coding round by mistake.');
    await page.getByRole('button', { name: 'Request to continue', exact: true }).click();
    await expect(page.getByText('Your request to continue is with the placement team.')).toBeVisible();
    await leave.click();
    dialog = page.getByRole('dialog', { name: 'Leave the workspace?' });
    await expect(dialog).toContainText('Your request to continue is still with the placement team');

    // 5. Confirming signs out and returns to the entry page; the session is gone.
    await dialog.getByRole('button', { name: 'Leave workspace', exact: true }).click();
    await expect(page.getByLabel('Assessment code')).toBeVisible();
    expect((await api(candidateContext.request, 'GET', '/session')).body.role).toBe(null);

    // 6. Signing in again with the same details returns to the finished page.
    const rejoin = await api(candidateContext.request, 'POST', '/candidate/join', credentials);
    expect(rejoin.status).toBe(200);
    expect(rejoin.body.status).toBe('completed');
    await page.goto('/');
    await expect(page.getByRole('heading', { name: 'You showed up. You solved.', exact: true })).toBeVisible();
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
    await candidateContext.close();
  }
});
