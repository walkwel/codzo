// Shared helpers for the specs that set up their data through the API and then
// exercise one feature in a real browser. Never used against production data.
import { expect } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';

export const ADMIN = {
  username: process.env.WALKWEL_E2E_ADMIN_USERNAME,
  password: process.env.WALKWEL_E2E_ADMIN_PASSWORD,
};
export const hasAdmin = Boolean(ADMIN.username && ADMIN.password);

export const unique = () => Date.now().toString(36).toUpperCase() + Math.random().toString(36).slice(2, 5).toUpperCase();

// Console errors and uncaught exceptions, collected for an `expect(...).toEqual([])` at the end.
export function watchErrors(page, list, label = '') {
  page.on('pageerror', (error) => list.push(`${label}${error.message}`));
  page.on('console', (message) => {
    if (message.type() === 'error') list.push(`${label}${message.text()}`);
  });
}

// A browser context signed in as the administrator (cookie shared with its pages).
export async function adminContext(browser, baseURL, options = {}) {
  const context = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 }, ...options });
  const response = await context.request.post('/api/platform/admin/login', { data: ADMIN });
  expect(response.status(), await response.text()).toBe(200);
  return context;
}

export async function api(request, method, path, data) {
  const response = await request.fetch('/api/platform' + path, { method, data });
  const text = await response.text();
  let body;
  try {
    body = JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: response.status(), body };
}

export async function createAssessment(request, body, { publish = true } = {}) {
  const created = await api(request, 'POST', '/admin/assessments', body);
  expect(created.status, JSON.stringify(created.body)).toBe(201);
  if (!publish) return created.body;
  const published = await api(request, 'POST', `/admin/assessments/${created.body.id}/publish`);
  expect(published.status, JSON.stringify(published.body)).toBe(200);
  return published.body;
}

export async function joinAs(request, joinCode, overrides = {}) {
  const suffix = unique();
  const body = {
    join_code: joinCode,
    roll_number: `ROLL-${suffix}`,
    name: `Candidate ${suffix}`,
    course: 'B.Tech Computer Science',
    phone: '+91 98765 43210',
    email: `candidate-${suffix.toLowerCase()}@example.edu`,
    pin: `pin-${suffix}`,
    ...overrides,
  };
  const joined = await api(request, 'POST', '/candidate/join', body);
  expect(joined.status, JSON.stringify(joined.body)).toBe(200);
  return { attempt: joined.body, credentials: body };
}

// Layout checks at several widths (no sideways scroll, no clipped button labels),
// with a full-page screenshot of each.
export async function captureSurface(page, testInfo, name, widths = [1440, 1280, 390]) {
  const directory = process.env.WALKWEL_E2E_SCREENSHOT_DIR;
  if (directory) mkdirSync(directory, { recursive: true });
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
    await page.evaluate(() => document.fonts.ready);
    const layout = await page.evaluate(() => ({
      viewport: innerWidth,
      document: document.documentElement.scrollWidth,
      clippedButtons: [...document.querySelectorAll('button.btn, a.btn')]
        .filter((button) => {
          const box = button.getBoundingClientRect();
          const style = getComputedStyle(button);
          return box.width > 0 && box.height > 0 && box.right > 0 && box.left < innerWidth &&
            style.visibility !== 'hidden' && button.scrollWidth > button.clientWidth + 2;
        })
        .map((button) => button.textContent.trim()),
    }));
    expect(layout.document, `${name} at ${width}px should fit the viewport`).toBeLessThanOrEqual(layout.viewport + 1);
    expect(layout.clippedButtons, `${name} at ${width}px should show complete action labels`).toEqual([]);
    await page.screenshot({
      path: directory ? join(directory, `${name}-${width}.png`) : testInfo.outputPath(`${name}-${width}.png`),
      fullPage: true,
      animations: 'disabled',
    });
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

// Email through the QA server's local SMTP server (see /__qa__/smtp), saved with the Email
// settings API as an administrator would on the page. Returns that server's details.
export async function useLocalMail(request, changes = {}) {
  const smtp = await (await request.get('/__qa__/smtp')).json();
  const current = await api(request, 'GET', '/admin/mail-settings');
  expect(current.status, JSON.stringify(current.body)).toBe(200);
  const saved = await api(request, 'PUT', '/admin/mail-settings', {
    version: current.body.version, provider: 'smtp', sender: 'placements@walkwel-qa.example', sender_name: '',
    reply_to: '', per_minute: 600, smtp_host: smtp.host, smtp_port: smtp.port, smtp_security: 'none',
    smtp_username: smtp.username, smtp_password: smtp.password, tenant_id: '', client_id: '', client_secret: null, ...changes,
  });
  expect(saved.status, JSON.stringify(saved.body)).toBe(200);
  return smtp;
}
