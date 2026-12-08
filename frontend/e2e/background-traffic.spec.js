// Change: each candidate's browser sends less background traffic, so one server carries a
// 700-candidate drive. The secure window reports every 30 s (10 s while an administrator
// watches live), the attempt reloads once a minute or as soon as a heartbeat shows that it
// changed, drafts save after a 4-second pause (at most 25 s apart while typing, and a second
// after each change in the round's last 30 s), and the end of the coding round moves on by itself.
import { test, expect } from '@playwright/test';
import { adminContext, api, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const SECOND = 1000;

function codingAssessment(request, suffix) {
  return createAssessment(request, {
    title: `Background traffic ${suffix}`,
    duration_minutes: 40,
    join_code: `BGT-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
    proctoring: { lockdown: false, single_monitor: false, camera: 'off' },
    ready_page: {},
  });
}

// Every candidate API request the page sends, with when it was sent.
function recordRequests(page) {
  const sent = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith('/api/platform/candidate/')) sent.push({ at: Date.now(), method: request.method(), path: path.slice('/api/platform'.length) });
  });
  return {
    beats: () => sent.filter((r) => r.method === 'POST' && r.path === '/candidate/heartbeat').map((r) => r.at),
    reloads: () => sent.filter((r) => r.method === 'GET' && r.path === '/candidate/attempt').map((r) => r.at),
    saves: () => sent.filter((r) => r.method === 'PUT' && r.path.endsWith('/draft')).map((r) => r.at),
  };
}

async function startCoding(candidate) {
  await candidate.goto('/');
  const consents = candidate.locator('.consents input[type=checkbox]');
  await consents.first().waitFor();
  for (const box of await consents.all()) await box.check();
  await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
  const editor = candidate.getByRole('textbox', { name: 'Python solution editor' });
  await expect(editor).toBeVisible({ timeout: 60_000 });
  const tour = candidate.getByRole('dialog', { name: 'Coding round tour' });
  await tour.waitFor({ timeout: 5_000 }).then(() => candidate.keyboard.press('Escape')).catch(() => {});
  await expect(tour).toHaveCount(0);
  return editor;
}

const between = (value, low, high) => {
  expect(value).toBeGreaterThanOrEqual(low);
  expect(value).toBeLessThanOrEqual(high);
};

test('the secure window reports every 30 s and the attempt reloads only when it changed', async ({ browser, baseURL }) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  test.setTimeout(240_000);
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  const assessment = await codingAssessment(admin.request, suffix);
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  const errors = [];
  watchErrors(candidate, errors);
  const traffic = recordRequests(candidate);
  try {
    const { attempt } = await joinAs(lab.request, assessment.join_code);
    await startCoding(candidate);

    // A first report at once, the next after 10 s, then every 30 s (before: every 10-11.5 s).
    await expect.poll(() => traffic.beats().length, { timeout: 60_000, intervals: [1000] }).toBeGreaterThanOrEqual(3);
    const [first, second, third] = traffic.beats();
    between(second - first, 9 * SECOND, 13 * SECOND);
    between(third - second, 29 * SECOND, 33 * SECOND);
    // No periodic reload of the attempt meanwhile (before: every 15 s), only a safety
    // reload about a minute after the attempt was last loaded.
    expect(traffic.reloads().filter((at) => at > first + 2 * SECOND)).toEqual([]);
    await expect.poll(() => traffic.reloads().filter((at) => at > first + 2 * SECOND).length, { timeout: 40_000, intervals: [500] }).toBeGreaterThanOrEqual(1);
    const safety = traffic.reloads().find((at) => at > first + 2 * SECOND);
    between(safety - first, 55 * SECOND, 80 * SECOND);

    // The placement team adds time: the next heartbeat shows the new deadline and the page
    // reloads the attempt straight after it.
    const extended = await api(admin.request, 'POST', `/admin/candidates/${attempt.id}/extend`, { minutes: 10, reason: 'Power cut in the lab' });
    expect(extended.status, JSON.stringify(extended.body)).toBe(200);
    const asked = Date.now();
    await expect.poll(() => traffic.reloads().filter((at) => at > asked).length, { timeout: 40_000, intervals: [500] }).toBeGreaterThanOrEqual(1);
    const reload = traffic.reloads().find((at) => at > asked);
    const report = traffic.beats().filter((at) => at > asked && at <= reload).pop();
    expect(report, 'a heartbeat came before the reload').toBeDefined();
    expect(reload - report).toBeLessThan(3 * SECOND);
    expect(await candidate.evaluate(() => document.body.innerText)).toContain('Two Sum');

    // Watched live: once the page learns of it, it reports every 10 s.
    expect((await api(admin.request, 'POST', `/admin/candidates/${attempt.id}/watch`, { seconds: 120 })).status).toBe(200);
    const watched = Date.now();
    await expect.poll(() => traffic.beats().filter((at) => at > watched).length, { timeout: 70_000, intervals: [1000] }).toBeGreaterThanOrEqual(3);
    const live = traffic.beats().filter((at) => at > watched);
    expect(live[1] - live[0]).toBeLessThan(12.5 * SECOND);
    expect(live[2] - live[1]).toBeLessThan(12.5 * SECOND);
    expect(errors).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});

test('drafts save after a pause, every second near the end, and the round end moves on by itself', async ({ browser, baseURL }) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  test.setTimeout(240_000);
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  const assessment = await codingAssessment(admin.request, suffix);
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  const errors = [];
  watchErrors(candidate, errors);
  const traffic = recordRequests(candidate);
  // The page's view of the server clock, moved forward so the round's last seconds arrive
  // without a 30-minute wait. The server itself keeps its own time and accepts the saves.
  let skew = 0;
  await candidate.route('**/api/platform/candidate/**', async (route) => {
    const response = await route.fetch();
    if (!skew || !(response.headers()['content-type'] || '').includes('application/json')) return route.fulfill({ response });
    const data = await response.json();
    if (data && typeof data.server_time === 'number') data.server_time += skew;
    return route.fulfill({ response, json: data });
  });
  try {
    await joinAs(lab.request, assessment.join_code);
    const editor = await startCoding(candidate);
    const saved = candidate.getByText('All changes saved', { exact: true });

    // A short edit saves about 4 s after the typing stops (before: after 1 s).
    await editor.focus();
    await candidate.keyboard.press('ControlOrMeta+End');
    await candidate.keyboard.press('Enter');
    await candidate.keyboard.type('# draft', { delay: 40 });
    const typed = Date.now();
    await expect(candidate.getByText('Unsaved changes', { exact: true })).toBeVisible();
    await expect(saved).toBeVisible({ timeout: 15_000 });
    between(traffic.saves().find((at) => at > typed) - typed, 3.5 * SECOND, 6.5 * SECOND);

    // Typing without a pause still saves at least every 25 s.
    const began = Date.now();
    for (let i = 0; i < 24; i += 1) {
      await candidate.keyboard.type('x');
      await candidate.waitForTimeout(1_200);
    }
    const whileTyping = traffic.saves().filter((at) => at > began);
    expect(whileTyping.length, 'one save while typing continuously').toBeGreaterThanOrEqual(1);
    between(whileTyping[0] - began, 23 * SECOND, 27.5 * SECOND);
    await expect(saved).toBeVisible({ timeout: 15_000 });

    // 40 s before the end of the round (as the page sees it)...
    const state = (await api(lab.request, 'GET', '/candidate/attempt')).body;
    skew = state.flow.round_deadline - state.server_time - 40;
    const synced = Date.now();
    await candidate.evaluate(() => window.dispatchEvent(new Event('online'))); // reloads the attempt
    await expect.poll(() => traffic.reloads().filter((at) => at > synced).length, { timeout: 10_000 }).toBeGreaterThanOrEqual(1);
    const deadline = traffic.reloads().find((at) => at > synced) + 40 * SECOND;
    // ...and in the last 30 s, each change saves a second later, as before.
    await candidate.waitForTimeout(Math.max(0, deadline - 27 * SECOND - Date.now()));
    await editor.focus();
    await candidate.keyboard.type('y');
    const late = Date.now();
    await expect.poll(() => traffic.saves().filter((at) => at > late).length, { timeout: 10_000, intervals: [200] }).toBeGreaterThanOrEqual(1);
    between(traffic.saves().find((at) => at > late) - late, 0.8 * SECOND, 2.8 * SECOND);
    await expect(saved).toBeVisible();

    // Time up: editing stops, and the page reloads the attempt a few seconds later on its own
    // (spread over 2.5-5.5 s so a whole lab does not reload in the same second).
    await expect(candidate.getByText(/Time is up\. New submissions are disabled\./)).toBeVisible({ timeout: 40_000 });
    await expect.poll(() => traffic.reloads().filter((at) => at > deadline).length, { timeout: 15_000, intervals: [250] }).toBeGreaterThanOrEqual(1);
    between(traffic.reloads().find((at) => at > deadline) - deadline, 2 * SECOND, 7 * SECOND);
    expect(errors).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});
