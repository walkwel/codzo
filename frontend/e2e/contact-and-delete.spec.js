// Changes: the candidate sign-in asks for a phone number and an email address (both required,
// saved with the candidate and shown to administrators), and an administrator can delete an
// assessment from the Assessments page.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

function body(title, code) {
  return {
    title,
    duration_minutes: 40,
    join_code: code,
    sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
    proctoring: { lockdown: false, single_monitor: false, camera: 'off' },
    ready_page: { headline: 'Contact details' },
  };
}

async function openAdmin(admin, section) {
  const page = await admin.newPage();
  await page.goto('/');
  await expect(page.getByRole('heading', { name: /A good day to find great talent/ })).toBeVisible();
  await page.locator('.sidebar').getByRole('button', { name: section, exact: true }).click();
  return page;
}

test('the sign-in asks for a phone number and an email, and administrators see them', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const assessment = await createAssessment(admin.request, body(`Contact details ${suffix}`, `CON-${suffix}`));
  const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidate = await lab.newPage();
  watchErrors(candidate, errors, 'candidate: ');
  const joins = [];
  candidate.on('request', (request) => {
    if (request.url().includes('/candidate/join')) joins.push(JSON.parse(request.postData() || '{}'));
  });
  try {
    await candidate.goto('/');
    await expect(candidate.getByLabel('Assessment code')).toBeVisible();
    // Six required fields, each marked with a red asterisk drawn by CSS (the label text is unchanged).
    const labels = candidate.locator('.entry-card .field-required > span');
    await expect(labels).toHaveText(['Assessment code', 'Full name', 'Roll / admission number', 'Course / program', 'Phone number', 'Email address']);
    const colours = await labels.evaluateAll((els) => els.map((el) => getComputedStyle(el, '::after').color));
    expect(colours).toEqual(Array(6).fill('rgb(189, 52, 89)'));
    await expect(candidate.getByLabel('Phone number')).toHaveAttribute('type', 'tel');
    await expect(candidate.getByLabel('Email address')).toHaveAttribute('type', 'email');
    await candidate.evaluate(() => document.fonts.ready);
    await captureSurface(candidate, testInfo, 'contact-sign-in', [1440, 1280, 1024, 820, 412, 390, 360]);

    // Nothing is sent while a field is empty or wrong, and each field says what it needs.
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(candidate.locator('.entry-card .field-error')).toHaveText([
      'Enter the assessment code your placement coordinator shared.',
      'Enter your full name.',
      'Enter your roll or admission number.',
      'Enter your course or program, for example B.Tech Computer Science.',
      'Enter your phone number, for example 98765 43210 or +91 98765 43210.',
      'Enter your email address, for example name@college.edu.',
    ]);
    await expect(candidate.locator('.entry-card .alert')).toContainText('Check the 6 highlighted fields');
    await expect(candidate.getByLabel('Assessment code')).toBeFocused();
    await expect(candidate.getByLabel('Phone number')).toHaveAttribute('aria-describedby', 'phone-problem');
    await captureSurface(candidate, testInfo, 'contact-sign-in-problems', [1440, 820, 390, 360]);
    await candidate.getByLabel('Assessment code').fill(assessment.join_code);
    await candidate.getByLabel('Full name', { exact: true }).fill(`Contact Candidate ${suffix}`);
    await candidate.getByLabel('Roll / admission number').fill(`CON-${suffix}`);
    await candidate.getByLabel('Course / program').fill('B.Tech Computer Science');
    await candidate.getByLabel('Phone number').fill('98765abc10');
    await candidate.getByLabel('Email address').fill('name@college');
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(candidate.locator('.entry-card .field-error')).toHaveCount(2);
    await expect(candidate.locator('#phone-problem')).toHaveText(
      'A phone number can only have digits (spaces and dashes are fine). Remove “a”, “b” and “c”.');
    await expect(candidate.locator('#email-problem')).toHaveText(
      'The part after the @ needs a dot and an ending, for example name@college.edu.');
    await expect(candidate.locator('.entry-card .alert')).toHaveText('Check the 2 highlighted fields: Phone number and Email address.');
    expect(joins).toEqual([]);
    // A message goes as soon as its field is right: a plain 10-digit number is fine.
    await candidate.getByLabel('Phone number').fill('9876543210');
    await expect(candidate.locator('#phone-problem')).toHaveCount(0);

    // A server that has not been updated refuses the new fields. The candidate is told so
    // plainly, never "Extra inputs are not permitted".
    await candidate.getByLabel('Email address').fill('outdated@example.edu');
    await candidate.route('**/api/platform/candidate/join', (route) => route.fulfill({
      status: 422,
      contentType: 'application/json',
      body: JSON.stringify({ detail: [
        { type: 'extra_forbidden', loc: ['body', 'phone'], msg: 'Extra inputs are not permitted' },
        { type: 'extra_forbidden', loc: ['body', 'email'], msg: 'Extra inputs are not permitted' },
      ] }),
    }));
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(candidate.locator('.entry-card .alert')).toHaveText(
      'The assessment server has not been updated for this sign-in form, so it cannot accept your details yet. '
      + 'Please tell your invigilator or placement coordinator.');
    await candidate.unroute('**/api/platform/candidate/join');
    // Opened through an address the server does not accept (a LAN IP instead of the shared link).
    await candidate.route('**/api/platform/candidate/join', (route) => route.fulfill({
      status: 403, contentType: 'application/json', body: JSON.stringify({ detail: 'Request origin does not match this platform' }),
    }));
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(candidate.locator('.entry-card .alert')).toHaveText(
      'This page was opened from an address the assessment server does not accept. '
      + 'Open the assessment from the link your placement coordinator shared.');
    await candidate.unroute('**/api/platform/candidate/join');
    joins.length = 0;

    // A valid sign-in sends them with the rest and reaches the ready page.
    const phone = '+91 98765 43210';
    const email = `contact-${suffix.toLowerCase()}@example.edu`;
    await candidate.getByLabel('Phone number').fill(phone);
    await candidate.getByLabel('Email address').fill(email);
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(candidate.getByRole('button', { name: 'Start assessment', exact: true })).toBeVisible();
    expect(joins).toHaveLength(1);
    expect(joins[0]).toMatchObject({ phone, email, course: 'B.Tech Computer Science' });

    // The server stores them and refuses a sign-in without them.
    const list = (await api(admin.request, 'GET', `/admin/candidates?assessment_id=${assessment.id}`)).body;
    expect(list).toHaveLength(1);
    expect(list[0]).toMatchObject({ phone, email });
    const missing = await api(candidate.context().request, 'POST', '/candidate/join', {
      join_code: assessment.join_code, roll_number: `NO-${suffix}`, name: 'No Contact', course: 'B.Tech',
    });
    expect(missing.status).toBe(422);
    const wrong = await api(candidate.context().request, 'POST', '/candidate/join', {
      join_code: assessment.join_code, roll_number: `BAD-${suffix}`, name: 'Bad Contact', course: 'B.Tech', phone: 'abc', email: 'plain',
    });
    expect(wrong.status).toBe(422);
    expect(wrong.body.detail.map((d) => [d.loc.at(-1), d.msg])).toEqual([
      ['phone', 'A phone number can only have digits (spaces and dashes are fine). Remove “a”, “b” and “c”.'],
      ['email', 'An email address needs an @, for example name@college.edu.'],
    ]);

    // Administrators see them in the candidate list and its search, and in the report.
    const page = await openAdmin(admin, 'Candidates');
    const row = page.locator('tr', { hasText: `Contact Candidate ${suffix}` });
    await expect(row).toContainText(email);
    await expect(row).toContainText(phone);
    const search = page.getByPlaceholder(/^Name, roll number/);
    await search.fill(email);
    await expect(page.locator('tr', { hasText: `Contact Candidate ${suffix}` })).toHaveCount(1);
    await search.fill('nobody@nowhere.example');
    await expect(page.locator('tr', { hasText: `Contact Candidate ${suffix}` })).toHaveCount(0);
    await search.fill(phone.slice(-8));
    await page.getByRole('button', { name: `View report for Contact Candidate ${suffix}` }).click();
    await expect(page.getByRole('dialog', { name: `Contact Candidate ${suffix}` })).toContainText(email);
    // 403 and 422 come from the refusals this test sends on purpose (wrong address, bad details).
    expect(errors.filter((e) => !/403|409|422/.test(e))).toEqual([]);
  } finally {
    await lab.close();
    await admin.close();
  }
});

test('an assessment can be deleted: a draft at once, results only when confirmed, a live one only once closed', async ({ browser, baseURL }, testInfo) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  const lab = await browser.newContext({ baseURL });
  try {
    const draft = await createAssessment(admin.request, body(`Draft ${suffix}`, `DRA-${suffix}`), { publish: false });
    const finished = await createAssessment(admin.request, body(`Finished ${suffix}`, `FIN-${suffix}`));
    const live = await createAssessment(admin.request, body(`Live ${suffix}`, `LIV-${suffix}`));
    await joinAs(lab.request, finished.join_code);
    await joinAs(lab.request, live.join_code, { roll_number: `LIVE-${suffix}` });
    expect((await api(admin.request, 'POST', `/admin/assessments/${finished.id}/close`)).status).toBe(200);

    const page = await openAdmin(admin, 'Assessments');
    await page.getByPlaceholder('Find an assessment…').fill(suffix);
    const card = (title) => page.locator('.assessment-card').filter({ has: page.getByRole('heading', { name: title, exact: true }) });
    await expect(page.locator('.assessment-card')).toHaveCount(3);
    await expect(page.locator('.assessment-card .delete-assessment')).toHaveCount(3);
    await captureSurface(page, testInfo, 'assessments-delete', [1440, 1024, 820, 390, 360]);
    // Every card's actions stay inside the card at every width, however narrow it gets.
    for (const width of [1440, 1280, 1024, 820, 412, 390, 360]) {
      await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
      const clipped = await page.locator('.assessment-card').evaluateAll((cards) => cards.flatMap((el) => {
        const box = el.getBoundingClientRect();
        return [...el.querySelectorAll('.assessment-card-bottom button')]
          .filter((b) => b.getBoundingClientRect().right > box.right + 0.5)
          .map((b) => b.getAttribute('aria-label') || b.textContent.trim());
      }));
      expect(clipped, `card actions at ${width}px`).toEqual([]);
    }
    await page.setViewportSize({ width: 1440, height: 1000 });

    // A draft has no candidates: one confirmation.
    await page.getByRole('button', { name: `Delete ${draft.title}`, exact: true }).click();
    let dialog = page.getByRole('dialog', { name: 'Delete assessment' });
    await expect(dialog.getByRole('checkbox')).toHaveCount(0);
    await dialog.getByRole('button', { name: 'Delete permanently', exact: true }).click();
    await expect(card(draft.title)).toHaveCount(0);
    expect((await api(admin.request, 'GET', `/admin/assessments/${draft.id}`)).status).toBe(404);

    // Results are deleted only once the administrator says they understand.
    await page.getByRole('button', { name: `Delete ${finished.title}`, exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'Delete assessment' });
    await expect(dialog).toContainText('1 candidate');
    await expect(dialog).toContainText('cannot be undone');
    const confirm = dialog.getByRole('button', { name: 'Delete permanently', exact: true });
    await expect(confirm).toBeDisabled();
    await dialog.getByRole('checkbox').check();
    await expect(confirm).toBeEnabled();
    await confirm.click();
    await expect(card(finished.title)).toHaveCount(0);
    expect((await api(admin.request, 'GET', `/admin/assessments/${finished.id}`)).status).toBe(404);
    const left = (await api(admin.request, 'GET', '/admin/candidates')).body;
    expect(left.filter((c) => c.assessment_id === finished.id)).toEqual([]);

    // A live assessment is never deleted: the server refuses, and the dialog says to close it first.
    const refused = await api(admin.request, 'DELETE', `/admin/assessments/${live.id}`);
    expect(refused.status).toBe(409);
    expect(refused.body.detail).toBe('This assessment is live. Close it first, then delete it.');
    await page.getByRole('button', { name: `Delete ${live.title}`, exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'Delete assessment' });
    await expect(dialog).toContainText("This assessment is live, so it can't be deleted yet.");
    await expect(dialog.getByRole('button', { name: 'Delete permanently' })).toHaveCount(0);
    await expect(dialog.getByRole('checkbox')).toHaveCount(0);
    await captureSurface(page, testInfo, 'assessments-delete-live', [1440, 390]);
    // Cancel keeps it live.
    await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
    expect((await api(admin.request, 'GET', `/admin/assessments/${live.id}`)).body.status).toBe('published');
    // Close it from the dialog (closing ends their attempt), then confirm the deletion itself.
    await page.getByRole('button', { name: `Delete ${live.title}`, exact: true }).click();
    await page.getByRole('dialog', { name: 'Delete assessment' }).getByRole('button', { name: 'Close assessment', exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'Close assessment' });
    await expect(dialog).toContainText('Next, you can confirm deleting it.');
    await dialog.getByRole('button', { name: 'Close assessment', exact: true }).click();
    dialog = page.getByRole('dialog', { name: 'Delete assessment' });
    await expect(dialog).toContainText('1 candidate');
    expect((await api(admin.request, 'GET', `/admin/assessments/${live.id}`)).body.status).toBe('closed');
    const remove = dialog.getByRole('button', { name: 'Delete permanently', exact: true });
    await expect(remove).toBeDisabled();
    await dialog.getByRole('checkbox').check();
    await remove.click();
    await expect(card(live.title)).toHaveCount(0);
    expect((await api(admin.request, 'GET', `/admin/assessments/${live.id}`)).status).toBe(404);
  } finally {
    await lab.close();
    await admin.close();
  }
});
