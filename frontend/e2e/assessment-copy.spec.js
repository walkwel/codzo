import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, unique, useLocalMail } from './helpers.js';

test.skip(!hasAdmin, 'Requires an authorized QA server with a local SMTP mailbox.');

async function openCopy(page, title) {
  await page.goto('/');
  await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
  await page.getByRole('button', { name: `Duplicate assessment ${title}`, exact: true }).click();
  return page.getByRole('dialog', { name: 'Duplicate assessment' });
}

async function mailbox(request, email) {
  return (await request.get(`/__qa__/sent-mail?to=${encodeURIComponent(email)}`)).json();
}

test('duplicate Batch 1 settings, replace questions, upload Batch 2 and join from the delivered email', async ({ browser, baseURL }, testInfo) => {
  const admin = await adminContext(browser, baseURL);
  const candidate = await browser.newContext({ baseURL });
  const suffix = unique();
  const oldEmail = `old-${suffix.toLowerCase()}@example.edu`;
  const newEmail = `new-${suffix.toLowerCase()}@example.edu`;
  const title = `Batch 2 ${suffix}`;
  try {
    await useLocalMail(admin.request);
    const source = await createAssessment(admin.request, { title: `Batch 1 ${suffix}`, instructions: 'Bring your student ID.',
      duration_minutes: 45, sets: [{ name: 'Campus', problems: [{ problem_id: 'two-sum', points: 50 }] }] }, { publish: false });
    const sourcePath = `/admin/assessments/${source.id}`;
    expect((await api(admin.request, 'POST', sourcePath + '/invitations', { name: 'Batch One', email: oldEmail })).status).toBe(201);
    expect((await api(admin.request, 'PUT', sourcePath + '/invitation-message', {
      subject: 'Invitation for {assessment}', body: 'Your exam code is {code}.\n{link}',
    })).status).toBe(200);
    expect((await api(admin.request, 'POST', sourcePath + '/publish', { access: 'invite_only' })).status).toBe(200);
    expect((await api(admin.request, 'PUT', sourcePath + '/camera', { camera: 'optional' })).status).toBe(200);
    const page = await admin.newPage();
    const dialog = await openCopy(page, source.title);
    await expect(dialog.getByLabel(/^Settings/)).toBeChecked();
    await expect(dialog.getByLabel(/^Questions/)).not.toBeChecked();
    await expect(dialog.getByLabel(/^Invitation list/)).not.toBeChecked();
    await dialog.getByLabel('New assessment title').fill(title);
    await captureSurface(page, testInfo, 'duplicate-assessment', [1440, 390]);
    await dialog.getByRole('button', { name: 'Create draft', exact: true }).click();
    const editor = page.getByRole('dialog', { name: 'Edit your assessment' });
    await expect(editor.getByLabel('Assessment title')).toHaveValue(title);
    const newCode = await editor.getByLabel(/^Access code/).inputValue();
    expect(newCode).toMatch(/^[0-9A-F]{8}$/);
    expect(newCode).not.toBe(source.join_code);
    await expect(editor.getByLabel(/^Overall duration/)).toHaveValue('45');
    await expect(editor.getByLabel(/^Candidate instructions/)).toHaveValue('Bring your student ID.');
    await editor.getByRole('tab', { name: /Question sets/ }).click();
    await expect(editor.getByLabel('Set name')).toHaveValue('Campus');
    await expect(editor.getByRole('checkbox', { name: /Two Sum/i })).not.toBeChecked();
    await editor.getByRole('checkbox', { name: /Valid Parentheses/i }).check();
    await editor.getByRole('button', { name: 'Save draft', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ has: page.getByRole('heading', { name: title, exact: true }) });
    await card.getByRole('button', { name: 'Publish' }).click();
    const publish = page.getByRole('dialog', { name: 'Publish assessment' });
    const publishButton = publish.getByRole('button', { name: 'Publish assessment' });
    await expect(publishButton).toBeDisabled();
    await expect(publish.getByRole('radio', { name: /Invite only/ })).toBeChecked();
    await publish.getByLabel('Student list (CSV)').setInputFiles({ name: 'batch2.csv', mimeType: 'text/csv',
      buffer: Buffer.from(`Name,Email,Roll No,Course\nBatch Two,${newEmail},B2,CSE\n`) });
    await publish.getByRole('button', { name: 'Save 1 student', exact: true }).click();
    await publishButton.click();
    const invitations = page.getByRole('dialog', { name: 'Invitations' });
    await expect(invitations.locator('.invite-counts')).toContainText('1 not sent');
    expect((await mailbox(admin.request, newEmail)).count).toBe(0);
    await invitations.getByRole('button', { name: 'Send to 1 student', exact: true }).click();
    await expect.poll(async () => (await mailbox(admin.request, newEmail)).count).toBe(1);
    const [mail] = (await mailbox(admin.request, newEmail)).messages;
    expect(mail.subject).toBe(`Invitation for ${title}`);
    expect(mail.text).toContain(newCode);
    expect(mail.text).not.toContain(source.join_code);
    const link = mail.text.match(/https?:\/\/\S+\?code=\S+/)[0];
    expect(new URL(link).searchParams.get('code')).toBe(newCode);
    const student = await candidate.newPage();
    await student.goto(new URL(link).pathname + new URL(link).search);
    await expect(student.getByLabel('Assessment code')).toHaveValue(newCode);
    await student.getByLabel('Full name').fill('Batch Two');
    await student.getByLabel('Roll / admission number').fill('B2');
    await student.getByLabel('Course / program').fill('CSE');
    await student.getByLabel('Phone number').fill('9876543210');
    await student.getByLabel('Email address').fill(oldEmail);
    await student.getByRole('button', { name: 'Join assessment' }).click();
    await expect(student.locator('#email-problem')).toContainText("isn't on the invitation list");
    await student.getByLabel('Email address').fill(newEmail);
    await student.getByRole('button', { name: 'Join assessment' }).click();
    await expect(student.getByLabel('Assessment code')).toHaveCount(0);
    const attempt = await api(candidate.request, 'GET', '/candidate/attempt');
    expect(attempt.body.assessment.title).toBe(title);
    expect(attempt.body.set.problems.map(p => p.id)).toEqual(['valid-parentheses']);
    const destination = (await api(admin.request, 'GET', `/admin/assessments/${attempt.body.assessment.id}`)).body;
    expect(destination.rounds).toEqual({});
    expect(destination.proctoring.camera).toBe('optional');
    expect((await mailbox(admin.request, oldEmail)).count).toBe(0);
    const original = (await api(admin.request, 'GET', sourcePath)).body;
    expect(original.sets).toEqual(source.sets);
    expect(original.candidate_count).toBe(0);
  } finally {
    await candidate.close();
    await admin.close();
  }
});

test('review a deleted bank question before creating a draft from an archived assessment', async ({ browser, baseURL }) => {
  const admin = await adminContext(browser, baseURL);
  const suffix = unique();
  try {
    const prompt = `Which number is even? ${suffix}`;
    const question = await api(admin.request, 'POST', '/admin/aptitude/questions', {
      prompt, options: ['3', '4', '5', '7'], correct_index: 1,
    });
    expect(question.status).toBe(201);
    const questionPath = `/admin/aptitude/questions/${question.body.id}`;
    const source = await createAssessment(admin.request, { title: `Archived aptitude ${suffix}`, sets: [{ name: 'Morning' }],
      rounds: { aptitude: { enabled: true, same_for_all_sets: true, questions: [{ question_id: question.body.id, marks: 4 }] },
        coding: { enabled: false } } });
    for (const action of ['close', 'archive']) {
      expect((await api(admin.request, 'POST', `/admin/assessments/${source.id}/${action}`)).status).toBe(200);
    }
    expect((await api(admin.request, 'POST', questionPath + '/archive')).status).toBe(200);
    expect((await api(admin.request, 'DELETE', questionPath)).status).toBe(200);
    const page = await admin.newPage();
    const dialog = await openCopy(page, source.title);
    await dialog.getByLabel(/^Questions/).check();
    await dialog.getByRole('button', { name: 'Create draft' }).click();
    const review = dialog.getByRole('region', { name: 'Questions to review' });
    await expect(review).toContainText(prompt);
    await expect(review).toContainText('All sets');
    await dialog.getByRole('button', { name: 'Create reviewed draft' }).click();
    const editor = page.getByRole('dialog', { name: 'Edit your assessment' });
    await editor.getByRole('tab', { name: /Question sets/ }).click();
    await expect(editor.getByLabel('Set name')).toHaveValue('Morning');
    await expect(editor.getByRole('button', { name: 'Aptitude 0' })).toBeVisible();
    await expect(editor.getByText('Choose aptitude questions before publishing.')).toBeVisible();
  } finally {
    await admin.close();
  }
});

test('copy questions and students only and recover a lost response without a second draft', async ({ browser, baseURL }) => {
  const admin = await adminContext(browser, baseURL);
  const suffix = unique();
  try {
    const source = await createAssessment(admin.request, { title: `Lab ${suffix}`, duration_minutes: 35,
      sets: [{ name: 'Lab A', problems: [{ problem_id: 'two-sum', points: 75 }] }] });
    const base = `/admin/assessments/${source.id}`;
    expect((await api(admin.request, 'POST', base + '/invitations', { name: 'Student', email: `lab-${suffix}@example.edu` })).status).toBe(201);
    const page = await admin.newPage();
    const dialog = await openCopy(page, source.title);
    const title = `Lab repeat ${suffix}`;
    await dialog.getByLabel('New assessment title').fill(title);
    await dialog.getByLabel(/^Settings/).uncheck();
    await dialog.getByLabel(/^Questions/).check();
    await dialog.getByLabel(/^Invitation list/).check();
    await page.route('**/assessments/*/copy', async route => {
      expect((await route.fetch()).status()).toBe(201);
      await route.abort('connectionreset');
    }, { times: 1 });
    await dialog.getByRole('button', { name: 'Create draft' }).click();
    await dialog.getByRole('button', { name: 'Retry copy' }).click();
    const editor = page.getByRole('dialog', { name: 'Edit your assessment' });
    await expect(editor.getByLabel('Assessment title')).toHaveValue(title);
    await editor.getByRole('button', { name: 'Close dialog' }).click();
    const all = await api(admin.request, 'GET', '/admin/assessments');
    const copies = all.body.filter(a => a.title === title);
    expect(copies).toHaveLength(1);
    expect(copies[0].sets).toEqual(source.sets);
    expect(copies[0].duration_minutes).toBe(95);
    expect(copies[0].invited_count).toBe(1);
    expect(copies[0].candidate_count).toBe(0);
  } finally {
    await admin.close();
  }
});
