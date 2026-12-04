import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

// These tests fulfil built application files and API fixtures in the browser.
// They do not start an API, use credentials, or write to an assessment database.
// A documentation-only IP gives Chrome a genuine insecure HTTP origin, while
// loopback receives the same secure-context exception as the local application.
const LAN = 'http://192.0.2.1:8099';
const LOOPBACK = 'http://127.0.0.1:8099';
const frontend = fileURLToPath(new URL('..', import.meta.url));
// WALKWEL_E2E_BUILD_DIR tests another build (for example an isolated QA build).
const build = resolve(process.env.WALKWEL_E2E_BUILD_DIR || resolve(frontend, '../codzo/static/app'));
const source = resolve(frontend, 'src/secure.js');
const mime = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.woff2': 'font/woff2',
};

function readyAttempt({ camera = 'required', screen = 'required', camera_exempt = false } = {}) {
  return {
    id: 'capture-regression-attempt', status: 'ready',
    server_time: Date.now() / 1000,
    candidate: { name: 'Capture Test Candidate', roll_number: 'CAPTURE-001' },
    assessment: { title: 'Capture requirements', duration_minutes: 30, instructions: '' },
    set: { name: 'Set A', problems: [] },
    proctoring: {
      camera, screen, lockdown: false, chromium_only: false,
      single_monitor: false, safe_exam_browser: false, camera_exempt,
    },
    ready_page: { dos: ['Follow the assessment rules.'], donts: [] },
    round_plan: [{ key: 'coding', title: 'Coding', duration_minutes: 30, items: 1 }],
    flow: { phase: 'ready', rounds: [{ key: 'coding', status: 'upcoming' }], violations: 0 },
  };
}

async function fixture(page, origin, policy) {
  const errors = [];
  const mutations = [];
  const bodies = [];
  const reports = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) {
      await route.abort();
      return;
    }
    if (url.pathname === '/api/platform/candidate/start') {
      // Record what Start sends; refuse it so the page stays on the readiness check.
      mutations.push(url.pathname);
      bodies.push(request.postDataJSON());
      await route.fulfill({ status: 422, contentType: 'application/json', body: JSON.stringify({ detail: 'Fixture: start recorded' }) });
      return;
    }
    if (url.pathname.startsWith('/api/platform/')) {
      if (request.method() !== 'GET') mutations.push(url.pathname);
      if (url.pathname === '/api/platform/candidate/camera-check') reports.push(request.postDataJSON());
      const body = url.pathname === '/api/platform/session'
        ? { role: 'candidate' }
        : url.pathname === '/api/platform/candidate/attempt'
          ? readyAttempt(policy)
          : {};
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(body) });
      return;
    }
    if (url.pathname === '/_capture-test/secure.js') {
      // Test the actual shared capture guards directly, including paths whose
      // readiness buttons are intentionally disabled. React hooks and API calls
      // are unrelated to enableCamera/enableScreen and are never called here.
      const module = (await readFile(source, 'utf8'))
        .replace(/^import \{ useEffect, useState \} from "react";\r?\n/m,
          'const useEffect = () => {}; const useState = () => {};\n')
        .replace(/^import \{ api, uploadSnapshot \} from "\.\/api";\r?\n/m,
          'const api = async () => ({}); const uploadSnapshot = async () => ({});\n');
      await route.fulfill({ status: 200, contentType: mime['.js'], body: module });
      return;
    }
    const file = resolve(build, url.pathname === '/' ? 'index.html' : `.${decodeURIComponent(url.pathname)}`);
    if (!file.startsWith(build + sep)) {
      await route.fulfill({ status: 404, body: 'Not found' });
      return;
    }
    try {
      await route.fulfill({ status: 200, contentType: mime[extname(file)] || 'application/octet-stream', body: await readFile(file) });
    } catch (error) {
      errors.push(`Missing built test asset: ${url.pathname}: ${error.code || error.message}`);
      await route.fulfill({ status: 404, body: 'Not found' });
    }
  });
  await page.goto(origin);
  await expect(page.getByRole('heading', { name: 'System check', exact: true })).toBeVisible();
  return { errors, mutations, bodies, reports };
}

async function acceptRules(page) {
  for (const consent of await page.locator('.consents input[type="checkbox"]').all()) await consent.check();
}

async function assertFits(page) {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 });
    await page.evaluate(() => document.fonts.ready);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);
  }
}

function mockCapture({ missing, cameraError, cameras } = {}) {
  window.__captureCalls = [];
  const devices = navigator.mediaDevices;
  if (!devices) return;
  if (cameras !== undefined) {
    // What the computer reports without any prompt: how many cameras are connected.
    Object.defineProperty(devices, 'enumerateDevices', {
      configurable: true,
      value: async () => Array.from({ length: cameras }, (_, i) => ({ kind: 'videoinput', deviceId: '', groupId: `g${i}`, label: '' })),
    });
  }
  for (const [method, kind] of [['getUserMedia', 'camera'], ['getDisplayMedia', 'screen']]) {
    Object.defineProperty(devices, method, {
      configurable: true,
      value: missing === kind ? undefined : async (constraints) => {
        window.__captureCalls.push({ kind, constraints });
        if (kind === 'camera' && cameraError) throw new DOMException(cameraError.message, cameraError.name);
        const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 480 });
        const painter = canvas.getContext('2d');
        painter.fillStyle = '#2b3990';
        painter.fillRect(0, 0, 640, 480);
        const stream = canvas.captureStream(1);
        if (kind === 'screen') stream.getVideoTracks()[0].getSettings = () => ({ displaySurface: 'monitor' });
        return stream;
      },
    });
  }
}

test('HTTP LAN readiness explains HTTPS and blocks unavailable required capture', async ({ page }, testInfo) => {
  const observed = await fixture(page, LAN);
  expect(await page.evaluate(() => ({ secure: window.isSecureContext, devices: typeof navigator.mediaDevices })))
    .toEqual({ secure: false, devices: 'undefined' });
  await expect(page.getByRole('alert').filter({ hasText: /HTTPS/ })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Enable camera', exact: true })).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Share screen', exact: true })).toBeDisabled();
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeDisabled();
  await assertFits(page);
  await page.screenshot({ path: testInfo.outputPath('lan-capture-https-required-mobile.png'), fullPage: true });
  // Start is never sent; the placement team is told that this camera cannot work.
  await expect(page.getByText('Waiting for the placement team')).toBeVisible();
  expect(observed.mutations).toEqual(['/api/platform/candidate/camera-check']);
  expect(observed.reports).toEqual([{ status: 'failed', issue: 'The assessment link is not HTTPS, so the browser hides the camera' }]);
  expect(observed.errors).toEqual([]);
});

test('HTTP LAN assessment without capture requirements remains ready to start', async ({ page }) => {
  const observed = await fixture(page, LAN, { camera: 'off', screen: 'off' });
  expect(await page.evaluate(() => window.isSecureContext)).toBe(false);
  await expect(page.getByRole('alert').filter({ hasText: /HTTPS/ })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Enable camera', exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Share screen', exact: true })).toHaveCount(0);
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeEnabled();
  expect(observed.mutations).toEqual([]);
  expect(observed.errors).toEqual([]);
});

test('loopback camera and entire-screen capture retain the existing working path', async ({ page }, testInfo) => {
  await page.addInitScript(mockCapture);
  const observed = await fixture(page, LOOPBACK);
  expect(await page.evaluate(() => window.isSecureContext)).toBe(true);
  await expect(page.getByRole('alert').filter({ hasText: /HTTPS/ })).toHaveCount(0);
  await page.getByRole('button', { name: 'Enable camera', exact: true }).click();
  await expect(page.locator('.camera-preview')).toBeVisible();
  await page.getByRole('button', { name: 'Share screen', exact: true }).click();
  await expect(page.getByText('Your entire screen is shared.', { exact: true })).toBeVisible();
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeEnabled();
  const calls = await page.evaluate(() => window.__captureCalls);
  expect(calls.map((call) => call.kind)).toEqual(['camera', 'screen']);
  expect(calls[0].constraints.audio).toBe(false);
  expect(calls[1].constraints.video.displaySurface).toBe('monitor');
  expect(calls[1].constraints.audio).toBe(false);
  await assertFits(page);
  await page.screenshot({ path: testInfo.outputPath('loopback-capture-ready-mobile.png'), fullPage: true });
  expect(observed.mutations).toEqual([]);
  expect(observed.errors).toEqual([]);
});

for (const missing of ['camera', 'screen']) {
  test(`secure context missing ${missing} API disables only its capture action`, async ({ page }) => {
    await page.addInitScript(mockCapture, { missing });
    const observed = await fixture(page, LOOPBACK);
    expect(await page.evaluate(() => window.isSecureContext)).toBe(true);
    const camera = page.getByRole('button', { name: 'Enable camera', exact: true });
    const screen = page.getByRole('button', { name: 'Share screen', exact: true });
    await expect(missing === 'camera' ? camera : screen).toBeDisabled();
    await expect(missing === 'camera' ? screen : camera).toBeEnabled();
    await (missing === 'camera' ? screen : camera).click();
    expect((await page.evaluate(() => window.__captureCalls)).map((call) => call.kind))
      .toEqual([missing === 'camera' ? 'screen' : 'camera']);
    await acceptRules(page);
    await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeDisabled();
    await expect(page.getByRole('alert').filter({ hasText: /HTTPS/ })).toHaveCount(0);
    expect(observed.errors).toEqual([]);
  });
}

// "Optional" (the default): the candidate may start without ever turning the camera
// on; nothing to confirm or toggle. Only "Required" blocks.
test('optional camera: the candidate starts without turning it on, nothing to confirm', async ({ page }, testInfo) => {
  await page.addInitScript(mockCapture, { cameras: 1 });
  const observed = await fixture(page, LOOPBACK, { camera: 'optional', screen: 'off' });
  const start = page.getByRole('button', { name: 'Start assessment', exact: true });
  await expect(page.getByText('Camera · optional', { exact: true })).toBeVisible();
  await expect(page.getByText('Optional for this assessment: turn it on for periodic photos, or start without it.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Enable camera', exact: true })).toBeEnabled();
  await expect(page.getByRole('checkbox', { name: /no working camera/ })).toHaveCount(0);
  await acceptRules(page);
  await expect(start).toBeEnabled();
  await expect(page.getByText(/Still needed/)).toHaveCount(0);
  await assertFits(page);
  await page.screenshot({ path: testInfo.outputPath('camera-optional-ready.png'), fullPage: true });
  await start.click();
  await expect(page.getByText('Fixture: start recorded')).toBeVisible();
  const [body] = observed.bodies;
  expect(body.consents.camera).toBe(false);
  // Still sent so a server on the previous release accepts the start as well.
  expect(body.consents.no_camera).toBe(true);
  expect(body.client.camera_ready).toBe(false);
  expect(body.client.camera_issue).toBe('The camera was not turned on');
  // The camera was never requested.
  expect(await page.evaluate(() => window.__captureCalls)).toEqual([]);
  expect(observed.errors).toEqual([]);
});

test('optional camera: a camera that fails to start never blocks the start', async ({ page }) => {
  await page.addInitScript(mockCapture, { cameras: 1, cameraError: { name: 'NotFoundError', message: 'Requested device not found' } });
  const observed = await fixture(page, LOOPBACK, { camera: 'optional', screen: 'off' });
  await page.getByRole('button', { name: 'Enable camera', exact: true }).click();
  await expect(page.getByText(/No camera was found\. Connect a webcam, then try again\. If it still does not work, you can continue/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Try again', exact: true })).toBeEnabled();
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Start assessment', exact: true }).click();
  await expect(page.getByText('Fixture: start recorded')).toBeVisible();
  expect(observed.bodies[0].client.camera_ready).toBe(false);
  expect(observed.bodies[0].client.camera_issue).toContain('No camera was found');
  expect(observed.errors).toEqual([]);
});

test('optional camera: no camera connected or no HTTPS needs no attempt', async ({ page }) => {
  const observed = await fixture(page, LAN, { camera: 'optional', screen: 'off' });
  // Only an optional camera is affected, so there is no HTTPS error for the whole page.
  await expect(page.getByRole('alert').filter({ hasText: /HTTPS/ })).toHaveCount(0);
  await expect(page.getByText('This link is not HTTPS, so the camera cannot be used here. You can continue without it.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Enable camera', exact: true })).toHaveCount(0);
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeEnabled();
  await page.getByRole('button', { name: 'Start assessment', exact: true }).click();
  await expect(page.getByText('Fixture: start recorded')).toBeVisible();
  expect(observed.bodies[0].consents.no_camera).toBe(true);
  expect(observed.bodies[0].client.camera_issue).toMatch(/not HTTPS/);
  expect(observed.errors).toEqual([]);
});

test('optional camera: a camera turned on is used with photo consent, or can be turned off again', async ({ page }, testInfo) => {
  await page.addInitScript(mockCapture, { cameras: 1 });
  const observed = await fixture(page, LOOPBACK, { camera: 'optional', screen: 'off' });
  const start = page.getByRole('button', { name: 'Start assessment', exact: true });
  await page.getByRole('button', { name: 'Enable camera', exact: true }).click();
  await expect(page.locator('.camera-preview')).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /no working camera/ })).toHaveCount(0);
  const photos = page.getByRole('checkbox', { name: /periodic camera photos/ });
  await expect(photos).toBeVisible();
  // Photos need consent; the camera can also simply be turned off again.
  await page.getByRole('checkbox', { name: /I will follow the assessment rules/ }).check();
  await expect(start).toBeDisabled();
  await expect(page.getByText('Still needed: photo consent (or turn the camera off).')).toBeVisible();
  await assertFits(page);
  await page.screenshot({ path: testInfo.outputPath('camera-optional-on.png'), fullPage: true });
  await page.getByRole('button', { name: 'Turn off', exact: true }).click();
  await expect(page.locator('.camera-preview')).toHaveCount(0);
  await expect(photos).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Enable camera', exact: true })).toBeEnabled();
  await expect(start).toBeEnabled();
  // Turned on again: used with consent.
  await page.getByRole('button', { name: 'Enable camera', exact: true }).click();
  await expect(page.locator('.camera-preview')).toBeVisible();
  await expect(photos).not.toBeChecked();
  await expect(start).toBeDisabled();
  await photos.check();
  await expect(start).toBeEnabled();
  await start.click();
  await expect(page.getByText('Fixture: start recorded')).toBeVisible();
  expect(observed.bodies[0].client.camera_ready).toBe(true);
  expect(observed.bodies[0].consents).toMatchObject({ camera: true, no_camera: false });
  expect(observed.bodies[0].client.camera_issue).toBeNull();
  expect(observed.errors).toEqual([]);
});

// "Required": a computer without a camera cannot start. It tells the placement team,
// and starts once they allow it; the page picks that up by itself.
test('camera required: no camera waits for the placement team, then starts once allowed', async ({ page }, testInfo) => {
  test.setTimeout(60_000);
  await page.addInitScript(mockCapture, { cameras: 0 });
  const policy = { camera: 'required', screen: 'off' };
  const observed = await fixture(page, LOOPBACK, policy);
  await expect(page.getByText('No camera is connected to this computer. Connect a webcam, then enable it.')).toBeVisible();
  await expect(page.getByText('Waiting for the placement team')).toBeVisible();
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeDisabled();
  await expect.poll(() => observed.reports).toEqual([{ status: 'missing', issue: 'No camera is connected to this computer' }]);
  await assertFits(page);
  await page.screenshot({ path: testInfo.outputPath('camera-required-waiting-mobile.png'), fullPage: true });
  // The placement team allows it from the live monitor; the next refresh opens Start.
  Object.assign(policy, { camera: 'optional', camera_exempt: true });
  await expect(page.getByText('The placement team allowed you to take this assessment without a camera.')).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText('Waiting for the placement team')).toHaveCount(0);
  await acceptRules(page);
  await page.getByRole('button', { name: 'Start assessment', exact: true }).click();
  await expect(page.getByText('Fixture: start recorded')).toBeVisible();
  // No camera ran, so none is used (the photo consent given earlier changes nothing).
  expect(observed.bodies[0].client.camera_ready).toBe(false);
  expect(observed.reports).toHaveLength(1);
  expect(observed.errors).toEqual([]);
});

test('camera required: a listed camera is tried first, and a blocked one is reported with its reason', async ({ page }) => {
  await page.addInitScript(mockCapture, { cameras: 1, cameraError: { name: 'NotAllowedError', message: 'Permission denied' } });
  const observed = await fixture(page, LOOPBACK, { camera: 'required', screen: 'off' });
  await expect(page.getByText('Waiting for the placement team')).toHaveCount(0);
  await page.getByRole('button', { name: 'Enable camera', exact: true }).click();
  await expect(page.getByRole('alert').filter({ hasText: 'Camera access is blocked' })).toBeVisible();
  await expect(page.getByText('Waiting for the placement team')).toBeVisible();
  await expect.poll(() => observed.reports.map((report) => report.status)).toEqual(['blocked']);
  expect(observed.reports[0].issue).toMatch(/^Camera access is blocked/);
  expect(observed.errors).toEqual([]);
});

test('a candidate the placement team allowed to continue without a camera starts directly', async ({ page }) => {
  await page.addInitScript(mockCapture, { cameras: 0 });
  const observed = await fixture(page, LOOPBACK, { camera: 'optional', screen: 'off', camera_exempt: true });
  await expect(page.getByText('The placement team allowed you to take this assessment without a camera.')).toBeVisible();
  await expect(page.getByRole('checkbox', { name: /This computer has no working camera/ })).toHaveCount(0);
  await acceptRules(page);
  await expect(page.getByRole('button', { name: 'Start assessment', exact: true })).toBeEnabled();
  expect(observed.errors).toEqual([]);
});

for (const [origin, name] of [[LAN, 'SecureContextError'], [LOOPBACK, 'MediaCaptureUnsupportedError']]) {
  test(`shared capture methods reject safely with ${name}`, async ({ page }) => {
    if (origin === LOOPBACK) {
      await page.addInitScript(() => {
        Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: undefined });
      });
    }
    const observed = await fixture(page, origin);
    const failures = await page.evaluate(async () => {
      const { secure } = await import('/_capture-test/secure.js');
      const results = [];
      for (const method of ['enableCamera', 'enableScreen']) {
        try {
          await secure[method]();
          results.push({ method, name: 'unexpected success', message: '' });
        } catch (error) {
          results.push({ method, name: error.name, message: error.message });
        }
      }
      return results;
    });
    expect(failures.map((failure) => failure.name)).toEqual([name, name]);
    if (origin === LAN) for (const failure of failures) expect(failure.message).toMatch(/HTTPS/);
    expect(observed.errors).toEqual([]);
  });
}
