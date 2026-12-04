// Change: written answers from many candidates are graded through a paced queue;
// the administrator sees the pace, the parallel requests in use and any pause the
// AI provider asked for. (The QA server mocks only the provider's HTTP.)
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const ANSWER = 'Use a hash map from value to index while scanning nums once.\nFor each value check whether target - value was seen.\nO(n) time and O(n) space; handles duplicates and negatives.';

test('the grading panel shows the queue pace and a provider pause', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(180_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const page = await admin.newPage();
  watchErrors(page, errors);
  const contexts = [];
  try {
    await admin.request.post('/__qa__/written-pause?seconds=0');
    const suffix = unique();
    const assessment = await createAssessment(admin.request, {
      title: `Written pace ${suffix}`, duration_minutes: 30, join_code: `PACE-${suffix}`, allow_written: true,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    });
    // Three candidates finish at the same moment with written answers.
    for (let i = 0; i < 3; i += 1) {
      const context = await browser.newContext({ baseURL });
      contexts.push(context);
      await joinAs(context.request, assessment.join_code);
      const sent = await api(context.request, 'POST', '/candidate/written-submissions', { problem_id: 'two-sum', text: ANSWER, idempotency_key: `pace-${suffix}-${i}` });
      expect(sent.status).toBe(202);
      expect((await api(context.request, 'POST', '/candidate/finalize')).status).toBe(200);
    }
    await expect.poll(async () => (await api(admin.request, 'GET', `/admin/written/queue?assessment_id=${assessment.id}`)).body.counts?.completed || 0,
      { timeout: 90_000 }).toBe(3);

    await page.goto('/');
    await page.getByRole('button', { name: 'Reports & insights', exact: true }).click();
    await page.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(assessment.id);
    const panel = page.locator('.grading-panel').filter({ has: page.getByRole('heading', { name: 'Written-answer grading' }) });
    await expect(panel).toBeVisible();
    await expect(panel.locator('.grading-stats')).toContainText('3 graded');
    const pace = panel.locator('.grading-pace');
    await expect(pace).toContainText('3 answers graded in the last 10 min');
    // The workers publish the parallel requests they allow themselves (refreshed every few seconds).
    await expect(pace).toContainText(/\d+ of \d+ parallel graders in use/, { timeout: 60_000 });
    await captureSurface(page, testInfo, 'written-pace', [1440, 390]);

    // The provider asks for a pause: the panel says so; nothing is lost.
    expect((await admin.request.post('/__qa__/written-pause?seconds=120')).status()).toBe(200);
    const queue = (await api(admin.request, 'GET', `/admin/written/queue?assessment_id=${assessment.id}`)).body;
    expect(queue.provider_paused_until).toBeGreaterThan(Date.now() / 1000);
    expect(queue.provider_note).toContain('429');
    await expect(pace).toContainText('The AI provider asked us to slow down.', { timeout: 30_000 });
    await expect(pace).toContainText(/Grading resumes in \d+ s on its own; every answer stays queued/);
    await captureSurface(page, testInfo, 'written-pace-paused', [1440, 390]);
    expect(errors).toEqual([]);
  } finally {
    await admin.request.post('/__qa__/written-pause?seconds=0');
    await admin.close();
    for (const context of contexts) await context.close();
  }
});
