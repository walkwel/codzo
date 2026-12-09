// Change: the candidate's browser times each aptitude question (on screen, away from the test,
// visits). The totals ride on requests the page already sends; the admin review shows them and
// the results download has average times, coding time and the IP address.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const wait = (page, ms) => page.waitForTimeout(ms);

// The moment question n appears, checked on every animation frame (expect() retries back off to
// a second, which would make the test's own measurement late).
async function shown(page, n) {
  await page.waitForFunction((label) => document.querySelector('.question-card .question-badge')?.textContent === label,
    `Question ${n}`, { polling: 'raf', timeout: 20_000 });
  return Date.now();
}

// What the browser does when the candidate switches to another tab and back. (Playwright keeps
// every page visible and focused, so the event is dispatched with the state it reports.)
async function setHidden(page, hidden) {
  await page.evaluate((value) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => (value ? 'hidden' : 'visible') });
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => value });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
}

async function timedAssessment(request, suffix) {
  const ids = [];
  for (const [category, prompt, options, correct] of [
    ['Quantitative aptitude', 'What is 15% of 240?', ['32', '34', '36', '38'], 2],
    ['Quantitative aptitude', 'Next in the series 2, 6, 12, 20, ?', ['28', '30', '32', '36'], 1],
    ['Technical aptitude', 'Which structure is first in, first out?', ['Stack', 'Queue', 'Tree', 'Graph'], 1],
  ]) {
    const made = await api(request, 'POST', '/admin/aptitude/questions', {
      category, prompt: `${prompt} (${suffix})`, options, correct_index: correct, difficulty: 'Easy',
    });
    expect(made.status, JSON.stringify(made.body)).toBe(201);
    ids.push(made.body.id);
  }
  return createAssessment(request, {
    title: `Timed drive ${suffix}`, duration_minutes: 40, join_code: `QT-${suffix}`,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: {
      aptitude: { enabled: true, duration_minutes: 10, same_for_all_sets: true, questions: ids.map((id) => ({ question_id: id, marks: 1 })) },
      coding: { enabled: true, duration_minutes: 25 },
    },
    proctoring: { lockdown: false, camera: 'off', screen: 'off', single_monitor: false, chromium_only: false, block_clipboard: false },
    ready_page: {},
  });
}

// Signs in through the API, accepts the ready page's rules (not yet pressing Start).
async function readyCandidate(lab, page, joinCode) {
  const joined = await joinAs(lab.request, joinCode);
  await page.goto('/');
  const consents = page.locator('.consents input[type=checkbox]');
  await consents.first().waitFor();
  for (const box of await consents.all()) await box.check();
  return joined;
}

test('aptitude questions are timed without extra requests, and the admin sees the times', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const assessment = await timedAssessment(admin.request, suffix);
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  const page = await admin.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  watchErrors(page, errors, 'admin: ');
  // Every request the candidate's page makes during the round, with its body.
  const requests = [];
  let recording = false;
  candidate.on('request', (request) => {
    const url = new URL(request.url());
    if (recording && url.pathname.startsWith('/api/platform/candidate/')) {
      requests.push({ method: request.method(), path: url.pathname.replace('/api/platform', ''), body: request.postData() || '' });
    }
  });
  try {
    const { attempt, credentials } = await readyCandidate(lab, candidate, assessment.join_code);
    recording = true;
    const started = Date.now();
    await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
    const card = candidate.locator('.question-card');
    const t0 = await shown(candidate, 1);

    // Question 1: about 4 s, then an answer.
    await wait(candidate, 4000);
    await candidate.locator('.option').nth(2).click();
    await expect(candidate.locator('.save-pill')).toHaveText(/Saved/);
    await candidate.locator('.next-button').click();
    const t2 = Date.now();
    await expect(card.locator('.question-badge')).toHaveText('Question 2');

    // Question 2: 2 s, about 3 s in another tab, 1 s more, then an answer.
    await wait(candidate, 2000);
    await setHidden(candidate, true);
    const h0 = Date.now();
    await wait(candidate, 3000);
    await setHidden(candidate, false);
    const h1 = Date.now();
    await wait(candidate, 1000);
    await candidate.locator('.option').nth(0).click();
    await expect(candidate.locator('.save-pill')).toHaveText(/Saved/);
    await candidate.locator('.next-button').click();
    const t4 = Date.now();
    await expect(card.locator('.question-badge')).toHaveText('Question 3');

    // Question 3: 1.5 s, then the page reloads (the timer continues from what it kept).
    await wait(candidate, 1500);
    const r0 = Date.now();
    await candidate.reload();
    const t5 = await shown(candidate, 1);
    await wait(candidate, 1000);
    await candidate.locator('.header-submit').click();
    const t6 = Date.now();
    const confirm = candidate.getByRole('dialog', { name: 'Submit the aptitude round?' });
    await confirm.getByRole('button', { name: 'Submit round', exact: true }).click();
    await expect(confirm).toHaveCount(0);
    await expect(card).toHaveCount(0, { timeout: 20_000 });
    recording = false;
    const elapsed = (Date.now() - started) / 1000;

    // The recorded times match what the candidate did, within a second.
    const detail = (await api(admin.request, 'GET', `/admin/candidates/${attempt.id}`)).body;
    const byNumber = Object.fromEntries(detail.aptitude.questions.map((q) => [q.number, q]));
    const near = (value, expected, label, tolerance = 1) => {
      console.log(`${label}: recorded ${value} s, measured by the test ${expected.toFixed(2)} s`);
      expect(Math.abs(value - expected), `${label}: recorded ${value}, expected about ${expected.toFixed(1)}`).toBeLessThanOrEqual(tolerance);
    };
    near(byNumber[1].seconds, (t2 - t0 + t6 - t5) / 1000, 'question 1 on screen', 1.5);
    near(byNumber[2].seconds, (t4 - t2 - (h1 - h0)) / 1000, 'question 2 on screen');
    near(byNumber[2].away_seconds, (h1 - h0) / 1000, 'question 2 away', 0.5);
    near(byNumber[3].seconds, (r0 - t4) / 1000, 'question 3 on screen (kept across the reload)');
    expect([byNumber[1].visits, byNumber[2].visits, byNumber[3].visits]).toEqual([2, 1, 1]);
    expect(byNumber[1].away_seconds + byNumber[3].away_seconds).toBeLessThanOrEqual(0.5);
    expect(detail.aptitude.timing.recorded).toBe(true);
    expect(detail.aptitude.timing.mismatch).toBe(false);
    expect(detail.ip_addresses).toEqual(['127.0.0.1']);

    // No extra requests: answer saves are exactly the first visits (3) and the answers (2), as
    // before; times only ride on the answer saves, the heartbeat and the round submit.
    const saves = requests.filter((r) => r.method === 'PUT' && r.path.startsWith('/candidate/aptitude/answers/'));
    expect(saves).toHaveLength(5);
    const carrying = requests.filter((r) => /"(seconds|times)"/.test(r.body));
    const allowed = (r) => r.path.startsWith('/candidate/aptitude/answers') || r.path === '/candidate/heartbeat' || r.path === '/candidate/rounds/aptitude/submit';
    expect(carrying.filter((r) => !allowed(r))).toEqual([]);
    expect(carrying.some((r) => r.path === '/candidate/rounds/aptitude/submit')).toBe(true);
    // The heartbeat keeps its pace: one when each page starts, then one every 30 s.
    const beats = requests.filter((r) => r.path === '/candidate/heartbeat').length;
    expect(beats).toBeLessThanOrEqual(2 + Math.ceil(elapsed / 30) + 1);

    // The results download: averages per kind of question, coding time and the address.
    const download = await admin.request.get(`/api/platform/admin/reports.csv?assessment_id=${assessment.id}&layout=results`);
    const [header, row] = (await download.text()).replace(/^﻿/, '').trim().split(/\r?\n/).map((line) => line.split(','));
    expect(header.slice(-4)).toEqual(['Avg seconds per aptitude question', 'Avg seconds per technical question', 'Coding time (minutes)', 'IP address']);
    const technical = detail.aptitude.questions.find((q) => q.section === 'Technical aptitude');
    const others = detail.aptitude.questions.filter((q) => q.section !== 'Technical aptitude');
    const average = others.reduce((sum, q) => sum + q.seconds, 0) / others.length;
    near(Number(row[header.indexOf('Avg seconds per aptitude question')]), average, 'average aptitude seconds', 0.1);
    near(Number(row[header.indexOf('Avg seconds per technical question')]), technical.seconds, 'average technical seconds', 0.1);
    expect(row[header.indexOf('IP address')]).toBe('127.0.0.1');
    expect(row[header.indexOf('Name')]).toBe(credentials.name);

    // The admin review shows the times.
    await page.goto('/');
    await page.getByRole('button', { name: 'Reports & insights', exact: true }).first().click();
    await page.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(assessment.id);
    await page.getByRole('button', { name: credentials.name, exact: true }).click();
    const report = page.getByRole('dialog', { name: credentials.name });
    await expect(report.locator('.candidate-ips')).toHaveText('IP 127.0.0.1');
    await report.getByRole('button', { name: /Aptitude answers/ }).click();
    await expect(report.locator('.aptitude-timing')).toContainText('On questions');
    await expect(report.locator('.aptitude-timing')).toContainText('Away from the test');
    await expect(report.locator('.aptitude-time')).toHaveCount(3);
    const second = report.locator('.aptitude-item').nth(1);
    await second.locator('summary').click();
    await expect(second.locator('.aptitude-time-note')).toContainText('opened 1 time');
    await expect(second.locator('.aptitude-time-note')).toContainText('away 3 s');
    await captureSurface(page, testInfo, 'question-times-review', [1440, 390]);
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
    await lab.close();
  }
});

test('against an API from before the timer, answers and heartbeats still go through', async ({ browser, baseURL }) => {
  test.setTimeout(180_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const admin = await adminContext(browser, baseURL);
  const assessment = await timedAssessment(admin.request, unique());
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  const errors = [];
  candidate.on('pageerror', (error) => errors.push(error.message));
  // An older API refuses unknown fields (422) on answer saves and heartbeats; it ignores the round submit's body.
  const refused = [];
  const delivered = [];
  await candidate.route('**/api/platform/candidate/**', async (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname.replace('/api/platform', '');
    const body = request.postData() || '';
    if (/"(seconds|times)"/.test(body) && (path.startsWith('/candidate/aptitude/answers') || path === '/candidate/heartbeat')) {
      refused.push(path);
      return route.fulfill({ status: 422, contentType: 'application/json',
                             body: JSON.stringify({ detail: [{ type: 'extra_forbidden', loc: ['body', 'seconds'], msg: 'Extra inputs are not permitted' }] }) });
    }
    if (path === '/candidate/heartbeat' || path.startsWith('/candidate/aptitude/answers/')) delivered.push(path);
    return route.continue();
  });
  try {
    await readyCandidate(lab, candidate, assessment.join_code);
    await candidate.getByRole('button', { name: 'Start assessment', exact: true }).click();
    await shown(candidate, 1);
    await wait(candidate, 1500);
    await candidate.locator('.option').nth(1).click();
    await expect(candidate.locator('.save-pill')).toHaveText(/Saved/);
    const paper = await (await candidate.request.get('/api/platform/candidate/aptitude/paper')).json();
    expect(paper.questions[0].answer).not.toBeNull(); // the answer reached the server without its times
    // The next heartbeat carries times, is refused once, then goes without them from then on.
    await expect.poll(() => refused.filter((p) => p === '/candidate/heartbeat').length, { timeout: 60_000 }).toBe(1);
    await expect.poll(() => delivered.filter((p) => p === '/candidate/heartbeat').length, { timeout: 45_000 }).toBeGreaterThanOrEqual(2);
    expect(refused.filter((p) => p.startsWith('/candidate/aptitude/answers')).length).toBeGreaterThanOrEqual(1);
    await expect(candidate.locator('.question-card')).toBeVisible(); // still in the test, nothing ended
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
    await lab.close();
  }
});
