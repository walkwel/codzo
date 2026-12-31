// Onboarding from end to end: HR shapes the form, email and pages, sends the links, and
// follows people through to approval; candidates verify, fill in, submit and ask questions.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, useLocalMail, watchErrors } from './helpers.js';
import { aPdf, aPhoto, addPerson, fillForm, inbox, ok, resetOnboarding, step, verify } from './onboarding-helpers.js';

test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');

// The email preview is a sandboxed frame without scripts; Playwright's tracing tries to add one there.
const ours = (errors, extra) => errors.filter((e) => !/about:srcdoc/.test(e) && !(extra && extra.test(e)));

let admin;
const people = []; // removed at the end, so a shared test server stays tidy
test.beforeAll(async ({ browser, baseURL }) => {
  admin = await adminContext(browser, baseURL, { acceptDownloads: true, permissions: ['clipboard-read', 'clipboard-write'] });
  await useLocalMail(admin.request);
});
test.beforeEach(async () => {
  await resetOnboarding(admin.request);
});
test.afterAll(async () => {
  if (!admin) return;
  await resetOnboarding(admin.request);
  const { people: all } = await ok(api(admin.request, 'GET', '/admin/onboarding'));
  for (const p of all.filter((x) => people.includes(x.email))) await api(admin.request, 'DELETE', `/admin/onboarding/people/${p.id}`);
  await admin.close();
});

const student = (name) => {
  const email = `${name.split(' ')[0]}.${unique()}@college.example`.toLowerCase();
  people.push(email);
  return { name, email };
};
const openTab = async (page, tab) => {
  if (!page.url().includes('/admin')) await page.goto('/admin');
  await page.locator('.sidebar').getByRole('button', { name: /^Onboarding/ }).click();
  await page.locator('.oa-nav').getByRole('button', { name: tab }).click();
};
const row = (page, name) => page.locator('.oa-row', { hasText: name });
const toast = (page) => page.locator('.oa-toast');
const save = async (page, said) => {
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(toast(page)).toContainText(said);
};

test('HR selects the shortlisted candidates of an assessment, checks the email and sends', async ({ baseURL, browser }, testInfo) => {
  const errors = [];
  const suffix = unique();
  const assessment = await createAssessment(admin.request, {
    title: `Onboarding drive ${suffix}`, duration_minutes: 45, allow_written: true,
    sets: [{ name: 'Campus', problems: [{ problem_id: 'two-sum', points: 50 }] }], proctoring: { lockdown: false, camera: 'off', screen: 'off' },
  });
  const joined = [];
  for (const name of ['Aarav Mehta', 'Diya Kapoor', 'Kabir Rao']) {
    const s = student(name);
    const lab = await browser.newContext({ baseURL });
    await joinAs(lab.request, assessment.join_code, { ...s, phone: '98765 43210' });
    await lab.close();
    joined.push(s);
  }
  const { candidates } = await ok(api(admin.request, 'GET', `/admin/onboarding/eligible?assessment_id=${assessment.id}`));
  expect(candidates).toHaveLength(3);
  for (const c of candidates.filter((x) => x.name !== 'Kabir Rao')) await ok(api(admin.request, 'PUT', `/admin/candidates/${c.id}/review`, { decision: 'shortlisted', note: '' }));

  const page = await admin.newPage();
  watchErrors(page, errors);
  await openTab(page, 'People');
  await page.getByRole('button', { name: 'Start onboarding' }).first().click();
  const wizard = page.getByRole('dialog', { name: 'Start onboarding' });
  await wizard.getByLabel('Assessment', { exact: true }).selectOption(assessment.id);
  await expect(wizard.locator('.oa-candidate:not(.head)')).toHaveCount(3);
  await wizard.getByRole('button', { name: /Shortlisted/ }).click();
  await expect(wizard.locator('.oa-candidate:not(.head)')).toHaveCount(2);
  await wizard.getByLabel('Select everyone shown').check();
  await expect(wizard.locator('.oa-chosen h3 span')).toHaveText('2');
  await captureSurface(page, testInfo, 'onboarding-choose-people', [1440, 390]);

  // Leaving by accident asks first, and keeps the selection.
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Leave without sending?' })).toBeVisible();
  await page.getByRole('button', { name: 'Cancel' }).click();
  await expect(wizard.locator('.oa-chosen h3 span')).toHaveText('2');

  // Pasted emails find people too, and say who wasn't found.
  await wizard.getByRole('button', { name: /Shortlisted/ }).click();
  await wizard.getByRole('button', { name: 'Paste emails' }).click();
  await wizard.getByLabel("Paste the selected students' email addresses").fill(`${joined[2].email.toUpperCase()}; nobody.${suffix.toLowerCase()}@college.example`);
  await wizard.getByRole('button', { name: 'Find and select them' }).click();
  await expect(wizard.locator('.oa-paste')).toContainText('1 person added.');
  await expect(wizard.locator('.oa-paste')).toContainText(`Not found: nobody.${suffix.toLowerCase()}@college.example`);
  await expect(wizard.locator('.oa-chosen h3 span')).toHaveText('3');
  await wizard.getByRole('button', { name: 'Remove Kabir Rao' }).click();

  // A wrong phone number would lock them out, so it stops the send.
  await wizard.getByRole('button', { name: 'Edit Aarav Mehta' }).click();
  await wizard.locator('.oa-fix').getByLabel('Phone').fill('12345');
  await expect(wizard.getByRole('button', { name: 'Continue with 2' })).toBeDisabled();
  await wizard.locator('.oa-fix').getByLabel('Phone').fill('98765 43210');
  await wizard.getByRole('button', { name: 'Continue with 2' }).click();

  await expect(wizard.frameLocator('iframe').getByText('Start my onboarding')).toBeVisible();
  await captureSurface(page, testInfo, 'onboarding-check-and-send', [1440, 390]);
  await wizard.getByRole('button', { name: 'Send to 2 people' }).click();
  await expect(wizard.getByRole('heading', { name: '2 emails are on the way' })).toBeVisible();
  await wizard.getByRole('button', { name: 'See everyone' }).click();
  await expect(row(page, joined[0].email)).toContainText('Not started');
  await expect(row(page, joined[2].email)).toHaveCount(0);

  for (const s of joined.slice(0, 2)) {
    await expect.poll(async () => (await inbox(admin.request, s.email)).length, { timeout: 20_000 }).toBe(1);
    const [message] = await inbox(admin.request, s.email);
    expect(message.subject).toBe(`Welcome to Walkwel, ${s.name.split(' ')[0]}! Complete your joining form`);
    expect(message.text).toMatch(/\/onboarding\/[\w-]{30,}/);
  }
  // Someone already in onboarding can't be added twice.
  await page.getByRole('button', { name: 'Start onboarding' }).first().click();
  await wizard.getByLabel('Assessment', { exact: true }).selectOption(assessment.id);
  await expect(wizard.locator('.oa-candidate', { hasText: joined[0].email })).toContainText('In onboarding');
  await expect(wizard.getByLabel('Select Aarav Mehta')).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(wizard).toHaveCount(0);
  await captureSurface(page, testInfo, 'onboarding-people');
  await page.close();
  expect(ours(errors)).toEqual([]);
});

test('HR changes the form, the emails, the ending page, the company brief and the options', async ({ browser, baseURL }, testInfo) => {
  const errors = [];
  const page = await admin.newPage();
  watchErrors(page, errors);
  await openTab(page, 'Joining form');
  await page.getByRole('button', { name: 'Customise the form' }).click();
  const builder = page.getByRole('dialog', { name: 'Form builder' });
  const settings = builder.locator('.oa-settings');

  // Optional, a hint, a ready-made question, and one moved down.
  await builder.getByRole('button', { name: "Edit Father's name" }).click();
  await settings.getByRole('switch', { name: /Required/ }).uncheck({ force: true });
  await settings.getByLabel('Help text').fill('As written on your marksheet.');
  await builder.getByRole('button', { name: 'Add a question to About you' }).click();
  await captureSurface(page, testInfo, 'onboarding-add-question', [1440, 390]);
  await builder.getByRole('button', { name: 'Blood group' }).click();
  await settings.getByText('Fill it in for them').click();
  await settings.getByLabel('Starting answer').selectOption('B+');
  await settings.getByRole('button', { name: 'Move up' }).click();

  // Undo and redo.
  const labels = () => builder.locator('.ob-stage .ob-field label > span:first-child').allInnerTexts();
  await builder.getByRole('button', { name: 'Undo' }).click();
  expect((await labels()).at(-1)).toContain('Blood group');
  await builder.getByRole('button', { name: 'Redo' }).click();
  expect((await labels()).at(-1)).not.toContain('Blood group');

  // A smaller resume, a hidden section, and a new one with a repeating group.
  const outline = builder.locator('.oa-outline');
  await outline.getByRole('button', { name: /^Resume & certificates/ }).click();
  await builder.getByRole('button', { name: 'Edit Latest resume' }).click();
  for (let i = 0; i < 4; i += 1) await settings.getByRole('button', { name: 'Less: Largest size' }).click();
  await expect(settings.getByRole('group', { name: 'Largest size' })).toContainText('1 MB');
  await outline.getByRole('button', { name: /^References/ }).click();
  await settings.getByRole('switch', { name: /Hide this section/ }).check({ force: true });
  await outline.getByRole('button', { name: 'Add a section' }).click();
  await settings.getByLabel('Section title').fill('Equipment');
  await settings.getByRole('radio', { name: 'laptop' }).or(settings.getByRole('radiogroup', { name: 'Icon' }).getByRole('radio').nth(4)).first().click();
  await builder.getByRole('button', { name: 'Edit New question' }).click();
  await settings.getByLabel('Question', { exact: true }).fill('');
  await settings.getByLabel('Kind of answer').selectOption('list');
  await settings.getByLabel('What each entry is called').fill('device');

  // A question without words can't be saved, and the builder points at it.
  await builder.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(builder.getByRole('alert').first()).toBeVisible();
  await expect(settings.getByLabel('Question', { exact: true })).toHaveAttribute('aria-invalid', 'true');
  await settings.getByLabel('Question', { exact: true }).fill('Devices you will bring');
  await expect(settings.locator('.ob-problem')).toHaveCount(0);
  await captureSurface(page, testInfo, 'onboarding-builder', [1440, 390]);

  // The preview is the candidate's page, with the changes in it, on a computer and a phone.
  await builder.getByRole('radio', { name: 'Preview' }).click();
  await expect(builder.locator('.ob-stage')).toContainText('Devices you will bring');
  await builder.getByRole('button', { name: 'Add another device' }).click();
  await expect(builder.locator('.ob-row')).toHaveCount(2);
  await captureSurface(page, testInfo, 'onboarding-preview', [1440, 390]);
  await builder.getByRole('radio', { name: 'Phone' }).click();
  await expect(builder.locator('.ob-compact')).toBeVisible();
  await expect(builder.locator('.ob-rail')).toBeHidden();
  await builder.getByRole('radio', { name: 'Edit', exact: true }).click();
  await save(builder.page(), 'Form saved.');
  await builder.getByRole('button', { name: 'Close the builder' }).click();

  // Emails: the link can't be left out; the preview follows; a test arrives.
  await page.locator('.oa-nav').getByRole('button', { name: 'Emails' }).click();
  await page.getByLabel('Subject').fill('{first_name}, your Walkwel joining form is ready');
  await expect(page.locator('.oa-mail-head strong')).toHaveText('Asha, your Walkwel joining form is ready');
  const message = page.getByLabel('Message');
  const words = await message.inputValue();
  await message.fill('Hi {name}, welcome!');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.locator('.oa-entry.bad', { hasText: 'Message' })).toContainText('{link}');
  await message.fill(words.replace('Hi {name},', 'Dear {name},'));
  const tester = `hr-test-${unique()}@walkwel-qa.example`.toLowerCase();
  await page.getByLabel('Send yourself a test').fill(tester);
  await page.getByRole('button', { name: 'Send test' }).click();
  await expect(page.locator('.oa-test')).toContainText(`Sent to ${tester}`, { timeout: 20_000 });
  expect((await inbox(admin.request, tester))[0].text).toContain('Dear Asha Verma,');
  await captureSurface(page, testInfo, 'onboarding-emails');
  await save(page, 'Emails saved.');

  await page.locator('.oa-nav').getByRole('button', { name: 'Ending page' }).click();
  await page.getByLabel('Headline').fill('See you soon, {first_name}!');
  await page.getByRole('button', { name: 'Add something to bring' }).click();
  await page.getByLabel(/^Item \d+$/).last().fill('A filled bank mandate form');
  // Each title has room for its words.
  expect(await page.getByLabel('Item 2', { exact: true }).evaluate((box) => box.scrollWidth - box.clientWidth)).toBeLessThanOrEqual(1);
  await expect(page.locator('.oa-live')).toContainText('See you soon, Asha!');
  await expect(page.locator('.oa-live')).toContainText('A filled bank mandate form');
  await captureSurface(page, testInfo, 'onboarding-ending-page-editor');
  await save(page, 'Ending page saved.');

  // The whole page in full screen, on a computer and on a phone; the company brief opens over it.
  await page.getByRole('button', { name: 'Full screen, as candidates see it' }).click();
  const whole = page.getByRole('dialog', { name: 'The ending page, as candidates see it' });
  await expect(whole.getByRole('heading', { name: 'See you soon, Asha!' }).first()).toBeInViewport();
  const columns = () => whole.locator('.ob-bring ul').evaluate((list) => getComputedStyle(list).gridTemplateColumns.split(' ').length);
  expect(await columns()).toBe(3);
  await whole.getByRole('radio', { name: 'Phone' }).click();
  expect(await columns()).toBe(1);
  await captureSurface(page, testInfo, 'onboarding-ending-page-full', [1440, 390]);
  await whole.getByRole('button', { name: /^Get to know Walkwel/ }).click();
  const brief = page.getByRole('dialog', { name: 'About Walkwel' });
  await expect(brief).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(brief).toHaveCount(0);
  await expect(whole).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(whole).toHaveCount(0);

  await page.locator('.oa-nav').getByRole('button', { name: 'Company brief' }).click();
  await page.getByLabel('Headline').fill('Welcome to the studio.');
  // The way to the website: only a web page will do, and "https://" can be left out.
  const site = page.locator('.oa-live .cb-site').first();
  await expect(site).toHaveAttribute('href', 'https://walkweltech.com');
  await page.getByLabel('Web address').fill('mailto:hr@walkweltech.com');
  await expect(site).toHaveCount(0);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.locator('.oa-entry.bad', { hasText: 'Web address' })).toBeVisible();
  await page.getByLabel('Web address').fill('walkweltech.com/careers');
  await page.getByLabel('Words on the link').fill('See our open roles');
  await expect(site).toHaveText('See our open roles');
  await expect(site).toHaveAttribute('href', 'https://walkweltech.com/careers');
  await page.getByRole('button', { name: 'Hide Walkwel in numbers' }).click();
  await page.getByRole('button', { name: 'Add a part' }).click();
  await page.getByRole('button', { name: /^Photo/ }).click();
  await page.locator('.oa-block-body').getByLabel('Title', { exact: true }).fill('Our Mohali office');
  await page.locator('.oa-photo input[type=file]').setInputFiles(aPhoto('office.png'));
  await expect(page.locator('.oa-photo img')).toBeVisible();
  await captureSurface(page, testInfo, 'onboarding-company-editor');
  await save(page, 'Company brief saved.');
  await expect(page.getByLabel('Web address')).toHaveValue('https://walkweltech.com/careers');

  await page.locator('.oa-nav').getByRole('button', { name: 'Options' }).click();
  await page.getByLabel('Phone').fill('0172 500 1234');
  await captureSurface(page, testInfo, 'onboarding-options');
  await save(page, 'Options saved.');

  // Someone else saved meanwhile: nothing is overwritten.
  const { options } = await ok(api(admin.request, 'GET', '/admin/onboarding/config'));
  await page.getByRole('button', { name: 'More: Days a link works' }).click();
  await ok(api(admin.request, 'PUT', '/admin/onboarding/config/options', { version: options.version, value: { ...options.value, link_days: 21 } }));
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Someone else saved this first')).toBeVisible();
  await page.getByRole('button', { name: 'Load their version' }).click();
  await expect(page.getByRole('group', { name: 'Days a link works' })).toContainText('21 days');

  // And the candidate gets exactly what HR made.
  const joiner = student('Ishaan Gill');
  const { path } = await addPerson(admin.request, joiner.name, joiner.email);
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const mine = await context.newPage();
  watchErrors(mine, errors);
  await verify(mine, admin.request, { path, email: joiner.email });
  await mine.getByRole('button', { name: "Let's begin" }).click();
  await expect(mine.getByLabel('Blood group')).toHaveValue('B+');
  await expect(mine.locator('.ob-field', { hasText: "Father's name" }).first()).toContainText('Optional');
  await expect(mine.locator('.ob-field', { hasText: "Father's name" }).first()).toContainText('As written on your marksheet.');
  await expect(step(mine, 'References')).toHaveCount(0);
  await expect(step(mine, 'Equipment')).toHaveCount(1);
  await step(mine, 'Resume').click();
  const resume = mine.locator('.kind-file', { hasText: 'Latest resume' });
  await resume.locator('input[type=file]').setInputFiles(aPdf('big.pdf', 1_200_000));
  await expect(resume).toContainText('1 MB');
  await expect(resume.locator('.ob-problem, .ob-file.failed').first()).toBeVisible();
  await resume.locator('input[type=file]').setInputFiles(aPdf('resume.pdf'));
  await expect(resume.locator('.ob-file:not(.busy):not(.failed)', { hasText: 'resume.pdf' })).toBeVisible();
  await context.close();
  await page.close();
  expect(ours(errors, /status of 4(09|22)/)).toEqual([]);
});

test('HR plans the joining day; a joiner finds it on the ending page and walks through it, with the company brief apart', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(180_000);
  const errors = [];
  const soon = new Date(Date.now() + 20 * 86_400_000);
  const iso = [soon.getFullYear(), String(soon.getMonth() + 1).padStart(2, '0'), String(soon.getDate()).padStart(2, '0')].join('-');
  const named = (part, width) => soon.toLocaleDateString('en-GB', { [part]: width });

  const page = await admin.newPage();
  watchErrors(page, errors, 'hr: ');

  // While an update goes live, the page can be ahead of the server for a moment: it says so and waits.
  await page.route('**/admin/onboarding/config', async (route) => {
    const response = await route.fetch();
    const { day, ...older } = await response.json();
    await route.fulfill({ response, json: older });
  });
  await page.goto('/admin');
  await page.locator('.sidebar').getByRole('button', { name: /^Onboarding/ }).click();
  await expect(page.getByRole('heading', { name: 'Onboarding is being updated' })).toBeVisible();
  await captureSurface(page, testInfo, 'onboarding-older-server');
  await page.unroute('**/admin/onboarding/config');
  await page.getByRole('button', { name: 'Try again' }).click();
  await page.locator('.oa-nav').getByRole('button', { name: 'Joining day' }).click();

  const stops = page.locator('.oa-stops > li');
  const preview = page.locator('.oa-live');
  await expect(stops).toHaveCount(6);
  await expect(preview.getByRole('heading', { name: 'Hello, Day One!' })).toBeVisible();
  await page.getByLabel('Joining day', { exact: true }).fill(iso);
  await page.getByLabel('Headline').fill('Welcome aboard, {first_name}!');
  await expect(preview).toContainText('Welcome aboard, Asha!');

  // A new stop needs a name and an end after its start; the editor says so where it is.
  await page.getByRole('button', { name: 'Add a stop' }).click();
  const added = stops.last();
  await expect(added.getByLabel('Starts')).toHaveValue('19:30'); // an hour after the last one starts
  await added.getByLabel('Starts').fill('16:15');
  await added.getByLabel('Ends').fill('16:00');
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(added.locator('.oa-entry.bad')).toHaveCount(2);
  await added.getByLabel('Ends').fill('17:00');
  await added.getByLabel('Title', { exact: true }).fill('Chai with your batch');
  await expect(added.locator('.oa-entry.bad')).toHaveCount(0);
  await added.getByRole('button', { name: 'Icon of this stop' }).click();
  await added.getByRole('radio', { name: 'coffee' }).click();
  await added.getByRole('button', { name: 'Add an activity' }).click();
  await added.getByLabel('Activity 1', { exact: true }).fill('Office terrace');
  await added.getByLabel('About activity 1').fill('Samosas are on us');

  // The stop before runs into it: allowed, but pointed out.
  const mentors = stops.filter({ hasText: 'Meet your mentors and managers' });
  await mentors.getByRole('button', { expanded: false }).first().click();
  await expect(mentors).toContainText('This ends after “Chai with your batch” starts, at 4:15 pm.');
  await mentors.getByLabel('Ends').fill('16:15');
  await expect(mentors).not.toContainText('This ends after');
  await page.getByRole('button', { name: 'Hide Induction session' }).click();
  const order = ['Arrival and registration', 'Formalities, office tour and lunch', 'Meet your mentors and managers', 'Chai with your batch', 'Leadership interaction', 'Day closure with HR'];
  await expect(preview.locator('.jd-stop h3')).toHaveText(order); // by the clock, without the hidden one
  await captureSurface(page, testInfo, 'onboarding-joining-day-editor');
  await save(page, 'Joining day saved.');
  // Full screen opens at the day, as it stands on the ending page.
  await page.getByRole('button', { name: 'Full screen, as candidates see it' }).click();
  const full = page.getByRole('dialog', { name: 'The ending page, as candidates see it' });
  await expect(full.getByRole('heading', { name: 'Welcome aboard, Asha!' })).toBeInViewport();
  await full.getByRole('button', { name: 'Walk through the day' }).click();
  await expect(full.locator('.jd-spots [aria-current="step"]')).toHaveAccessibleName('9:30 am, Arrival and registration');
  await page.keyboard.press('Escape');
  await expect(full).toHaveCount(0);

  // One question is enough here: the form has its own test.
  const { form } = await ok(api(admin.request, 'GET', '/admin/onboarding/config'));
  const about = { id: 'about', title: 'About you', description: '', icon: 'user', fields: [{ id: 'full_name', type: 'text', label: 'Full name', required: true, prefill: 'name' }] };
  await ok(api(admin.request, 'PUT', '/admin/onboarding/config/form', { version: form.version, value: { ...form.value, sections: [about] } }));
  const simran = student('Simran Bedi');
  const { path } = await addPerson(admin.request, simran.name, simran.email);
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const mine = await context.newPage();
  watchErrors(mine, errors, 'candidate: ');
  await verify(mine, admin.request, { path, email: simran.email });
  await mine.getByRole('button', { name: "Let's begin" }).click();
  await step(mine, 'Review').click();
  await mine.getByRole('button', { name: 'Submit my form' }).click();
  await expect(mine.getByRole('heading', { name: "You're all set, Simran!" })).toBeVisible();

  // Their page, top to bottom: what to bring, the way to the company brief, the day, questions.
  // The day is there without a click; the brief isn't.
  expect(await mine.locator('.ob-finish').evaluate((x) => [...x.querySelectorAll('.ob-finish-hero, .ob-bring, .ob-explore, .jd, .ob-questions')].map((part) => part.className.split(' ').at(-1)))).toEqual(['ob-finish-hero', 'ob-bring', 'ob-explore', 'jd', 'ob-questions']);
  const jd = mine.getByRole('region', { name: 'Your joining day' });
  await expect(jd.locator('.jd-stop h3')).toHaveText(order);
  await expect(mine.locator('.cb')).toHaveCount(0);

  // The brief is a view of its own, with the way to Walkwel's website, which isn't told where from.
  const card = mine.getByRole('button', { name: /^Get to know Walkwel/ });
  await card.click();
  const brief = mine.getByRole('dialog', { name: 'About Walkwel' });
  await expect(brief.getByRole('heading', { name: 'Build what matters. Grow where you belong.' })).toBeInViewport();
  await expect(brief.locator('.jd')).toHaveCount(0);
  const links = brief.getByRole('link', { name: 'Visit walkweltech.com' });
  await expect(links).toHaveCount(2); // at the top and at the end
  await expect(brief.locator('a')).toHaveCount(2);
  for (const link of await links.all()) {
    await expect(link).toHaveAttribute('href', 'https://walkweltech.com');
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  }
  let asked;
  await context.route('https://walkweltech.com/**', (route) => {
    asked = route.request().headers();
    return route.fulfill({ contentType: 'text/html', body: '<title>Walkwel</title>' });
  });
  const [site] = await Promise.all([context.waitForEvent('page'), links.first().click()]);
  await expect(site).toHaveTitle('Walkwel');
  expect(asked.referer).toBeUndefined();
  await site.close();
  await mine.keyboard.press('Escape');
  await expect(brief).toHaveCount(0);
  await expect(card).toBeFocused();

  await mine.getByRole('button', { name: 'See your joining day' }).click();
  await expect(jd.getByRole('heading', { name: 'Welcome aboard, Simran!' })).toBeInViewport();
  await expect(jd).toContainText(`${named('weekday', 'long')}, ${soon.getDate()} ${named('month', 'long')} ${soon.getFullYear()}`);
  await expect(jd.getByRole('timer')).toHaveAccessibleName(/^(19|20) days to go$/);

  // From stop to stop: Next, the arrow keys, a tap on a time, and Play, which stops when touched.
  const now = jd.locator('.jd-spots [aria-current="step"]');
  await jd.getByRole('button', { name: 'Walk through the day' }).click();
  await expect(now).toHaveAccessibleName('9:30 am, Arrival and registration');
  await jd.getByRole('button', { name: 'Next, 12:30 pm Formalities, office tour and lunch' }).click();
  await expect(now).toHaveAccessibleName('12:30 pm, Formalities, office tour and lunch');
  await mine.keyboard.press('ArrowRight');
  await expect(now).toHaveAccessibleName('2:30 pm, Meet your mentors and managers');
  await jd.getByRole('button', { name: '4:15 pm, Chai with your batch', exact: true }).click();
  await expect(now).toHaveAccessibleName('4:15 pm, Chai with your batch');
  await expect(jd.locator('.jd-stop.on')).toContainText('Samosas are on us');
  await expect(jd).not.toContainText('Induction session');
  await jd.getByRole('button', { name: 'Play the day' }).click();
  await expect(now).toHaveAccessibleName('5:00 pm, Leadership interaction', { timeout: 9_000 });
  await expect(jd.getByRole('button', { name: 'Pause' })).toBeVisible();
  await mine.mouse.move(900, 500);
  await mine.mouse.wheel(0, 4);
  await expect(jd.getByRole('button', { name: 'Play the day' })).toBeVisible();
  await captureSurface(mine, testInfo, 'onboarding-joining-day');

  // On a phone the dial is a strip right below the page's header, and nothing runs off the side.
  await mine.setViewportSize({ width: 360, height: 740 });
  await jd.getByRole('button', { name: '12:30 pm, Formalities, office tour and lunch', exact: true }).click();
  await expect(now).toHaveAccessibleName('12:30 pm, Formalities, office tour and lunch');
  await expect.poll(async () => {
    const [head, strip, stop] = await Promise.all(['.ob-bar-top', '.jd-dial', '.jd-stop.on .jd-card'].map((part) => mine.locator(part).boundingBox()));
    return Math.abs(strip.y - head.height) < 2 && stop.y >= strip.y + strip.height && stop.y < strip.y + strip.height + 40;
  }).toBe(true);
  expect(await mine.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);

  // The send-off, and then the questions.
  await jd.getByRole('button', { name: /^That's day one/ }).click();
  await expect(jd.getByRole('heading', { name: 'See you soon, Simran!' })).toBeInViewport();
  await expect(jd).toContainText('Smart casuals');
  await mine.locator('.ob-bar-top').getByRole('button', { name: 'Ask HR' }).click();
  await expect(mine.getByRole('heading', { name: 'Have a question?' })).toBeInViewport();
  const question = mine.getByPlaceholder('Type your question…');
  await question.fill('Is there parking');
  await question.press('ArrowLeft'); // moves in the words, not through the day
  await question.pressSequentially('?');
  await expect(question).toHaveValue('Is there parkin?g');

  // Switched off, the page goes on from the company to the questions.
  const { day } = await ok(api(admin.request, 'GET', '/admin/onboarding/config'));
  await ok(api(admin.request, 'PUT', '/admin/onboarding/config/day', { version: day.version, value: { ...day.value, show: false } }));
  await mine.reload();
  await expect(card).toBeVisible();
  await expect(mine.locator('.ob-questions')).toBeVisible();
  await expect(mine.locator('.jd')).toHaveCount(0);
  await expect(mine.getByRole('button', { name: 'See your joining day' })).toHaveCount(0);
  await context.close();

  // A date that has passed is pointed out before the next group is started.
  await ok(api(admin.request, 'PUT', '/admin/onboarding/config/day', { version: day.version + 1, value: { ...day.value, date: '2026-01-05' } }));
  await page.reload();
  await openTab(page, 'People');
  await page.getByRole('button', { name: 'Start onboarding' }).first().click();
  const wizard = page.getByRole('dialog', { name: 'Start onboarding' });
  await wizard.getByRole('button', { name: 'Add by hand' }).click();
  const byHand = page.getByRole('dialog', { name: 'Add someone by hand' });
  await byHand.getByLabel('Name').fill('Tara Bose');
  await byHand.getByLabel('Email').fill('tara.bose@college.example');
  await byHand.getByLabel('Phone').fill('98765 43210');
  await byHand.getByRole('button', { name: /^Add/ }).click();
  await wizard.getByRole('button', { name: 'Continue with 1' }).click();
  await expect(wizard.locator('.oa-banner')).toContainText('Their page will still say Monday, 5 January 2026.');
  await captureSurface(page, testInfo, 'onboarding-joining-day-passed', [1440, 390]);
  await wizard.getByRole('button', { name: 'Change the date' }).click();
  await expect(page.getByLabel('Joining day', { exact: true })).toHaveValue('2026-01-05');
  await expect(page.locator('.oa-edit')).toContainText('Monday, 5 January 2026 has passed.');
  await page.close();
  expect(ours(errors, /status of 4(09|22)/)).toEqual([]);
});

test('only the invited person gets in, and only with their own email, phone and code', async ({ browser, baseURL }, testInfo) => {
  const asha = student('Asha Verma');
  const ravi = student('Ravi Kumar');
  const { path, id } = await addPerson(admin.request, asha.name, asha.email);
  await addPerson(admin.request, ravi.name, ravi.email);
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();

  await page.goto('/onboarding/not-a-real-link-000000000000000000000000000');
  await expect(page.getByRole('heading', { name: /link/i })).toBeVisible();
  await expect(page.getByLabel('Registered email')).toHaveCount(0);
  await captureSurface(page, testInfo, 'onboarding-wrong-link', [1440, 390]);

  await page.goto(path);
  await expect(page.getByText('Use only your registered email.')).toBeVisible();
  await captureSurface(page, testInfo, 'onboarding-verify');
  const attempt = async (email, phone) => {
    await page.getByLabel('Registered email').fill(email);
    await page.getByLabel('Phone number').fill(phone);
    await page.getByRole('button', { name: 'Email me a code' }).click();
  };
  await attempt('not-an-email', '12');
  await expect(page.locator('.field-error, .ob-verify [role=alert]').first()).toBeVisible();
  // Another selected student's own details don't open this link, nor does a wrong phone.
  await attempt(ravi.email, '9876543210');
  const refused = await page.locator('.ob-verify .ob-problem.big').innerText();
  await attempt(asha.email, '9000000001');
  await expect(page.locator('.ob-verify .ob-problem.big')).toHaveText(refused); // the same words: nothing is given away
  expect(await inbox(admin.request, ravi.email)).toHaveLength(0);
  expect(await inbox(admin.request, asha.email)).toHaveLength(0);
  // The form can't be read without verifying.
  expect((await api(context.request, 'GET', '/onboarding/me')).status).toBe(401);

  await attempt(asha.email.toUpperCase(), '+91 98765-43210');
  await expect(page.getByRole('heading', { name: 'Check your inbox' })).toBeVisible();
  await expect.poll(async () => (await inbox(admin.request, asha.email)).length, { timeout: 20_000 }).toBe(1);
  const right = (await inbox(admin.request, asha.email))[0].text.match(/\b(\d{6})\b/)[1];
  await captureSurface(page, testInfo, 'onboarding-code');
  await page.getByLabel('Digit 1').fill(right === '111111' ? '222222' : '111111');
  await expect(page.locator('.ob-verify .ob-problem.big')).toBeVisible();
  await page.getByLabel('Digit 1').fill(right);
  await expect(page.getByRole('button', { name: "Let's begin" })).toBeVisible();
  await captureSurface(page, testInfo, 'onboarding-welcome');

  // The link alone is not enough on another computer.
  const other = await browser.newContext({ baseURL });
  const theirs = await other.newPage();
  await theirs.goto(path);
  await expect(theirs.getByLabel('Registered email')).toBeVisible();
  await other.close();

  // HR switches the link off: the open page stops too.
  await ok(api(admin.request, 'POST', `/admin/onboarding/people/${id}/access/close`));
  await page.reload();
  await expect(page.getByRole('button', { name: "Let's begin" })).toHaveCount(0);
  expect((await api(context.request, 'GET', '/onboarding/me')).status).toBeGreaterThanOrEqual(400);
  await context.close();
});

test('a joiner fills in the whole form, submits, reads the brief and asks; HR answers, asks for a change and approves', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  const errors = [];
  const neha = student('Neha Sidhu');
  const { path } = await addPerson(admin.request, neha.name, neha.email);
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const mine = await context.newPage();
  watchErrors(mine, errors, 'candidate: ');
  await verify(mine, admin.request, { path, email: neha.email });
  await mine.getByRole('button', { name: "Let's begin" }).click();

  // Saved as they type: a reload brings it back.
  await mine.getByLabel(/^Father's name/).fill('Harjit Singh Sidhu');
  await expect(mine.locator('.ob-save').first()).toContainText('All changes saved');
  await mine.reload();
  await expect(mine.getByLabel(/^Father's name/)).toHaveValue('Harjit Singh Sidhu');
  await captureSurface(mine, testInfo, 'onboarding-form-step');

  // The same form in a second tab never overwrites the first.
  const second = await context.newPage();
  await second.goto(path);
  await expect(second.getByLabel(/^Father's name/)).toHaveValue('Harjit Singh Sidhu');
  await second.getByLabel(/^Parent \/ guardian's name/).fill('Simran Sidhu');
  await expect(second.locator('.ob-save').first()).toContainText('All changes saved');
  await mine.getByLabel(/^Parent \/ guardian's name/).fill('Someone Else');
  await mine.getByRole('button', { name: 'Load the latest' }).click();
  await expect(mine.getByLabel(/^Parent \/ guardian's name/)).toHaveValue('Simran Sidhu');
  await second.close();

  // Submitting early leads to what is missing.
  await step(mine, 'Review').click();
  await expect(mine.locator('.ob-stage')).toContainText(/left|needed/i);
  await captureSurface(mine, testInfo, 'onboarding-review-incomplete', [1440, 390]);

  await fillForm(mine);
  await captureSurface(mine, testInfo, 'onboarding-review');
  await mine.getByRole('button', { name: 'Submit my form' }).click();
  await expect(mine.getByRole('heading', { name: "You're all set, Neha!" })).toBeVisible();
  await expect(mine.getByText('Original educational certificates')).toBeVisible();
  await mine.waitForTimeout(900); // the opening animation
  await captureSurface(mine, testInfo, 'onboarding-ending-page');
  await mine.reload();
  await expect(mine.getByRole('heading', { name: "You're all set, Neha!" })).toBeVisible();
  await expect(mine.locator('.ob-stage')).toHaveCount(0); // the form never comes back

  // The brief is for reading here: no file, no link to one, and printing hides it.
  await mine.locator('.ob-explore').click();
  const brief = mine.locator('.cb');
  await expect(brief).toBeVisible();
  await expect(brief.locator('a[download], a[href$=".pdf"]')).toHaveCount(0);
  await mine.emulateMedia({ media: 'print' });
  await expect(brief).toBeHidden();
  await mine.emulateMedia({ media: 'screen' });
  await captureSurface(mine, testInfo, 'onboarding-company-brief', [1440, 390]);
  await mine.keyboard.press('Escape');
  await expect(brief).toHaveCount(0);

  await mine.getByPlaceholder('Type your question…').fill('Is there parking for two-wheelers?');
  await mine.locator('.ob-questions').getByRole('button', { name: 'Ask HR' }).click();
  await expect(mine.locator('.ob-bubble')).toContainText('Is there parking for two-wheelers?');

  // HR sees both, answers, and reads the form.
  const page = await admin.newPage();
  watchErrors(page, errors, 'hr: ');
  await openTab(page, 'Questions');
  await page.locator('.oa-inbox li button', { hasText: neha.name }).click();
  await captureSurface(page, testInfo, 'onboarding-questions');
  await page.getByPlaceholder('Reply to Neha…').fill('Yes, in the basement. Tell the guard you are joining Walkwel.');
  await page.getByRole('button', { name: 'Send reply' }).click();
  await expect(toast(page)).toContainText('Reply sent.');
  await expect.poll(async () => (await inbox(admin.request, neha.email)).some((m) => m.text.includes('in the basement')), { timeout: 20_000 }).toBe(true);
  // The answer shows at the top of the page, and counts as read once it has been on screen.
  await mine.setViewportSize({ width: 1440, height: 1000 });
  await mine.reload();
  const ask = mine.locator('.ob-bar-top').getByRole('button', { name: /^Ask HR/ });
  await expect(ask).toContainText('1');
  await expect(mine.getByLabel('1 new reply')).toBeVisible();
  await expect(mine.locator('.ob-chat')).toContainText('Yes, in the basement.');
  await expect(mine.locator('.ob-chat')).not.toContainText(process.env.WALKWEL_E2E_ADMIN_USERNAME); // candidates see "HR", not a login name
  await ask.click();
  await expect(mine.locator('.ob-chat').getByText('Yes, in the basement.')).toBeInViewport();
  await expect(mine.getByLabel('1 new reply')).toHaveCount(0);

  await page.locator('.oa-nav').getByRole('button', { name: 'People' }).click();
  await expect(row(page, neha.email)).toContainText('To review');
  await row(page, neha.email).getByRole('button', { name: /Review|Open/ }).click();
  const drawer = page.getByRole('dialog', { name: neha.name });
  await drawer.getByRole('tab', { name: 'Details & documents' }).click();
  await expect(drawer).toContainText('Harjit Singh Sidhu');
  await expect(drawer.locator('.oa-doc').first()).toBeVisible();
  await captureSurface(page, testInfo, 'onboarding-person');
  for (const [button, name] of [['Form PDF', /\.pdf$/], ['Everything (ZIP)', /\.zip$/]]) {
    const [download] = await Promise.all([page.waitForEvent('download'), drawer.getByRole('button', { name: button }).click()]);
    expect(download.suggestedFilename()).toMatch(name);
    expect(await download.failure()).toBeNull();
  }
  await drawer.getByLabel('Private note').fill('Joining on the 18th, morning batch.');
  await drawer.getByRole('tab', { name: 'Activity' }).click();
  await expect(toast(page)).toContainText('Note saved.');
  await expect(drawer).toContainText('Submitted the form');
  await captureSurface(page, testInfo, 'onboarding-person-activity', [1440, 390]);

  // One thing to correct: the form opens again with every answer kept.
  await drawer.getByRole('button', { name: 'Ask for changes' }).click();
  await page.getByLabel('What should they correct?').fill("Please write your father's full name as on his Aadhaar.");
  await page.getByRole('button', { name: 'Reopen and send' }).click();
  await expect(drawer).toContainText('Changes asked');
  await mine.reload();
  await expect(mine.getByText("Please write your father's full name as on his Aadhaar.").first()).toBeVisible();
  await captureSurface(mine, testInfo, 'onboarding-changes-asked');
  if (await mine.getByRole('button', { name: /Let's begin|Continue my form|Open my form/ }).count()) await mine.getByRole('button', { name: /Let's begin|Continue my form|Open my form/ }).click();
  await step(mine, 'About you').click();
  await expect(mine.getByLabel(/^Father's name/)).toHaveValue('Harjit Singh Sidhu');
  await mine.getByLabel(/^Father's name/).fill('Harjit Singh Sidhu Brar');
  await expect(mine.locator('.ob-save').first()).toContainText('All changes saved');
  await step(mine, 'Review').click();
  await mine.getByRole('button', { name: 'Submit my form' }).click();
  await expect(mine.getByRole('heading', { name: "You're all set, Neha!" })).toBeVisible();
  await context.close();

  await page.keyboard.press('Escape');
  await row(page, neha.email).getByRole('button', { name: /Review|Open/ }).click();
  await expect(drawer).toContainText('Harjit Singh Sidhu Brar');
  await drawer.getByRole('button', { name: 'Approve' }).click();
  await expect(toast(page)).toContainText("Neha Sidhu's form is approved.");
  await expect(drawer).toContainText('Approved');

  await drawer.getByRole('button', { name: 'More actions' }).click();
  await drawer.getByRole('menuitem', { name: 'Copy their link' }).click();
  await expect(toast(page)).toContainText('Link copied.');
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain('/onboarding/');
  await page.keyboard.press('Escape');

  // Everyone, as files.
  for (const [button, name] of [['Spreadsheet', /\.csv$/], ['All forms & documents', /\.zip$/]]) {
    const [download] = await Promise.all([page.waitForEvent('download'), page.getByRole('button', { name: button }).click()]);
    expect(download.suggestedFilename()).toMatch(name);
    expect(await download.failure()).toBeNull();
  }

  // Deleting removes everything they gave us.
  await row(page, neha.email).getByRole('button', { name: /Review|Open/ }).click();
  await drawer.getByRole('button', { name: 'More actions' }).click();
  await drawer.getByRole('menuitem', { name: 'Delete this person' }).click();
  const [deleted] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === 'DELETE' && r.url().includes('/admin/onboarding/people/')),
    page.getByRole('button', { name: 'Delete everything' }).click(),
  ]);
  expect(deleted.status(), await deleted.text()).toBe(200);
  await expect(toast(page)).toContainText('Everything Neha Sidhu gave us has been deleted.');
  await expect(drawer).toHaveCount(0);
  await expect(row(page, neha.email)).toHaveCount(0);
  await page.close();
  expect(ours(errors, /status of 409/)).toEqual([]);
});

test('a weak connection loses nothing: replies that never reach the page, and a while without any connection', async ({ browser, baseURL }) => {
  test.setTimeout(120_000);
  const errors = [];
  const { form } = await ok(api(admin.request, 'GET', '/admin/onboarding/config'));
  const about = {
    id: 'about', title: 'About you', description: '', icon: 'user',
    fields: [
      { id: 'full_name', type: 'text', label: 'Full name', required: true, prefill: 'name' },
      { id: 'city', type: 'text', label: 'City', required: true },
      { id: 'state', type: 'text', label: 'State', required: true },
      { id: 'resume', type: 'file', label: 'Resume', required: true, max_files: 1, max_mb: 5, accept: ['pdf'] },
    ],
  };
  await ok(api(admin.request, 'PUT', '/admin/onboarding/config/form', { version: form.version, value: { ...form.value, sections: [about] } }));
  const meera = student('Meera Iyer');
  const { path } = await addPerson(admin.request, meera.name, meera.email);
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const mine = await context.newPage();
  watchErrors(mine, errors, 'candidate: ');
  await verify(mine, admin.request, { path, email: meera.email });
  await mine.getByRole('button', { name: "Let's begin" }).click();

  // The server does what it was asked, but its reply is lost on the way, or only the start of it arrives.
  const lose = (what, { cut = false } = {}) =>
    mine.route(
      what,
      async (route) => {
        const reply = await route.fetch();
        expect(reply.ok()).toBe(true);
        return cut ? route.fulfill({ status: reply.status(), contentType: 'application/json', body: (await reply.text()).slice(0, 9) }) : route.abort('connectionreset');
      },
      { times: 1 },
    );
  const unreachable = "Couldn't reach the server. Check your connection and try again.";
  const saving = mine.locator('.ob-save').first();
  const saved = async (answers) => {
    await expect(saving).toContainText('All changes saved', { timeout: 15_000 });
    await expect(mine.locator('.ob-notice')).toHaveCount(0); // and nothing about another tab
    expect((await ok(api(context.request, 'GET', '/onboarding/me'))).answers).toMatchObject(answers);
  };

  await lose(/\/onboarding\/answers$/);
  await mine.getByLabel(/^City/).fill('Mohali');
  await expect(saving).toContainText('Not saved yet');
  await mine.getByLabel(/^State/).fill('Punjab'); // typed before the page knows
  await saved({ city: 'Mohali', state: 'Punjab' });

  await context.setOffline(true);
  await mine.getByLabel(/^City/).fill('Chandigarh');
  await expect(saving).toContainText('Not saved yet');
  await context.setOffline(false);
  await saved({ city: 'Chandigarh', state: 'Punjab' });

  // A document that did arrive is shown, not asked for again.
  await lose(/\/onboarding\/files\?/);
  await mine.locator('input[type=file]').setInputFiles(aPdf('resume.pdf'));
  await expect(mine.getByRole('button', { name: 'Remove resume.pdf' })).toBeVisible();
  await expect(mine.locator('.ob-file')).toHaveCount(1);
  await expect(mine.locator('.ob-file')).toContainText('Uploaded');

  // Submitting again after a lost reply is harmless.
  await step(mine, 'Review').click();
  await lose(/\/onboarding\/submit$/);
  await mine.getByRole('button', { name: 'Submit my form' }).click();
  await expect(mine.getByText(unreachable)).toBeVisible();
  await mine.getByRole('button', { name: 'Submit my form' }).click();
  await expect(mine.getByRole('heading', { name: "You're all set, Meera!" })).toBeVisible();

  await lose(/\/onboarding\/company$/, { cut: true });
  const card = mine.getByRole('button', { name: /^Get to know Walkwel/ });
  await card.click();
  await expect(card.getByRole('alert')).toHaveText(unreachable);
  await card.click();
  await expect(mine.getByRole('dialog', { name: 'About Walkwel' })).toBeVisible();
  await context.close();
  expect(ours(errors, /ERR_CONNECTION_RESET|ERR_INTERNET_DISCONNECTED/)).toEqual([]);
});
