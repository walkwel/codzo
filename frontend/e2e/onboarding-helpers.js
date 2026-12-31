// Helpers for the onboarding specs: sample documents, sign-in codes from the QA mailbox,
// and filling the joining form through the page as a candidate would.
import { expect } from '@playwright/test';
import { deflateSync } from 'node:zlib';
import { api } from './helpers.js';

const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc = (bytes) => {
  let c = 0xffffffff;
  for (const x of bytes) c = crcTable[(c ^ x) & 255] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
const chunk = (type, data) => {
  const body = Buffer.concat([Buffer.from(type), data]);
  const size = Buffer.alloc(4);
  size.writeUInt32BE(data.length);
  const check = Buffer.alloc(4);
  check.writeUInt32BE(crc(body));
  return Buffer.concat([size, body, check]);
};

export function png(width = 240, height = 300) {
  const raw = Buffer.alloc((width * 3 + 1) * height);
  for (let y = 0; y < height; y += 1)
    for (let x = 0; x < width; x += 1) {
      const i = y * (width * 3 + 1) + 1 + x * 3;
      raw[i] = 90 + x / 3;
      raw[i + 1] = 100;
      raw[i + 2] = 160 + y / 5;
    }
  const head = Buffer.alloc(13);
  head.writeUInt32BE(width, 0);
  head.writeUInt32BE(height, 4);
  head[8] = 8;
  head[9] = 2;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', head), chunk('IDAT', deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}

export const pdf = (text = 'document', padding = 0) =>
  Buffer.from('%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n'
    + `3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]>>endobj\n% ${text}\n% ${'x'.repeat(padding)}\ntrailer<</Root 1 0 R>>\n%%EOF\n`);
export const aPdf = (name = 'document.pdf', padding = 0) => ({ name, mimeType: 'application/pdf', buffer: pdf(name + Math.random(), padding) });
export const aPhoto = (name = 'photo.png') => ({ name, mimeType: 'image/png', buffer: png() });

export async function ok(pending) {
  const response = await pending;
  expect(response.status, JSON.stringify(response.body)).toBeLessThan(300);
  return response.body;
}

export const inbox = async (request, email) =>
  (await (await request.get('/__qa__/sent-mail?to=' + encodeURIComponent(email))).json()).messages;

// The newest sign-in code sent to this address, after `seen` earlier ones.
export async function readCode(request, email, seen = 0) {
  let codes = [];
  await expect.poll(async () => {
    codes = (await inbox(request, email)).filter((m) => /code/i.test(m.subject) && /\b\d{6}\b/.test(m.text));
    return codes.length;
  }, { message: `a sign-in code for ${email}`, timeout: 20_000 }).toBeGreaterThan(seen);
  return codes.at(-1).text.match(/\b(\d{6})\b/)[1];
}

// Every part HR can change, back to what Walkwel started with.
export async function resetOnboarding(request) {
  const config = await ok(api(request, 'GET', '/admin/onboarding/config'));
  for (const key of ['form', 'email', 'finish', 'company', 'day', 'options'])
    if (JSON.stringify(config[key].value) !== JSON.stringify(config[key].default))
      await ok(api(request, 'PUT', `/admin/onboarding/config/${key}`, { version: config[key].version, value: config[key].default }));
  return ok(api(request, 'GET', '/admin/onboarding/config'));
}

// Someone added by the API, with their private link (as a path on this server).
export async function addPerson(request, name, email, phone = '98765 43210') {
  await ok(api(request, 'POST', '/admin/onboarding', { people: [{ name, email, phone }], link_days: 14, send: false }));
  const person = (await ok(api(request, 'GET', '/admin/onboarding'))).people.find((p) => p.email === email.toLowerCase());
  const { link } = await ok(api(request, 'POST', `/admin/onboarding/people/${person.id}/link`));
  return { ...person, path: new URL(link).pathname };
}

export async function verify(page, request, { path, email, phone = '9876543210' }) {
  const seen = (await inbox(request, email)).filter((m) => /code/i.test(m.subject)).length;
  if (path) await page.goto(path);
  await page.getByLabel('Registered email').fill(email);
  await page.getByLabel('Phone number').fill(phone);
  await page.getByRole('button', { name: 'Email me a code' }).click();
  await expect(page.getByRole('heading', { name: 'Check your inbox' })).toBeVisible();
  await page.getByLabel('Digit 1').fill(await readCode(request, email, seen));
}

const answerFor = (label) => {
  const l = label.toLowerCase();
  if (/mobile|phone|number to|contact number|alternate|contact$/.test(l)) return '98111 22334';
  if (/email/.test(l)) return 'referee@college.example';
  if (/year/.test(l)) return '2027';
  if (/cgpa|%/.test(l)) return '8.4';
  if (/semester/.test(l)) return '7th';
  if (/address/.test(l)) return 'House 12, Sector 71, Mohali, Punjab 160071';
  if (/roll|enrol/.test(l)) return '22BCS1045';
  return `Sample ${label.replace(/[^A-Za-z ]/g, '').trim()}`.slice(0, 40);
};

// Answers everything still empty in the open section.
export async function fillSection(page) {
  const stage = page.locator('.ob-stage');
  for (const list of await stage.locator('.kind-list').all()) if (!(await list.locator('.ob-row').count())) await list.locator('.ob-add').click();
  for (const box of await stage.locator('.ob-field input:not([type=checkbox]):not([type=radio]):not([type=file]), .ob-field textarea').all()) {
    if (!(await box.isEnabled()) || (await box.inputValue())) continue;
    const label = await stage.locator(`label[for="${await box.getAttribute('id')}"] > span`).first().innerText();
    if ((await box.getAttribute('type')) === 'date') await box.fill(/birth/i.test(label) ? '2004-05-17' : '2027-01-18');
    else await box.fill(answerFor(label));
  }
  for (const list of await stage.locator('.ob-field select').all()) if ((await list.isEnabled()) && !(await list.inputValue())) await list.selectOption({ index: 1 });
  for (const group of await stage.locator('.ob-choices').all()) if (!(await group.locator('input:checked').count())) await group.locator('input').first().check();
  for (const box of await stage.locator('.ob-consent input').all()) await box.check();
  for (const field of await stage.locator('.kind-file').all()) {
    if (await field.locator('.ob-file').count()) continue;
    const input = field.locator('input[type=file]');
    await input.setInputFiles((await input.getAttribute('accept')).includes('pdf') ? aPdf() : aPhoto('my photo.png'));
    await expect(field.locator('.ob-file:not(.busy):not(.failed)').first()).toBeVisible();
  }
}

export const step = (page, title) => page.locator('.ob-rail .ob-steps button', { hasText: title });

// Every section from the first to the review, checking each one ends up complete.
export async function fillForm(page) {
  const steps = page.locator('.ob-rail .ob-steps button');
  const count = await steps.count();
  for (let i = 0; i < count - 1; i += 1) {
    await steps.nth(i).click();
    await expect(page.locator('.ob-stage-head small')).toHaveText(new RegExp(`Step ${i + 1} of`));
    await fillSection(page);
    await expect(steps.nth(i).locator('small')).toHaveText('Complete');
  }
  await steps.last().click();
}
