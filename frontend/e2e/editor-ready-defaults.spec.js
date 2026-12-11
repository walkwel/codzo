// The editor's Ready page shows what candidates will see. The server fills every blank
// ready-page field with the default text, so the editor shows those defaults too, rather
// than empty fields that suggest candidates get no instructions.
import { test, expect } from '@playwright/test';
import { adminContext, api, createAssessment, hasAdmin, joinAs, unique } from './helpers.js';

const FIRST_DO = 'Use a laptop or desktop with a stable internet connection and a charged battery.';
const DECLARATION = 'I will complete this assessment on my own, follow these rules, and accept that leaving the secure window may submit my test automatically.';

test('blank ready-page fields show the default text candidates will see', async ({ browser, baseURL }) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  try {
    // Only a headline: the server stores the other fields blank.
    const draft = await createAssessment(admin.request, {
      title: `Ready defaults ${suffix}`, duration_minutes: 40,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
      rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
      proctoring: { lockdown: false, single_monitor: false, camera: 'off' },
      ready_page: { headline: `Welcome ${suffix}` },
    }, { publish: false });
    expect(draft.ready_page.dos).toEqual([]);
    expect(draft.ready_page.declaration).toBe('');

    const page = await admin.newPage();
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ has: page.getByRole('heading', { name: draft.title, exact: true }) });
    await card.getByRole('button', { name: 'Edit', exact: true }).click();
    const editor = page.getByRole('dialog', { name: 'Edit your assessment' });
    await editor.getByRole('tab', { name: /Ready page/ }).click();
    await expect(editor.getByLabel('Headline')).toHaveValue(`Welcome ${suffix}`);
    await expect(editor.getByRole('textbox', { name: 'Do this 1', exact: true })).toHaveValue(FIRST_DO);
    await expect(editor.getByLabel('Declaration the candidate accepts')).toHaveValue(DECLARATION);
    await expect(editor.locator('.ready-preview')).toContainText(FIRST_DO);
    await editor.getByRole('button', { name: 'Close dialog' }).click();

    // The candidate sees the same text.
    expect((await api(admin.request, 'POST', `/admin/assessments/${draft.id}/publish`)).status).toBe(200);
    await joinAs(lab.request, draft.join_code);
    const candidate = await lab.newPage();
    await candidate.goto('/');
    await expect(candidate.getByText(FIRST_DO)).toBeVisible();
    await expect(candidate.getByText(DECLARATION)).toBeVisible();
  } finally {
    await lab.close();
    await admin.close();
  }
});
