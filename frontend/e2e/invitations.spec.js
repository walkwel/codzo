// Invite-only assessments: publish with an uploaded invitation list (checked row by row),
// edit the invitation email and send a test, send the invitations through the real worker,
// then join from the emailed link (code filled in): an uninvited email is refused beside
// the email field and the invited one gets in, which the invitations panel shows.
// Needs a QA server with a local SMTP server (/__qa__/smtp, /__qa__/sent-mail); email is
// pointed at it through the Email settings API first.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, unique, useLocalMail, watchErrors } from './helpers.js';

async function sentMail(request, to, count = 1) {
  let found = { count: 0, messages: [] };
  await expect
    .poll(async () => {
      found = await (await request.get(`/__qa__/sent-mail?to=${encodeURIComponent(to)}`)).json();
      return found.count;
    }, { timeout: 30_000 })
    .toBeGreaterThanOrEqual(count);
  return found.messages;
}

test('invite-only: upload the list, send invitations, and only invited emails can join', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(300_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const lower = suffix.toLowerCase();
  const title = `Invite batch ${suffix}`;
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  await useLocalMail(admin.request);
  const page = await admin.newPage();
  watchErrors(page, errors, 'admin: ');
  const students = [
    { name: 'Asha Verma', roll: `A${suffix}`, email: `asha-${lower}@example.edu`, course: 'B.Tech CSE' },
    { name: 'Ravi Kumar', roll: `B${suffix}`, email: `ravi-${lower}@example.edu`, course: 'B.Tech CSE' },
    { name: 'Meera Nair', roll: `C${suffix}`, email: `meera-${lower}@example.edu`, course: 'B.Tech ECE' },
  ];
  const assessment = await createAssessment(
    admin.request,
    { title, duration_minutes: 45, join_code: `INV-${suffix}`, sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }] },
    { publish: false },
  );
  // An Excel-style export: BOM, Windows line endings, loosely named columns, one bad
  // email and one exact repeat.
  const csv =
    '﻿Student Name,Roll No.,Email ID,Course\r\n' +
    students.map((s) => `${s.name},${s.roll},${s.email.toUpperCase()},${s.course}`).join('\r\n') +
    `\r\nBroken Row,X${suffix},broken-${lower}@,B.Tech CSE` +
    `\r\n${students[0].name},${students[0].roll},${students[0].email},${students[0].course}\r\n`;

  try {
    // Publish: choose invite only, upload the list, check the preview, save, publish.
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ hasText: title });
    await card.getByRole('button', { name: 'Publish', exact: false }).click();
    const publish = page.getByRole('dialog', { name: 'Publish assessment' });
    await expect(publish.getByRole('radio', { name: /Anyone with the code/ })).toBeChecked();
    await publish.getByText('Invite only', { exact: true }).click();
    const publishButton = publish.getByRole('button', { name: 'Publish assessment', exact: true });
    await expect(publishButton).toBeDisabled();
    await publish.getByLabel('Student list (CSV)').setInputFiles({ name: 'batch.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) });
    await expect(publish.locator('.import-preview-summary')).toContainText('3 students ready');
    await expect(publish.locator('.import-preview-summary')).toContainText('1 row to fix');
    await expect(publish.locator('.import-preview-summary')).toContainText('1 repeated row skipped');
    await expect(publish.locator('.invite-preview-table tr.row-bad')).toContainText(`broken-${lower}@`);
    await expect(publish.locator('.invite-preview-table')).toContainText('Same student as line 2');
    await expect(publish.locator('.invite-columns')).toContainText('Roll No ← “Roll No.”');
    await captureSurface(page, testInfo, 'invite-publish-preview', [1440, 390]);
    await publish.getByRole('button', { name: 'Save 3 and skip 1', exact: true }).click();
    await expect(publish.locator('.invite-ready')).toContainText('3 students on the invitation list');
    await expect(publishButton).toBeEnabled();
    await publishButton.click();

    // Published as invite only, and the invitations panel opens to send the emails.
    const panel = page.getByRole('dialog', { name: 'Invitations' });
    await expect(panel).toBeVisible();
    await expect(panel.locator('.invite-counts')).toContainText('3 on the list');
    await expect(panel.locator('.invite-counts')).toContainText('3 not sent');
    await expect(panel.getByRole('radio', { name: /Invite only/ })).toBeChecked();
    await expect(panel.locator('.mail-sender')).toContainText('via SMTP');
    await expect(panel.locator('.invite-table tbody tr')).toHaveCount(3);
    await expect(panel.locator('.invite-table')).toContainText(students[1].email); // stored in lower case

    // The message: edit the subject, add a fill-in from the chips, preview, save, test.
    await panel.getByRole('tab', { name: 'Email message' }).click();
    const subject = panel.getByLabel('Subject');
    await subject.fill('Your {assessment} invitation, {name}');
    const body = panel.getByLabel('Message');
    await body.click();
    await body.press('Control+End');
    await body.pressSequentially('\nRoll No: ');
    await panel.getByRole('button', { name: '{roll_number}', exact: true }).click();
    await expect(body).toHaveValue(/Roll No: \{roll_number\}$/);
    await expect(panel.locator('.mail-preview dd b')).toHaveText(`Your ${title} invitation, ${students[0].name}`);
    await expect(panel.locator('.mail-preview-body')).toContainText(`Roll No: ${students[0].roll}`);
    await expect(panel.locator('.mail-preview-body a')).toHaveAttribute('href', new RegExp(`/\\?code=${assessment.join_code}$`));
    await expect(panel.locator('.unsaved')).toBeVisible();
    await captureSurface(page, testInfo, 'invite-message-editor', [1440, 390]);
    await panel.getByRole('button', { name: 'Save message', exact: true }).click();
    await expect(panel.getByRole('alert').filter({ hasText: 'Message saved.' })).toBeVisible();
    await expect(panel.locator('.unsaved')).toHaveCount(0);
    const tester = `coordinator-${lower}@example.edu`;
    await panel.getByLabel('Test email address').fill(tester);
    await panel.getByRole('button', { name: 'Send test', exact: true }).click();
    await expect(panel.getByRole('alert').filter({ hasText: `Test email queued to ${tester}` })).toBeVisible();
    const [test] = await sentMail(admin.request, tester);
    expect(test.subject).toBe(`[Test] Your ${title} invitation, ${students[0].name}`);

    // Send to everyone; the worker delivers them and the panel follows.
    await panel.getByRole('tab', { name: /Students/ }).click();
    await panel.getByRole('button', { name: 'Send to 3 students', exact: true }).click();
    await expect(panel.getByRole('alert').filter({ hasText: '3 invitations queued' })).toBeVisible();
    await expect(panel.locator('.invite-counts')).toContainText('3 sent', { timeout: 30_000 });
    await expect(panel.locator('.invite-table .badge-green')).toHaveCount(3);
    await captureSurface(page, testInfo, 'invite-panel-sent', [1440, 1024, 390]);
    const [email] = await sentMail(admin.request, students[1].email);
    expect(email.subject).toBe(`Your ${title} invitation, ${students[1].name}`);
    expect(email.to).toContain(students[1].name);
    expect(email.text).toContain(`Roll No: ${students[1].roll}`);
    expect(email.text).toContain(`use this email address: ${students[1].email}`);
    const link = email.text.match(/https?:\/\/\S+\?code=\S+/)[0];
    expect(link).toContain(`?code=${assessment.join_code}`);

    // A student opens the link: the code is already filled in.
    const lab = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
    const student = await lab.newPage();
    watchErrors(student, errors, 'student: ');
    await student.goto(link.replace(/^https?:\/\/[^/]+/, ''));
    await expect(student.getByLabel('Assessment code')).toHaveValue(assessment.join_code);
    await student.getByLabel('Full name').fill(students[1].name);
    await student.getByLabel('Roll / admission number').fill(students[1].roll);
    await student.getByLabel('Course / program').fill(students[1].course);
    await student.getByLabel('Phone number').fill('98765 43210');
    // Someone else's address: refused, beside the email field.
    await student.getByLabel('Email address').fill(`someone-else-${lower}@example.edu`);
    await student.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(student.locator('#email-problem')).toContainText("isn't on the invitation list for this assessment");
    await expect(student.getByLabel('Email address')).toHaveAttribute('aria-invalid', 'true');
    await captureSurface(student, testInfo, 'invite-join-refused', [1440, 390]);
    // The invited address (typed in capitals) gets in.
    await student.getByLabel('Email address').fill(students[1].email.toUpperCase());
    await student.getByRole('button', { name: 'Join assessment', exact: true }).click();
    await expect(student.getByLabel('Assessment code')).toHaveCount(0, { timeout: 20_000 });
    expect((await student.request.get('/api/platform/candidate/attempt')).status()).toBe(200);
    await lab.close();

    // A second attempt with the same email (another roll number) is refused.
    const other = await browser.newContext({ baseURL });
    const again = await api(other.request, 'POST', '/candidate/join', {
      join_code: assessment.join_code, roll_number: `Z${suffix}`, name: students[1].name, course: students[1].course,
      phone: '98765 43210', email: students[1].email,
    });
    expect(again.status).toBe(409);
    expect(again.body.detail[0].loc).toEqual(['body', 'email']);
    await other.close();

    // The panel shows who joined; the card shows the access mode.
    await panel.getByRole('button', { name: 'Close dialog' }).click();
    await expect(card.locator('.round-chip.invite')).toContainText('Invite only · 3 invited');
    await card.getByRole('button', { name: `Invitations for ${title}` }).click();
    await expect(panel.locator('.invite-counts')).toContainText('1 joined');
    const joinedRow = panel.locator('.invite-table tbody tr').filter({ hasText: students[1].email });
    await expect(joinedRow.locator('.invite-joined')).toBeVisible();
    await panel.locator('.invite-toolbar').getByRole('button', { name: 'Not joined', exact: true }).click();
    await expect(panel.locator('.invite-table tbody tr')).toHaveCount(2);
    await panel.getByRole('button', { name: 'Close dialog' }).click();

    // Browser errors other than the refusals this test causes on purpose.
    expect(errors.filter((e) => !/\b(403|409)\b/.test(e))).toEqual([]);
  } finally {
    await admin.close();
  }
});
