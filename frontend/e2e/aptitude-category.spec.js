// Change: the aptitude question editor picks its category from a real dropdown of
// every known category, with "+ New category…" for a new one.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, hasAdmin, unique, watchErrors } from './helpers.js';

const BUILT_IN = ['Quantitative aptitude', 'Logical reasoning', 'Verbal ability', 'Data interpretation', 'Technical aptitude', 'General'];

async function fillQuestion(dialog, prompt) {
  await dialog.locator('textarea').first().fill(prompt);
  for (const [letter, text] of [['A', '12'], ['B', '16'], ['C', '18'], ['D', '20']]) {
    await dialog.getByRole('textbox', { name: `Option ${letter}`, exact: true }).fill(text);
  }
  await dialog.getByRole('radio', { name: 'Option B is correct' }).check();
}

async function findQuestion(request, prompt) {
  const list = await api(request, 'GET', '/admin/aptitude/questions');
  return list.body.find((q) => q.prompt === prompt);
}

test('aptitude questions choose their category from a dropdown, and can still add a new one', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const page = await admin.newPage();
  watchErrors(page, errors);
  try {
    const suffix = unique();
    await page.goto('/');
    await page.getByRole('button', { name: 'Aptitude bank', exact: true }).click();
    await page.getByRole('button', { name: 'New question', exact: true }).click();
    let dialog = page.getByRole('dialog', { name: 'New aptitude question' });
    const category = dialog.getByRole('combobox', { name: 'Category' });
    await expect(category).toBeVisible();
    // A real select: every built-in category, then the way to add a new one.
    const options = await category.locator('option').allTextContents();
    for (const name of BUILT_IN) expect(options).toContain(name);
    expect(options[options.length - 1]).toBe('+ New category…');
    await expect(category).toHaveValue('Quantitative aptitude');
    await expect(dialog.getByRole('textbox', { name: 'New category name' })).toHaveCount(0);

    // 1. Pick an existing category from the list.
    await category.selectOption('Logical reasoning');
    await expect(dialog.locator('.question-preview .question-section')).toHaveText('Logical reasoning');
    await fillQuestion(dialog, `Find the next number: 2, 4, 8, ? (${suffix}-a)`);
    await captureSurface(page, testInfo, 'aptitude-category-dropdown', [1440, 1024, 390]);
    await dialog.getByRole('button', { name: 'Add to bank', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect((await findQuestion(admin.request, `Find the next number: 2, 4, 8, ? (${suffix}-a)`)).category).toBe('Logical reasoning');

    // 2. "+ New category…" reveals a name field; the new name is saved as typed.
    const fresh = `Puzzles ${suffix}`;
    await page.getByRole('button', { name: 'New question', exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'New aptitude question' });
    await dialog.getByRole('combobox', { name: 'Category' }).selectOption({ label: '+ New category…' });
    const name = dialog.getByRole('textbox', { name: 'New category name' });
    await expect(name).toBeVisible();
    await expect(name).toBeFocused();
    await expect(name).toHaveValue('');
    await captureSurface(page, testInfo, 'aptitude-category-new', [1440, 390]);
    await fillQuestion(dialog, `Which number completes 3, 9, 27, ? (${suffix}-b)`);
    // An empty new name is not accepted (the field is required).
    await dialog.getByRole('button', { name: 'Add to bank', exact: true }).click();
    await expect(dialog).toBeVisible();
    await name.fill(fresh);
    await expect(dialog.locator('.question-preview .question-section')).toHaveText(fresh);
    await dialog.getByRole('button', { name: 'Add to bank', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect((await findQuestion(admin.request, `Which number completes 3, 9, 27, ? (${suffix}-b)`)).category).toBe(fresh);
    // The new category is a filter chip and is listed in the dropdown from now on.
    await expect(page.locator('.bank-categories').getByRole('button', { name: new RegExp(`^${fresh}`) })).toBeVisible();
    await page.getByRole('button', { name: 'New question', exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'New aptitude question' });
    expect(await dialog.getByRole('combobox', { name: 'Category' }).locator('option').allTextContents()).toContain(fresh);

    // 3. Typing an existing name in another case joins that category instead of splitting it.
    await dialog.getByRole('combobox', { name: 'Category' }).selectOption({ label: '+ New category…' });
    await dialog.getByRole('textbox', { name: 'New category name' }).fill('  verbal ABILITY ');
    await fillQuestion(dialog, `Choose the odd one out (${suffix}-c)`);
    await dialog.getByRole('button', { name: 'Add to bank', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect((await findQuestion(admin.request, `Choose the odd one out (${suffix}-c)`)).category).toBe('Verbal ability');

    // 4. Editing shows the saved category selected, and a change is saved.
    const card = page.locator('.bank-card').filter({ hasText: `${suffix}-a` });
    await card.getByRole('button', { name: 'Edit', exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'Edit question' });
    await expect(dialog.getByRole('combobox', { name: 'Category' })).toHaveValue('Logical reasoning');
    await dialog.getByRole('combobox', { name: 'Category' }).selectOption('Data interpretation');
    await dialog.getByRole('button', { name: 'Save changes', exact: true }).click();
    await expect(dialog).toHaveCount(0);
    expect((await findQuestion(admin.request, `Find the next number: 2, 4, 8, ? (${suffix}-a)`)).category).toBe('Data interpretation');
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
  }
});
