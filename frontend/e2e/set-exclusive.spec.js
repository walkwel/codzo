// Change: in the assessment builder, an aptitude question or a coding problem used in
// one set is hidden from the other sets' pickers, and "Copy to all sets" is gone. A
// draft saved before the rule that still shares one between sets shows where, and is
// refused until each item is in one set only.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, hasAdmin, unique, watchErrors } from './helpers.js';

test('each aptitude question and coding problem can be picked for one set only', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const page = await admin.newPage();
  watchErrors(page, errors);
  // Six questions in their own category, so the picker can be narrowed to them.
  const category = `Set rule ${suffix}`;
  const prompts = [1, 2, 3, 4, 5, 6].map((n) => `Set rule question ${n} (${suffix})`);
  const ids = {};
  for (const prompt of prompts) {
    const made = await api(admin.request, 'POST', '/admin/aptitude/questions', {
      category, prompt, options: ['10', '12', '14', '16'], correct_index: 1, difficulty: 'Easy',
    });
    expect(made.status, JSON.stringify(made.body)).toBe(201);
    ids[prompt] = made.body.id;
  }
  const title = `Set rule drive ${suffix}`;
  try {
    await page.goto('/');
    await page.getByRole('button', { name: 'Create assessment', exact: true }).first().click();
    let dialog = page.getByRole('dialog', { name: 'Create an opportunity' });
    await dialog.getByLabel('Assessment title').fill(title);
    await dialog.getByRole('button', { name: 'Next: Rounds' }).click();
    // Each set gets its own aptitude questions.
    await dialog.getByRole('checkbox', { name: /Same questions for every set/ }).uncheck();
    await dialog.getByRole('button', { name: 'Next: Question sets' }).click();

    const openSet = (name) => dialog.locator('.sets-nav').getByRole('button', { name: new RegExp(`^${name}`) }).click();
    const narrow = () => dialog.getByRole('combobox', { name: 'Filter aptitude questions by category' }).selectOption(category);
    const question = (n) => dialog.locator('.pick-problem').filter({ hasText: prompts[n - 1] });
    const problem = (name) => dialog.locator('.pick-problem').filter({ has: page.getByText(name, { exact: true }) });
    const note = dialog.locator('.picker-hidden-note');

    // Set A takes questions 1 and 2. There is no "Copy to all sets" any more.
    await narrow();
    await expect(dialog.getByRole('button', { name: 'Copy to all sets' })).toHaveCount(0);
    await expect(note).toHaveCount(0);
    for (const n of [1, 2]) await question(n).getByRole('checkbox').check();

    // Set B no longer lists them, and says why.
    await openSet('Set B');
    await narrow();
    await expect(question(1)).toHaveCount(0);
    await expect(question(2)).toHaveCount(0);
    await expect(question(3)).toBeVisible();
    await expect(note).toContainText('2 questions used in Set A are hidden: each question can be in only one set.');
    for (const n of [3, 4]) await question(n).getByRole('checkbox').check();
    await captureSurface(page, testInfo, 'set-exclusive-aptitude-set-b', [1440, 390]);

    // Set C sees what is left; "Select all shown" takes only those.
    await openSet('Set C');
    await narrow();
    for (const n of [1, 2, 3, 4]) await expect(question(n)).toHaveCount(0);
    await expect(note).toContainText(/4 questions used in Set (A and Set B|B and Set A) are hidden/);
    await dialog.getByRole('button', { name: 'Select all shown', exact: true }).click();
    for (const n of [5, 6]) await expect(question(n).getByRole('checkbox')).toBeChecked();

    // Unticking in Set A gives the question back to the others at once.
    await openSet('Set A');
    await narrow();
    await expect(question(1).getByRole('checkbox')).toBeChecked();
    await expect(note).toContainText(/4 questions used in Set (B and Set C|C and Set B) are hidden/);
    await question(2).getByRole('checkbox').uncheck();
    await openSet('Set C');
    await narrow();
    await expect(question(2)).toBeVisible();
    await expect(question(1)).toHaveCount(0);

    // The same rule for coding problems.
    await dialog.locator('.set-round-tabs').getByRole('button', { name: /Coding/ }).click();
    await problem('Two Sum').getByRole('checkbox').check();
    await openSet('Set A');
    await expect(problem('Two Sum')).toHaveCount(0);
    await expect(note).toContainText('1 problem used in Set C is hidden: each problem can be in only one set.');
    await problem('Valid Parentheses').getByRole('checkbox').check();
    await openSet('Set B');
    await expect(problem('Two Sum')).toHaveCount(0);
    await expect(problem('Valid Parentheses')).toHaveCount(0);
    await problem('Group Anagrams').getByRole('checkbox').check();
    await captureSurface(page, testInfo, 'set-exclusive-coding-set-b', [1440, 390]);
    await expect(dialog.locator('.editor-warnings')).not.toContainText('in more than one set');
    await dialog.getByRole('button', { name: 'Save draft', exact: true }).click();
    await expect(dialog).toBeHidden();

    // What the server saved: each item in one set.
    const drafts = await api(admin.request, 'GET', '/admin/assessments');
    const draft = drafts.body.find((a) => a.title === title);
    const held = (set) => [set.problems.map((p) => p.problem_id).sort(), set.aptitude.map((q) => q.question_id).sort()];
    expect(draft.sets.map(held)).toEqual([
      [['valid-parentheses'], [ids[prompts[0]]]],
      [['group-anagrams'], [ids[prompts[2]], ids[prompts[3]]].sort()],
      [['two-sum'], [ids[prompts[4]], ids[prompts[5]]].sort()],
    ]);

    // A draft saved before the rule may still share items between sets: here Set B
    // also holds Two Sum (Set C's) and question 1 (Set A's), as such a draft would.
    let inject = true;
    await page.route('**/api/platform/admin/assessments', async (route) => {
      if (route.request().method() !== 'GET' || !inject) return route.fallback();
      const response = await route.fetch();
      const list = await response.json();
      const old = list.find((a) => a.id === draft.id);
      old.sets[1].problems.push({ problem_id: 'two-sum', points: 100, written_guidance: '' });
      old.sets[1].aptitude.push({ question_id: ids[prompts[0]], marks: 1 });
      return route.fulfill({ response, json: list });
    });
    await page.reload();
    await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ has: page.getByRole('heading', { name: title, exact: true }) });
    await card.getByRole('button', { name: 'Edit', exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'Edit your assessment' });
    await dialog.getByRole('tab', { name: /Question sets/ }).click();
    const warnings = dialog.locator('.editor-warnings');
    await expect(warnings).toContainText('1 aptitude question is in more than one set: keep each in one set only.');
    await expect(warnings).toContainText('1 coding problem is in more than one set: keep each in one set only.');
    await openSet('Set B');
    await dialog.locator('.set-round-tabs').getByRole('button', { name: /Aptitude/ }).click();
    await narrow();
    await expect(question(1).getByText('Also in Set A', { exact: true })).toBeVisible();
    await dialog.locator('.set-round-tabs').getByRole('button', { name: /Coding/ }).click();
    await expect(problem('Two Sum').getByText('Also in Set C', { exact: true })).toBeVisible();
    await captureSurface(page, testInfo, 'set-exclusive-old-draft', [1440, 390]);
    // The server refuses to save it as it is.
    await dialog.getByRole('button', { name: 'Save draft', exact: true }).click();
    await expect(dialog.locator('.alert')).toHaveText('Each coding problem can be in only one set: two-sum is in more than one set (Set B and Set C).');
    await expect(dialog).toBeVisible();
    // Keeping each in one set fixes it. Unticked here, each is hidden: another set holds it.
    await problem('Two Sum').getByRole('checkbox').click();
    await expect(problem('Two Sum')).toHaveCount(0);
    await dialog.locator('.set-round-tabs').getByRole('button', { name: /Aptitude/ }).click();
    await narrow();
    await question(1).getByRole('checkbox').click();
    await expect(question(1)).toHaveCount(0);
    await expect(warnings).not.toContainText('in more than one set');
    inject = false;
    await dialog.getByRole('button', { name: 'Save draft', exact: true }).click();
    await expect(dialog).toBeHidden();
    const saved = (await api(admin.request, 'GET', '/admin/assessments')).body.find((a) => a.id === draft.id);
    expect(saved.sets.map(held)).toEqual(draft.sets.map(held));
    // The one refused save above is the only expected console error.
    expect(errors.filter((e) => !e.includes('status of 422'))).toEqual([]);
  } finally {
    await admin.close();
  }
});
