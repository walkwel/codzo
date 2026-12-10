import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

// The coding round's guided tour, its submission confirmations and the banner
// saying both approaches (code and written) are evaluated.
// Like capture-environment.spec.js, this serves the built application with API
// fixtures in the browser: no server, credentials, database or compiler needed.
const ORIGIN = 'http://127.0.0.1:8098';
const build = resolve(fileURLToPath(new URL('..', import.meta.url)), '../codzo/static/app');
const mime = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
};
const STEPS = [
  'Read the problem',
  'Write your code',
  'Run code',
  'Submit solution',
  'See your results',
  'Code or written approach',
  'Write your approach',
  'Submit written answer',
  'Watch the time, then finish',
];
const PROBLEMS = [
  { id: 'two-sum', title: 'Two Sum', difficulty: 'Easy', category: 'Arrays', points: 70 },
  { id: 'valid-parentheses', title: 'Valid Parentheses', difficulty: 'Easy', category: 'Stacks', points: 30 },
];

function detail(problem) {
  return {
    ...problem,
    tags: [],
    statement: `Solve **${problem.title}**. Return the expected answer for every input.`,
    examples: [{ name: 'Example 1', input: 'nums = [2, 7, 11, 15]\ntarget = 9', output: [0, 1], explanation: 'Because 2 + 7 = 9.' }],
    languages: ['python'],
    starter_code: { python: 'class Solution:\n    def solve(self, nums, target):\n        pass\n' },
    limits: { python: { time_ms: 1000, memory_mb: 256 } },
    hidden_tests: 10,
  };
}

// A small in-browser stand-in for the candidate API, enough for one coding round.
async function fixture(page, { allowWritten = true } = {}) {
  const state = { modes: {}, submissions: [], drafts: {}, posts: [], counter: 0 };
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  const attempt = () => ({
    id: 'coding-guide-attempt', status: 'in_progress', server_time: Date.now() / 1000, started_at: Date.now() / 1000 - 60,
    deadline: Date.now() / 1000 + 3600,
    candidate: { id: 'c1', name: 'Tour Test Candidate', roll_number: 'TOUR-001', course: 'B.Tech' },
    assessment: { id: 'a1', title: 'Coding guide rehearsal', description: '', instructions: '', duration_minutes: 60, allow_written: allowWritten },
    set: { name: 'Set A', problem_count: 2, problems: PROBLEMS.map((p) => ({ ...p, tags: [], languages: ['python'], examples: 1, hidden_tests: 10,
                                                                         best_score: 0, answer_mode: state.modes[p.id]?.kind,
                                                                         selected_submission_id: state.modes[p.id]?.submission_id })) },
    score: 0, max_score: 100, answer_modes: state.modes, submissions: state.submissions,
    drafts: Object.values(state.drafts), code_pending: 0, code_failed: 0, written_pending: 0, written_failed: 0, written_review_pending: 0,
  });
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== ORIGIN) return route.abort();
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    const path = url.pathname.replace('/api/platform', '');
    if (url.pathname.startsWith('/api/platform/')) {
      const method = request.method();
      if (path === '/session') return json({ role: 'candidate' });
      if (path === '/candidate/attempt') return json(attempt());
      const problem = path.match(/^\/candidate\/problems\/([^/]+)$/);
      if (problem) return json(detail(PROBLEMS.find((p) => p.id === problem[1])));
      const draft = path.match(/^\/candidate\/problems\/([^/]+)\/draft$/);
      if (draft && method === 'PUT') {
        const body = request.postDataJSON();
        const key = `${draft[1]}:${body.language}`;
        const revision = (state.drafts[key]?.revision || 0) + 1;
        state.drafts[key] = { problem_id: draft[1], language: body.language, code: body.code, revision, updated_at: Date.now() / 1000 };
        return json(state.drafts[key]);
      }
      if ((path === '/candidate/submissions' || path === '/candidate/written-submissions') && method === 'POST') {
        const body = request.postDataJSON();
        const written = path === '/candidate/written-submissions';
        const row = { id: `job-${++state.counter}`, problem_id: body.problem_id, kind: written ? 'written' : 'code',
                      language: written ? 'written' : body.language, mode: written ? 'submit' : body.mode,
                      status: written ? 'awaiting_finish' : 'queued', result: null, error: null, created_at: Date.now() / 1000 };
        state.posts.push(row);
        // As on the server: a new submission replaces the problem's earlier one of the
        // same kind. Its latest code and its latest written approach both count.
        if (row.mode === 'submit') {
          state.submissions = state.submissions.filter((s) => !(s.problem_id === row.problem_id && s.mode === 'submit' && s.kind === row.kind));
          const counted = { code: null, written: null, ...state.modes[row.problem_id] };
          state.modes[row.problem_id] = { ...counted, [row.kind]: { submission_id: row.id, status: row.status },
                                          kind: row.kind, submission_id: row.id, status: row.status };
        }
        state.submissions = [row, ...state.submissions];
        return json(row, 202);
      }
      const job = path.match(/^\/candidate\/submissions\/([^/]+)$/);
      if (job) {
        const row = state.submissions.find((s) => s.id === job[1]);
        if (!row) return json({ detail: 'Submission was not found' }, 404);
        if (row.kind === 'code') {
          Object.assign(row, { status: 'completed', result: { verdict: 'ACCEPTED', passed: 1, total: 1, score: 100, time_ms: 3.2,
                                                               tests: [{ index: 0, name: 'Example 1', hidden: false, verdict: 'ACCEPTED',
                                                                         input: '[2, 7, 11, 15], 9', expected: '[0, 1]', actual: '[0, 1]' }] } });
        }
        return json(row);
      }
      return json({});
    }
    const file = resolve(build, url.pathname === '/' ? 'index.html' : `.${decodeURIComponent(url.pathname)}`);
    if (!file.startsWith(build + sep)) return route.fulfill({ status: 404, body: 'Not found' });
    try {
      return route.fulfill({ status: 200, contentType: mime[extname(file)] || 'application/octet-stream', body: await readFile(file) });
    } catch (error) {
      errors.push(`Missing built test asset: ${url.pathname}: ${error.code || error.message}`);
      return route.fulfill({ status: 404, body: 'Not found' });
    }
  });
  await page.goto(ORIGIN);
  await expect(page.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible({ timeout: 30_000 });
  return { state, errors };
}

const inside = (outer, inner) =>
  outer.x <= inner.x + 1 && outer.y <= inner.y + 1 && outer.x + outer.width >= inner.x + inner.width - 1 &&
  outer.y + outer.height >= inner.y + inner.height - 1;

test('the coding round opens with a quick tour of what each part does', async ({ page }) => {
  test.setTimeout(120_000);
  const { errors } = await fixture(page);
  const tour = page.getByRole('dialog', { name: 'Coding round tour' });
  await expect(tour).toBeVisible();
  const targets = {
    'Run code': page.getByRole('button', { name: 'Run code', exact: true }),
    'Submit solution': page.getByRole('button', { name: 'Submit solution', exact: true }),
    'Write your approach': page.getByRole('textbox', { name: 'Written approach editor', exact: true }),
    'Submit written answer': page.getByRole('button', { name: 'Submit written answer', exact: true }),
  };
  for (const [index, title] of STEPS.entries()) {
    await expect(tour).toContainText(`Step ${index + 1} of ${STEPS.length}`);
    await expect(tour.getByRole('heading', { name: title, exact: true })).toBeVisible();
    // The highlight surrounds what the step explains, and the card stays on screen.
    const spotlight = page.locator('.tour-spotlight');
    await expect(spotlight).toBeVisible();
    if (targets[title]) {
      await expect(targets[title]).toBeVisible();
      await expect.poll(async () => inside(await spotlight.boundingBox(), await targets[title].boundingBox())).toBe(true);
    }
    const card = await tour.boundingBox();
    expect(card.x).toBeGreaterThanOrEqual(0);
    expect(card.x + card.width).toBeLessThanOrEqual(1440);
    await tour.getByRole('button', { name: index === STEPS.length - 1 ? 'Start coding' : 'Next', exact: true }).click();
  }
  await expect(tour).toHaveCount(0);
  // The tour showed the written desk, then returned the candidate to the code editor.
  await expect(page.getByRole('button', { name: 'Code', exact: true })).toHaveAttribute('aria-pressed', 'true');
  await expect(page.getByRole('textbox', { name: 'Python solution editor' })).toBeVisible();
  // Once per attempt: a reload does not show it again, Help replays it.
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(1000);
  await expect(tour).toHaveCount(0);
  await page.getByRole('button', { name: 'Assessment help', exact: true }).click();
  await page.getByRole('button', { name: 'Take the tour', exact: true }).click();
  await expect(tour).toContainText('Step 1 of 9');
  await page.keyboard.press('ArrowRight');
  await expect(tour.getByRole('heading', { name: 'Write your code', exact: true })).toBeVisible();
  // On a phone the card fits the screen too.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.keyboard.press('ArrowRight');
  await expect(tour.getByRole('heading', { name: 'Run code', exact: true })).toBeVisible();
  await expect.poll(async () => {
    const box = await tour.boundingBox();
    return box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844;
  }).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await page.keyboard.press('Escape');
  await expect(tour).toHaveCount(0);
  expect(errors).toEqual([]);
});

test('every submission says what it replaced and that code and written approaches are both evaluated', async ({ page }) => {
  test.setTimeout(120_000);
  const { state, errors } = await fixture(page);
  await page.getByRole('dialog', { name: 'Coding round tour' }).getByRole('button', { name: 'Skip tour', exact: true }).click();
  const toast = page.locator('.submit-toast');
  const note = page.locator('.selected-answer-note');
  await expect(note).toContainText('Nothing submitted for this problem yet.');
  await page.getByRole('button', { name: 'Submit solution', exact: true }).click();
  await expect(toast).toContainText('Your code is submitted');
  await expect(toast).toContainText('You can also submit a written approach; both will be evaluated.');
  await expect(toast).not.toContainText('replaces');
  await expect(page.locator('.result-context')).toContainText('Latest code · this is the code evaluated for this problem');
  await expect(note).toContainText('Submitted: code. You can also submit a written approach.');
  // The notice never blocks the desk: the editor switch works while it is shown.
  await page.getByRole('button', { name: 'Written approach', exact: true }).click();
  const notepad = page.getByRole('textbox', { name: 'Written approach editor', exact: true });
  await notepad.fill('Use a hash map from value to index. Check the complement before inserting. O(n) time, O(n) space.');
  await page.getByRole('button', { name: 'Submit written answer', exact: true }).click();
  // A written approach does not replace the code.
  await expect(toast).toContainText('Your written approach is submitted');
  await expect(toast).toContainText('Your code for this problem is kept and will be evaluated too.');
  await expect(toast).not.toContainText('replaces');
  await expect(page.locator('.written-status')).toContainText('This is your latest written approach. It will be evaluated after you finish.');
  await expect(note).toContainText('Submitted: code and written approach. Both will be evaluated.');
  await expect(page.locator('.question-list button.active .written-submission-badge')).toHaveText('Code + written');
  // A changed written approach replaces only the earlier written approach.
  await notepad.fill('Sort the indices by value, then walk two pointers inward. O(n log n) time, O(n) space.');
  await expect(page.locator('.written-status')).toContainText('You have changed your written approach since submitting.');
  await page.getByRole('button', { name: 'Submit written answer', exact: true }).click();
  await expect(toast).toContainText('It replaces your earlier written approach for this problem.');
  await expect(toast).toContainText('Your code for this problem is kept and will be evaluated too.');
  await page.getByRole('button', { name: 'Dismiss submission notice', exact: true }).click();
  await expect(toast).toHaveCount(0);
  // New code replaces only the earlier code.
  await page.getByRole('button', { name: 'Code', exact: true }).click();
  await page.getByRole('button', { name: 'Submit solution', exact: true }).click();
  await expect(toast).toContainText('It replaces your earlier code for this problem.');
  await expect(toast).toContainText('Your written approach for this problem is kept and will be evaluated too.');
  await page.getByRole('button', { name: 'Dismiss submission notice', exact: true }).click();
  // An example run never claims to count.
  await page.getByRole('button', { name: 'Run code', exact: true }).click();
  await expect(page.locator('.result-context')).toContainText('Example run · checks the examples only, never your score');
  await expect(toast).toHaveCount(0);
  await page.getByRole('button', { name: 'Submissions', exact: true }).click();
  const history = page.locator('.question-content');
  await expect(history).toContainText('Your latest code and your latest written approach for this problem will both be evaluated.');
  await expect(history.locator('.candidate-submission').filter({ hasText: 'Latest code · will be evaluated' })).toHaveCount(1);
  await expect(history.locator('.candidate-submission').filter({ hasText: 'Latest written approach · will be evaluated' })).toHaveCount(1);
  expect(state.posts.map((p) => `${p.kind}:${p.mode}`)).toEqual(['code:submit', 'written:submit', 'written:submit', 'code:submit', 'code:run']);
  // Only the latest of each kind is kept, plus the example run.
  expect(state.submissions.map((s) => `${s.kind}:${s.mode}`)).toEqual(['code:run', 'code:submit', 'written:submit']);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Run code', exact: true }).scrollIntoViewIfNeeded();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  expect(errors).toEqual([]);
});

const pulse = (banner) =>
  banner.evaluate((element) => {
    const style = getComputedStyle(element);
    return { name: style.animationName, duration: style.animationDuration };
  });

test('a pulsing banner says code, a written approach or both can be submitted until the candidate presses Got it', async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  const { errors } = await fixture(page);
  await page.getByRole('dialog', { name: 'Coding round tour' }).getByRole('button', { name: 'Skip tour', exact: true }).click();
  const banner = page.locator('.both-approaches');
  await expect(banner).toHaveClass(/pulsing/);
  await expect(banner).toContainText('Code, written approach, or both');
  await expect(banner).toContainText('For each problem, submit your code, your written approach, or both, whichever suits you.');
  // A gentle pulse: one cycle every 1.6 s, far below three flashes a second.
  const animation = await pulse(banner);
  expect(animation.name).toContain('both-approaches-pulse');
  expect(animation.duration).toContain('1.6s');
  await page.screenshot({ path: testInfo.outputPath('both-approaches-pulsing-1440.png') });
  // The lab desktop: it fits above the desk without covering it.
  await page.setViewportSize({ width: 1366, height: 768 });
  const [box, desk] = [await banner.boundingBox(), await page.locator('.coding-split').boundingBox()];
  expect(box.x + box.width).toBeLessThanOrEqual(1366);
  expect(box.y + box.height).toBeLessThanOrEqual(desk.y);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(1366);
  await page.screenshot({ path: testInfo.outputPath('both-approaches-pulsing-1366.png') });
  // Got it: the pulse stops and one calm line stays.
  await banner.getByRole('button', { name: 'Got it', exact: true }).click();
  await expect(banner).toHaveClass(/calm/);
  await expect(banner).toContainText('Code, written approach, or both: submit whichever suits you.');
  await expect(banner.getByRole('button')).toHaveCount(0);
  expect((await pulse(banner)).name).not.toContain('both-approaches-pulse');
  expect(await page.evaluate(() => localStorage.getItem('walkwel-both-approaches:coding-guide-attempt'))).toBe('seen');
  await page.screenshot({ path: testInfo.outputPath('both-approaches-calm-1366.png') });
  // Remembered for the attempt: a reload keeps it calm.
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(banner).toHaveClass(/calm/);
  // A phone: the banner wraps within the screen.
  await page.evaluate(() => localStorage.removeItem('walkwel-both-approaches:coding-guide-attempt'));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Two Sum', exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(banner).toHaveClass(/pulsing/);
  const phone = await banner.boundingBox();
  expect(phone.x).toBeGreaterThanOrEqual(0);
  expect(phone.x + phone.width).toBeLessThanOrEqual(390);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  await page.screenshot({ path: testInfo.outputPath('both-approaches-pulsing-390.png') });
  expect(errors).toEqual([]);
});

test('with reduced motion the banner is a steady highlight', async ({ page }, testInfo) => {
  test.setTimeout(120_000);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const { errors } = await fixture(page);
  await page.getByRole('dialog', { name: 'Coding round tour' }).getByRole('button', { name: 'Skip tour', exact: true }).click();
  const banner = page.locator('.both-approaches');
  await expect(banner).toHaveClass(/pulsing/);
  expect((await pulse(banner)).name).toBe('none');
  await page.screenshot({ path: testInfo.outputPath('both-approaches-reduced-motion.png') });
  expect(errors).toEqual([]);
});

test('a code-only assessment shows no banner and keeps its wording', async ({ page }) => {
  test.setTimeout(120_000);
  const { errors } = await fixture(page, { allowWritten: false });
  await page.getByRole('dialog', { name: 'Coding round tour' }).getByRole('button', { name: 'Skip tour', exact: true }).click();
  await expect(page.locator('.both-approaches')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Written approach', exact: true })).toHaveCount(0);
  const toast = page.locator('.submit-toast');
  await page.getByRole('button', { name: 'Submit solution', exact: true }).click();
  await expect(toast).toContainText('Your latest solution is submitted');
  await expect(toast).toContainText('Only your latest submission for this problem counts.');
  await expect(page.locator('.result-context')).toContainText('Latest submission · this is the one that counts');
  await page.getByRole('button', { name: 'Dismiss submission notice', exact: true }).click();
  await page.getByRole('button', { name: 'Submit solution', exact: true }).click();
  await expect(toast).toContainText('It replaces your earlier submission for this problem.');
  await page.getByRole('button', { name: 'Submissions', exact: true }).click();
  await expect(page.locator('.question-content')).toContainText('only your latest submission counts');
  await expect(page.locator('.question-content')).toContainText('Latest submission · counts');
  expect(errors).toEqual([]);
});
