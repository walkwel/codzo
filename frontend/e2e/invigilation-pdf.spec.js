import { readFile } from 'node:fs/promises';
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const PDF_ROUTE = '**/api/platform/admin/reports.pdf?*';

test('Reports & insights downloads the invigilation PDF of the chosen assessment', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const admin = await adminContext(browser, baseURL);
  try {
    const suffix = unique();
    const assessment = await createAssessment(admin.request, {
      title: `Invigilation ${suffix}`, duration_minutes: 45, allow_written: true,
      sets: [{ name: 'Campus', problems: [{ problem_id: 'two-sum', points: 50 }] }],
      proctoring: { lockdown: false, camera: 'off', screen: 'off' },
    });
    const candidate = await browser.newContext({ baseURL });
    try {
      await joinAs(candidate.request, assessment.join_code, { name: `PDF Candidate ${suffix}` });
      const submitted = await api(candidate.request, 'POST', '/candidate/submissions', {
        problem_id: 'two-sum', language: 'python', mode: 'submit', idempotency_key: `pdf-${suffix}`,
        code: 'def two_sum(nums, target):\n    seen = {}\n    for i, value in enumerate(nums):\n'
          + '        if target - value in seen:\n            return [seen[target - value], i]\n'
          + '        seen[value] = i\n    return []\n',
      });
      expect(submitted.status, JSON.stringify(submitted.body)).toBeLessThan(300);
    } finally {
      await candidate.close();
    }

    const page = await admin.newPage();
    const errors = [];
    watchErrors(page, errors);
    await page.goto('/');
    await page.getByRole('button', { name: 'Reports & insights', exact: true }).first().click();
    const pdfButton = page.locator('.tip-target button');
    await expect(pdfButton).toHaveText('Invigilation PDF');
    // One assessment at a time: the button waits for a choice and says so.
    await expect(pdfButton).toBeDisabled();
    await expect(page.locator('.tip-target')).toHaveAttribute('title', 'Choose an assessment to download its PDF');
    await captureSurface(page, testInfo, 'invigilation-pdf-choose', [1440, 390]);

    await page.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(assessment.id);
    await expect(pdfButton).toBeEnabled();
    await expect(page.locator('.tip-target')).toHaveAttribute('title', /code and written approach/);

    // While the server prepares the file the button says so and can't be pressed again.
    await page.route(PDF_ROUTE, async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 1200));
      await route.continue();
    });
    const downloading = page.waitForEvent('download');
    await pdfButton.click();
    await expect(pdfButton).toHaveText('Preparing PDF…');
    await expect(pdfButton).toBeDisabled();
    const download = await downloading;
    await page.unroute(PDF_ROUTE);
    expect(download.suggestedFilename()).toMatch(
      new RegExp(`^walkwel-invigilation-invigilation-${suffix.toLowerCase()}-\\d{8}-\\d{4}\\.pdf$`),
    );
    const pdf = await readFile(await download.path());
    expect(pdf.subarray(0, 5).toString('latin1')).toBe('%PDF-');
    expect(pdf.length).toBeGreaterThan(10_000);
    await expect(pdfButton).toHaveText('Invigilation PDF');
    await expect(pdfButton).toBeEnabled();
    await captureSurface(page, testInfo, 'invigilation-pdf-ready', [1440, 390]);

    // The server's reason shows in the page's alert (here: another PDF is being prepared).
    await page.route(PDF_ROUTE, (route) => route.fulfill({
      status: 429, contentType: 'application/json',
      body: JSON.stringify({ detail: 'A PDF is already being prepared. Try again in a minute.' }),
    }));
    await pdfButton.click();
    await expect(page.getByRole('alert')).toContainText('A PDF is already being prepared. Try again in a minute.');
    await page.unroute(PDF_ROUTE);
    // Changing the filters clears it.
    await page.getByRole('combobox', { name: 'Filter by status' }).selectOption('in_progress');
    await expect(page.getByRole('alert')).toHaveCount(0);

    expect(errors.filter((line) => !line.includes('429'))).toEqual([]);
  } finally {
    await admin.close();
  }
});
