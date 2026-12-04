// Change: administrators open any library problem in the problem studio, see it
// exactly as candidates do, run code against it, and edit its statement, tests,
// signature (which regenerates the drivers) and starter code. Edits apply to new
// publications; published assessments keep their frozen version.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

const STUDIO = '/admin/problems/two-sum/studio';

test('the problem studio shows the candidate view and edits tests, signature and starter code', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(300_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const page = await admin.newPage();
  watchErrors(page, errors);
  const candidateContext = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  try {
    // Start from the original problem.
    const before = await api(admin.request, 'GET', STUDIO);
    if (before.body.edited) await api(admin.request, 'DELETE', `${STUDIO}?revision=${before.body.revision}`);

    await page.goto('/');
    await page.getByRole('button', { name: 'Problem library', exact: true }).click();
    await page.getByRole('button', { name: 'Open Two Sum in the problem studio', exact: true }).click();
    let studio = page.getByRole('dialog', { name: 'Problem studio: Two Sum' });
    await expect(studio).toBeVisible();
    await expect(studio.getByText(/Ready: 3 examples and 10 hidden tests validated/)).toBeVisible();

    // 1. Candidate view: the coding desk as candidates see it, runnable.
    await expect(studio.locator('.question-content h1')).toHaveText('Two Sum');
    await expect(studio.locator('.question-content .example')).toHaveCount(3);
    await expect(studio.getByRole('combobox', { name: 'Programming language' })).toHaveValue('python');
    await expect(studio.getByRole('textbox', { name: 'Python solution editor' })).toBeAttached();
    await expect(studio.locator('.monaco-wrap')).toContainText('class Solution');
    await captureSurface(page, testInfo, 'studio-candidate-view', [1440, 1024, 390]);
    await studio.getByRole('button', { name: 'Run code', exact: true }).click();
    await expect(studio.locator('.result-summary')).toContainText('3 / 3 tests passed');
    await studio.getByRole('button', { name: 'Run all tests', exact: true }).click();
    await expect(studio.locator('.result-summary')).toContainText('13 / 13 tests passed');
    await expect(studio.locator('.test-result').filter({ hasText: 'Hidden test' })).toHaveCount(10);

    // 2. Statement and details, with a live preview.
    await studio.getByRole('tab', { name: 'Edit', exact: true }).click();
    await studio.getByLabel('Title', { exact: true }).fill('Two Sum (studio)');
    const statement = studio.getByLabel('Statement (Markdown)');
    await statement.fill(`${await statement.inputValue()}\n\n**Edited in the studio.**`);
    await expect(studio.locator('.studio-statement-preview strong').last()).toHaveText('Edited in the studio.');
    await captureSurface(page, testInfo, 'studio-edit-details', [1440, 1024, 390]);

    // 3. Examples: change an explanation, add an example.
    await studio.locator('.studio-nav').getByRole('button', { name: /Examples/ }).click();
    await studio.getByLabel('Explanation (shown to candidates)').first().fill('nums[0] + nums[1] == 9, so the answer is [0, 1].');
    await studio.getByRole('button', { name: 'Add example', exact: true }).click();
    await studio.getByLabel('Example 4 input').fill('{"nums": [3, 3], "target": 6}');
    await studio.getByLabel('Example 4 expected output').fill('[0, 1]');

    // 4. Hidden tests: add, validate, delete; large tests are previewed, not loaded.
    await studio.locator('.studio-nav').getByRole('button', { name: /Hidden tests/ }).click();
    await studio.getByRole('button', { name: 'Add hidden test', exact: true }).click();
    await studio.getByLabel('Hidden test 11 input').fill('{"nums": [1, 2');
    await expect(studio.locator('.studio-json-error').first()).toContainText('Not valid JSON');
    await expect(studio.locator('.studio-check.bad')).toContainText('Hidden test 11 input: is not valid JSON');
    await expect(studio.getByRole('button', { name: 'Save changes', exact: true })).toBeDisabled();
    await studio.getByLabel('Hidden test 11 input').fill('{"nums": [-3, 4, 3, 90], "target": 0}');
    await studio.getByLabel('Hidden test 11 expected output').fill('[0, 2]');
    await studio.getByLabel('Hidden test 11 name').fill('admin-negatives');
    await expect(studio.locator('.studio-check.ok')).toContainText('4 examples and 11 hidden tests');
    await studio.getByRole('button', { name: 'Delete hidden test 2', exact: true }).click();
    await studio.getByRole('button', { name: 'Open hidden test 7', exact: true }).click();
    await expect(studio.getByText(/too large to edit in the browser/)).toBeVisible();
    await expect(studio.getByRole('button', { name: 'Replace with new data', exact: true })).toBeVisible();
    await captureSurface(page, testInfo, 'studio-edit-hidden', [1440, 390]);

    // 5. Function & driver: renaming a parameter renames it in every example input and
    //    regenerates the drivers; a custom starter can carry a hint.
    await studio.locator('.studio-nav').getByRole('button', { name: /Function & driver/ }).click();
    const second = studio.getByLabel('Parameter 2 name');
    await second.fill('goal');
    await second.press('Enter');
    await studio.getByRole('tab', { name: 'Driver (generated)', exact: true }).click();
    await expect(studio.getByLabel('Python driver')).toContainText("('goal', ('int',))");
    await expect(studio.getByLabel('Python driver')).toContainText("the candidate's Solution class");
    await studio.getByRole('tab', { name: 'C++', exact: true }).click();
    await expect(studio.getByLabel('C++ driver')).toContainText('solution.twoSum(p0, p1)');
    await studio.getByRole('tab', { name: 'Python', exact: true }).click();
    await studio.getByRole('tab', { name: 'Starter code', exact: true }).click();
    await expect(studio.locator('.studio-code-editor')).toContainText('goal: int');
    await studio.getByRole('radio', { name: /Custom starter/ }).check();
    const starter = studio.getByRole('textbox', { name: 'Python starter code' });
    await starter.focus();
    await page.keyboard.press('ControlOrMeta+Home');
    await page.keyboard.type('# Hint: remember the values you have seen.');
    await page.keyboard.press('Enter');
    await expect(studio.locator('.studio-code-editor')).toContainText('# Hint: remember the values you have seen.');
    await captureSurface(page, testInfo, 'studio-edit-function', [1440, 1024, 390]);
    await studio.locator('.studio-nav').getByRole('button', { name: /Examples/ }).click();
    await expect(studio.getByLabel('Example 1 input')).toHaveValue(/"goal": 9/);
    await expect(studio.getByLabel('Example 4 input')).toHaveValue('{"nums": [3, 3], "goal": 6}');

    // 6. Save. The badge shows the saved revision; nothing is unsaved any more.
    await expect(studio.locator('.studio-check.ok')).toContainText('4 examples and 10 hidden tests');
    await studio.getByRole('button', { name: 'Save changes', exact: true }).click();
    await expect(studio.getByText(/^Saved\. Draft and future assessments use this version/)).toBeVisible();
    studio = page.getByRole('dialog', { name: 'Problem studio: Two Sum (studio)' });
    await expect(studio.locator('.studio-badges')).toContainText('Edited · v1');
    await expect(studio.getByRole('button', { name: 'Save changes', exact: true })).toBeDisabled();
    const saved = (await api(admin.request, 'GET', STUDIO)).body;
    expect(saved.pack.title).toBe('Two Sum (studio)');
    expect(saved.pack.function.params.map((p) => p.name)).toEqual(['nums', 'goal']);
    expect(saved.examples).toHaveLength(4);
    expect(saved.hidden_tests).toHaveLength(10);
    expect(saved.hidden_tests.at(-1)).toMatchObject({ name: 'admin-negatives', input: '{"nums": [-3, 4, 3, 90], "goal": 0}', output: '[0, 2]' });
    expect(saved.starter_code.python.startsWith('# Hint: remember the values you have seen.')).toBe(true);
    expect(saved.hidden_tests.filter((t) => t.library)).toHaveLength(9); // untouched tests are still the installed files
    await studio.getByRole('button', { name: 'Back to the problem library', exact: true }).click();
    await expect(studio).toHaveCount(0);
    await expect(page.locator('tr').filter({ hasText: 'Two Sum (studio)' }).locator('.problem-edited')).toHaveText('Edited');

    // 7. A new assessment publishes the edited version; candidates see it.
    const suffix = unique();
    const assessment = await createAssessment(admin.request, {
      title: `Studio edit ${suffix}`, duration_minutes: 30, join_code: `STUDIO-${suffix}`,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    });
    await joinAs(candidateContext.request, assessment.join_code);
    const seen = (await api(candidateContext.request, 'GET', '/candidate/problems/two-sum')).body;
    expect(seen.title).toBe('Two Sum (studio)');
    expect(seen.starter_code.python).toContain('# Hint: remember the values you have seen.');
    expect(seen.starter_code.python).toContain('goal: int');
    expect(seen.examples).toHaveLength(4);
    const candidate = await candidateContext.newPage();
    watchErrors(candidate, errors, 'candidate: ');
    await candidate.goto('/');
    await expect(candidate.getByRole('heading', { name: 'Two Sum (studio)', exact: true })).toBeVisible();
    await expect(candidate.locator('.monaco-wrap')).toContainText('# Hint: remember the values you have seen.');

    // 8. Unsaved changes are never lost silently.
    await page.getByRole('button', { name: 'Open Two Sum (studio) in the problem studio', exact: true }).click();
    // The studio is named after the title being edited, so find it by its prefix.
    studio = page.getByRole('dialog', { name: /^Problem studio:/ });
    await studio.getByRole('tab', { name: 'Edit', exact: true }).click();
    await studio.getByLabel('Title', { exact: true }).fill('Unsaved title');
    await expect(studio).toHaveAccessibleName('Problem studio: Unsaved title');
    await expect(studio.locator('.studio-badges')).toContainText('Unsaved changes');
    await studio.getByRole('button', { name: 'Back to the problem library', exact: true }).click();
    const leave = page.getByRole('dialog', { name: 'Leave without saving?' });
    await expect(leave).toBeVisible();
    await leave.getByRole('button', { name: 'Keep editing', exact: true }).click();
    await expect(studio.getByLabel('Title', { exact: true })).toHaveValue('Unsaved title');
    await studio.getByRole('button', { name: 'Back to the problem library', exact: true }).click();
    await leave.getByRole('button', { name: 'Discard changes', exact: true }).click();
    await expect(page.getByRole('dialog', { name: /Problem studio/ })).toHaveCount(0);
    expect((await api(admin.request, 'GET', STUDIO)).body.pack.title).toBe('Two Sum (studio)');

    // 9. Restore original: the library problem is used again; published assessments keep their version.
    await page.getByRole('button', { name: 'Open Two Sum (studio) in the problem studio', exact: true }).click();
    studio = page.getByRole('dialog', { name: /Problem studio: Two Sum/ });
    await studio.getByRole('button', { name: 'Restore original', exact: true }).click();
    const restore = page.getByRole('dialog', { name: 'Restore the original problem?' });
    await restore.getByRole('button', { name: 'Restore original', exact: true }).click();
    await expect(page.getByRole('dialog', { name: 'Problem studio: Two Sum' })).toBeVisible();
    await expect(page.getByRole('dialog', { name: 'Problem studio: Two Sum' }).locator('.studio-badges')).not.toContainText('Edited');
    const original = (await api(admin.request, 'GET', STUDIO)).body;
    expect(original.edited).toBe(false);
    expect(original.pack.function.params.map((p) => p.name)).toEqual(['nums', 'target']);
    expect((await api(candidateContext.request, 'GET', '/candidate/problems/two-sum')).body.title).toBe('Two Sum (studio)');
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
    await candidateContext.close();
  }
});
