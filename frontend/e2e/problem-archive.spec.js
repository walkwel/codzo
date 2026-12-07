// Change: the coding test library gets the aptitude bank's archive and delete flow.
// Active problems: Archive and Open. Archived section: Restore, Delete and Open. A problem a
// draft assessment still uses cannot be deleted.
import { readFileSync } from 'node:fs';
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, unique, watchErrors } from './helpers.js';

const EXAMPLE = JSON.parse(readFileSync(new URL('../../docs/problem-import-example.json', import.meta.url), 'utf-8'));

async function importProblem(request, id, title) {
  const made = await api(request, 'POST', '/admin/problems/import', { ...EXAMPLE, id, title });
  expect(made.status, JSON.stringify(made.body)).toBe(201);
  return { id, title };
}

test('coding problems can be archived, restored and (once archived) deleted', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique().toLowerCase();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const loose = await importProblem(admin.request, `delete-me-${suffix}`, `Delete me ${suffix}`);
  const used = await importProblem(admin.request, `kept-${suffix}`, `Kept by a draft ${suffix}`);
  await createAssessment(admin.request, {
    title: `Draft using a problem ${suffix}`, duration_minutes: 60,
    sets: [{ name: 'Set A', problems: [{ problem_id: used.id, points: 100 }] }],
  }, { publish: false });

  const page = await admin.newPage();
  watchErrors(page, errors, 'admin: ');
  try {
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Coding test library', exact: true }).click();
    await page.getByPlaceholder('Search problems…').fill(suffix);
    const row = (title) => page.locator('tr').filter({ hasText: title });

    // Active problems: Archive and Open, no Delete.
    await expect(row(loose.title)).toBeVisible();
    await expect(row(loose.title).getByRole('button', { name: `Archive ${loose.title}` })).toBeVisible();
    await expect(row(loose.title).getByRole('button', { name: `Open ${loose.title} in the problem studio` })).toBeVisible();
    await expect(page.locator('table button[title="Delete permanently"]')).toHaveCount(0);

    // Archive both from the page: they leave the active list.
    for (const p of [loose, used]) {
      await row(p.title).getByRole('button', { name: `Archive ${p.title}` }).click();
      await expect(row(p.title)).toHaveCount(0);
    }

    // The archived section: Restore, Delete and Open.
    await page.getByRole('button', { name: 'Archived', exact: true }).click();
    await expect(row(loose.title)).toBeVisible();
    await expect(row(loose.title).getByRole('button', { name: `Restore ${loose.title}` })).toBeVisible();
    await expect(page.locator('table button[title="Delete permanently"]')).toHaveCount(2);
    await captureSurface(page, testInfo, 'coding-archived-delete', [1440, 1024, 390, 360]);

    // Delete: the dialog names the problem and says what is (not) affected.
    await row(loose.title).getByRole('button', { name: `Delete ${loose.title}` }).click();
    const dialog = page.getByRole('dialog', { name: 'Delete problem permanently?' });
    await expect(dialog).toContainText(loose.title);
    await expect(dialog).toContainText("candidates' code, results and scores are not affected");
    await captureSurface(page, testInfo, 'coding-delete-dialog', [1440, 390]);
    await dialog.getByRole('button', { name: 'Delete permanently' }).click();
    await expect(dialog).toHaveCount(0);
    await expect(row(loose.title)).toHaveCount(0);
    expect((await api(admin.request, 'GET', `/admin/problems/${loose.id}`)).status).toBe(404);

    // A problem a draft still uses: refused with the draft's name; nothing is removed.
    await row(used.title).getByRole('button', { name: `Delete ${used.title}` }).click();
    await page.getByRole('dialog', { name: 'Delete problem permanently?' }).getByRole('button', { name: 'Delete permanently' }).click();
    await expect(page.getByRole('dialog').getByRole('alert')).toContainText(`still used by the draft assessment “Draft using a problem ${suffix}”`);
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click();
    await expect(row(used.title)).toBeVisible();

    // Restore brings it back to the active list, without a Delete button.
    await row(used.title).getByRole('button', { name: `Restore ${used.title}` }).click();
    await expect(row(used.title)).toHaveCount(0);
    await page.getByRole('button', { name: 'Archived', exact: true }).click();
    await expect(row(used.title)).toBeVisible();
    await expect(row(used.title).getByRole('button', { name: `Delete ${used.title}` })).toHaveCount(0);
    // The draft's refusal is a 409 by design.
    expect(errors.filter((e) => !/409/.test(e))).toEqual([]);
  } finally {
    await admin.close();
  }
});
