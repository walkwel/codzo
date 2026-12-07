// Change: an archived question in the aptitude and technical bank can be deleted for good.
// Active questions keep only Archive and Edit; a question a draft assessment still uses is refused.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, unique, watchErrors } from './helpers.js';

async function makeQuestion(request, prompt) {
  const made = await api(request, 'POST', '/admin/aptitude/questions', {
    category: 'Quantitative aptitude', difficulty: 'Easy', prompt, options: ['10', '20', '30', '40'], correct_index: 1,
  });
  expect(made.status, JSON.stringify(made.body)).toBe(201);
  return made.body;
}

test('archived questions can be deleted; active ones and ones a draft uses cannot', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const loose = await makeQuestion(admin.request, `Delete me ${suffix}: what is 4 x 5?`);
  const used = await makeQuestion(admin.request, `Kept by a draft ${suffix}: what is 2 x 10?`);
  const active = await makeQuestion(admin.request, `Still active ${suffix}: what is 5 x 4?`);
  await createAssessment(admin.request, {
    title: `Draft using a question ${suffix}`, duration_minutes: 40,
    sets: [{ name: 'Set A', problems: [], aptitude: [] }],
    rounds: { aptitude: { enabled: true, duration_minutes: 10, same_for_all_sets: true, questions: [{ question_id: used.id, marks: 1 }] },
              coding: { enabled: false, duration_minutes: 30 } },
    proctoring: { lockdown: false, single_monitor: false, camera: 'off' }, ready_page: {},
  }, { publish: false });
  for (const q of [loose, used]) expect((await api(admin.request, 'POST', `/admin/aptitude/questions/${q.id}/archive`)).status).toBe(200);

  const page = await admin.newPage();
  watchErrors(page, errors, 'admin: ');
  try {
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Aptitude and technical bank', exact: true }).click();
    const card = (text) => page.locator('.bank-card').filter({ hasText: text });
    // Active questions: Archive and Edit only, as before.
    await page.getByPlaceholder('Search questions or options…').fill(suffix);
    await expect(card(`Still active ${suffix}`)).toBeVisible();
    await expect(card(`Still active ${suffix}`).getByRole('button', { name: 'Archive question' })).toBeVisible();
    await expect(card(`Still active ${suffix}`).getByRole('button', { name: 'Edit' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Delete question' })).toHaveCount(0);

    // The archived section: Restore, Delete and Edit.
    await page.getByRole('button', { name: 'Archived', exact: true }).click();
    await expect(card(`Delete me ${suffix}`)).toBeVisible();
    await expect(card(`Delete me ${suffix}`).getByRole('button', { name: 'Restore question' })).toBeVisible();
    await expect(page.locator('.bank-card').filter({ hasText: suffix }).getByRole('button', { name: 'Delete question' })).toHaveCount(2);
    await captureSurface(page, testInfo, 'aptitude-archived-delete', [1440, 1024, 390, 360]);

    // Delete: the dialog shows the question and says what is (not) affected.
    await card(`Delete me ${suffix}`).getByRole('button', { name: 'Delete question' }).click();
    const dialog = page.getByRole('dialog', { name: 'Delete question permanently?' });
    await expect(dialog).toContainText(`Delete me ${suffix}`);
    await expect(dialog).toContainText("candidates' answers and scores are not affected");
    await captureSurface(page, testInfo, 'aptitude-delete-dialog', [1440, 390]);
    await dialog.getByRole('button', { name: 'Delete permanently' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(card(`Delete me ${suffix}`)).toHaveCount(0);
    expect((await api(admin.request, 'GET', `/admin/aptitude/questions/${loose.id}`)).status).toBe(404);

    // A question a draft still uses: refused, with the draft's name; nothing is removed.
    await card(`Kept by a draft ${suffix}`).getByRole('button', { name: 'Delete question' }).click();
    await page.getByRole('dialog', { name: 'Delete question permanently?' }).getByRole('button', { name: 'Delete permanently' }).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText(`still used by the draft assessment “Draft using a question ${suffix}”`);
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
    await expect(card(`Kept by a draft ${suffix}`)).toBeVisible();
    expect((await api(admin.request, 'GET', `/admin/aptitude/questions/${used.id}`)).status).toBe(200);

    // Restore still brings an archived question back, as before.
    await card(`Kept by a draft ${suffix}`).getByRole('button', { name: 'Restore question' }).click();
    await expect(card(`Kept by a draft ${suffix}`)).toHaveCount(0);
    await page.getByRole('button', { name: 'Archived', exact: true }).click();
    await expect(card(`Kept by a draft ${suffix}`)).toBeVisible();
    await expect(card(`Kept by a draft ${suffix}`).getByRole('button', { name: 'Delete question' })).toHaveCount(0);
    // The draft's refusal is a 409 by design.
    expect(errors.filter((e) => !/409/.test(e))).toEqual([]);
  } finally {
    await admin.close();
  }
});
