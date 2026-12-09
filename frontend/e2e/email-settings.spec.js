// The Email settings page, used as the placement team would: start with email off, fill in
// an SMTP service (with the checks each setting gets), test the connection with a wrong and
// then the right password, save, see that the password is never shown again, send a test
// email through the real worker, and meet another administrator's save. Also the
// Microsoft 365 form. Needs a QA server with a local SMTP server (/__qa__/smtp).
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, hasAdmin, unique, useLocalMail, watchErrors } from './helpers.js';

async function turnEmailOff(request) {
  const current = await api(request, 'GET', '/admin/mail-settings');
  const off = await api(request, 'PUT', '/admin/mail-settings', {
    ...current.body.settings, provider: '', version: current.body.version, smtp_password: null, client_secret: null,
  });
  expect(off.status, JSON.stringify(off.body)).toBe(200);
}

test('email settings: set up SMTP, test the connection, save, and send a test email', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const lower = unique().toLowerCase();
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const other = await adminContext(browser, baseURL); // a second administrator, signed in separately
  try {
    await turnEmailOff(admin.request);
    const smtp = await (await admin.request.get('/__qa__/smtp')).json();
    const page = await admin.newPage();
    watchErrors(page, errors, 'admin: ');
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Email settings', exact: true }).click();
    await expect(page.getByRole('heading', { name: /Email settings/ })).toBeVisible();
    await expect(page.locator('.mail-status')).toContainText('Email is off');
    await expect(page.getByRole('radio', { name: /^Off/ })).toBeChecked();
    await expect(page.getByRole('button', { name: 'Save settings' })).toBeDisabled(); // nothing changed yet
    await captureSurface(page, testInfo, 'email-settings-off', [1440, 390]);

    // Choose SMTP; a quick fill shows what that service's sign-in needs.
    await page.getByText('SMTP', { exact: true }).click();
    await page.getByRole('button', { name: 'Brevo', exact: true }).click();
    await expect(page.getByLabel('SMTP server')).toHaveValue('smtp-relay.brevo.com');
    await expect(page.locator('.mail-tip')).toContainText('SMTP key');
    await expect(page.getByLabel('Security')).toHaveValue('starttls');
    await page.getByLabel('Port', { exact: true }).fill('465');
    await expect(page.getByLabel('Security')).toHaveValue('ssl'); // the usual pair follows the port

    // Each setting is checked, and the reason shows beside it.
    await page.getByLabel('Sender address').fill('placements');
    await page.getByLabel('SMTP server').fill(`smtp://${smtp.host}`);
    await page.getByLabel('Port', { exact: true }).fill(String(smtp.port));
    await page.getByLabel('Emails a minute').fill('0');
    await page.getByRole('button', { name: 'Save settings' }).click();
    await expect(page.locator('.field-error').filter({ hasText: 'needs an @' })).toBeVisible();
    await expect(page.locator('.field-error').filter({ hasText: 'no smtp://' })).toBeVisible();
    await expect(page.locator('.field-error').filter({ hasText: 'between 1 and 600' })).toBeVisible();
    await expect(page.locator('.field-error').filter({ hasText: 'password for this username' })).toHaveCount(0);
    await expect(page.locator('.mail-settings-state')).toContainText('Unsaved changes');

    // Fix them; test the connection with a wrong password, then the right one.
    await page.getByLabel('Sender name').fill('Placement Cell QA');
    await page.getByLabel('Sender address').fill('Placements@Walkwel-QA.example');
    await page.getByLabel('SMTP server').fill(smtp.host);
    await page.getByLabel('Security').selectOption('none');
    await page.getByLabel('Emails a minute').fill('600');
    await page.getByLabel('Username').fill(smtp.username);
    await page.getByLabel('Password', { exact: true }).fill('not-the-password');
    await page.getByRole('button', { name: 'Show the password' }).click();
    await expect(page.getByLabel('Password', { exact: true })).toHaveAttribute('type', 'text');
    await page.getByRole('button', { name: 'Hide the password' }).click();
    await page.getByRole('button', { name: 'Test connection' }).click();
    await expect(page.locator('.mail-check.bad')).toContainText('Connection failed.');
    await expect(page.locator('.mail-check.bad')).toContainText('username and password');
    await page.getByLabel('Password', { exact: true }).fill(smtp.password);
    await page.getByRole('button', { name: 'Test connection' }).click();
    await expect(page.locator('.mail-check.good')).toContainText(`signed in as ${smtp.username}`);
    await expect(page.locator('.mail-check.good')).toContainText('Save to use these settings');
    await captureSurface(page, testInfo, 'email-settings-smtp', [1440, 1024, 390]);

    // Save: the status turns ready, and the password is never shown again.
    const saved = page.waitForResponse((r) => r.url().endsWith('/admin/mail-settings') && r.request().method() === 'PUT');
    await page.getByRole('button', { name: 'Save settings' }).click();
    const savedBody = await (await saved).text();
    expect(savedBody).not.toContain(smtp.password);
    await expect(page.getByRole('alert').filter({ hasText: 'Saved. The next email uses these settings.' })).toBeVisible();
    await expect(page.locator('.mail-status')).toContainText('Ready to send');
    await expect(page.locator('.mail-status')).toContainText(`${smtp.host}:${smtp.port}`);
    await expect(page.getByLabel('Sender address')).toHaveValue('placements@walkwel-qa.example'); // stored in lower case
    await expect(page.getByLabel('Password', { exact: true })).toHaveValue('');
    await expect(page.getByLabel('Password', { exact: true })).toHaveAttribute('placeholder', /Saved/);
    await expect(page.locator('.secret-state')).toContainText('Saved, encrypted');
    await expect(page.locator('.mail-settings-state')).toContainText('Last saved by');
    await page.reload();
    await page.locator('.sidebar').getByRole('button', { name: 'Email settings', exact: true }).click();
    await expect(page.locator('.mail-status')).toContainText('Ready to send');
    expect(await page.content()).not.toContain(smtp.password);

    // A test email goes through the real worker and the page follows it.
    const tester = `coordinator-${lower}@example.edu`;
    await page.getByLabel('Send a test email to').fill(tester);
    await page.locator('.mail-test').getByRole('button', { name: 'Send', exact: true }).click();
    await expect(page.locator('.mail-tests li').first()).toContainText(tester);
    await expect(page.locator('.mail-tests li').first()).toContainText('Accepted by the mail service', { timeout: 30_000 });
    const delivered = await (await admin.request.get(`/__qa__/sent-mail?to=${encodeURIComponent(tester)}`)).json();
    expect(delivered.count).toBe(1);
    expect(delivered.messages[0].subject).toBe('[Test] Email settings check from Placement Cell QA');
    expect(delivered.messages[0].from).toBe('Placement Cell QA <placements@walkwel-qa.example>');
    await captureSurface(page, testInfo, 'email-settings-ready', [1440, 390]);

    // Unsaved edits can be discarded; the test email waits for a save.
    await page.getByLabel('Sender name').fill('Something else');
    await expect(page.locator('.mail-test')).toContainText('Save your changes first');
    await expect(page.locator('.mail-test').getByRole('button', { name: 'Send', exact: true })).toBeDisabled();
    await page.getByRole('button', { name: 'Discard' }).click();
    await expect(page.getByLabel('Sender name')).toHaveValue('Placement Cell QA');

    // Another administrator saves while this one is editing: nothing is overwritten.
    const current = await api(other.request, 'GET', '/admin/mail-settings');
    const theirs = await api(other.request, 'PUT', '/admin/mail-settings', {
      ...current.body.settings, sender_name: 'Their Name', version: current.body.version, smtp_password: null, client_secret: null,
    });
    expect(theirs.status).toBe(200);
    await page.getByLabel('Reply-to address').fill('help@walkwel-qa.example');
    await page.getByRole('button', { name: 'Save settings' }).click();
    const conflict = page.locator('.mail-banner.bad').filter({ hasText: 'Someone else saved the email settings' });
    await expect(conflict).toBeVisible();
    await conflict.getByRole('button', { name: 'Load their version' }).click();
    await expect(page.getByLabel('Sender name')).toHaveValue('Their Name');
    await expect(page.getByLabel('Reply-to address')).toHaveValue('');
    await expect(conflict).toHaveCount(0);

    // Microsoft 365: its own fields and how to set it up; nothing saved until they're right.
    await page.getByText('Microsoft 365', { exact: true }).first().click();
    await expect(page.locator('.mail-howto')).toContainText('Mail.Send');
    await page.getByRole('button', { name: 'Save settings' }).click();
    await expect(page.locator('.field-error').filter({ hasText: 'Directory (tenant) ID' })).toBeVisible();
    await expect(page.locator('.field-error').filter({ hasText: 'client secret' })).toBeVisible();
    await page.getByLabel('Application (client) ID').fill('not-a-guid');
    await page.getByRole('button', { name: 'Save settings' }).click();
    await expect(page.locator('.field-error').filter({ hasText: 'looks like 1f2e3d4c' })).toBeVisible();
    await captureSurface(page, testInfo, 'email-settings-microsoft-365', [1440, 390]);
    await page.getByRole('button', { name: 'Discard' }).click();
    await expect(page.getByRole('radio', { name: /^SMTP/ })).toBeChecked();
    await expect(page.locator('.mail-status')).toContainText('Ready to send');

    // Only the refusals this test causes on purpose (a stale save, invalid settings).
    expect(errors.filter((e) => !/\b(409|422)\b/.test(e))).toEqual([]);
  } finally {
    await useLocalMail(admin.request); // leave email working for the other specs
    await other.close();
    await admin.close();
  }
});

test('the invitations panel points to the Email settings page when email is off', async ({ browser, baseURL }) => {
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = unique();
  const admin = await adminContext(browser, baseURL);
  try {
    await turnEmailOff(admin.request);
    const created = await api(admin.request, 'POST', '/admin/assessments', {
      title: `Settings link ${suffix}`, duration_minutes: 30, join_code: `SET-${suffix}`,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
    });
    expect(created.status).toBe(201);
    const listed = await api(admin.request, 'POST', `/admin/assessments/${created.body.id}/invitations`, {
      name: 'Asha Verma', email: `asha-${suffix.toLowerCase()}@example.edu`,
    });
    expect(listed.status).toBe(201);
    const page = await admin.newPage();
    await page.goto('/');
    await page.locator('.sidebar').getByRole('button', { name: 'Assessments', exact: true }).click();
    const card = page.locator('.assessment-card').filter({ hasText: `Settings link ${suffix}` });
    await card.getByRole('button', { name: `Invitations for Settings link ${suffix}` }).click();
    const panel = page.getByRole('dialog', { name: 'Invitations' });
    await expect(panel.locator('.mail-banner')).toContainText("Invitation emails can't be sent yet.");
    await panel.locator('.mail-banner').getByRole('button', { name: 'Email settings' }).click();
    await expect(panel).toHaveCount(0);
    await expect(page.getByRole('heading', { name: /Email settings/ })).toBeVisible();
    await expect(page.locator('.mail-status')).toContainText('Email is off');
  } finally {
    await useLocalMail(admin.request);
    await admin.close();
  }
});
