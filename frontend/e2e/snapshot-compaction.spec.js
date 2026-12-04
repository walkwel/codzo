// Change: snapshots are compressed in the background by a separate low-priority
// process on a schedule; a failure halts it until an administrator resumes it.
// Uses the real scheduler, child process, database and files of the QA server.
import { test, expect } from '@playwright/test';
import { adminContext, api, captureSurface, createAssessment, hasAdmin, joinAs, unique, watchErrors } from './helpers.js';

// Draws a screen-like or camera-like frame on a canvas and uploads it exactly the
// way the secure window does (canvas.toBlob JPEG, same endpoint).
async function upload(page, kind, width, height, quality) {
  return page.evaluate(async ({ kind, width, height, quality }) => {
    const canvas = Object.assign(document.createElement('canvas'), { width, height });
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#f4f5fb';
    ctx.fillRect(0, 0, width, height);
    ctx.fillStyle = '#111a52';
    ctx.fillRect(0, 0, Math.round(width * 0.19), height);
    ctx.font = `${Math.max(9, Math.round(height / 42))}px sans-serif`;
    for (let y = 24; y < height; y += Math.max(12, Math.round(height / 34))) {
      ctx.fillStyle = `rgb(${(y * 7) % 120}, ${((y * 3) % 90) + 30}, 140)`;
      ctx.fillText(`Return the median of nums1 and nums2 in O(log(m + n)) time · line ${y}`, Math.round(width * 0.22), y);
    }
    for (let i = 0; i < 500; i += 1) {
      ctx.fillStyle = `hsl(${(i * 37) % 360} 60% 50%)`;
      ctx.fillRect((i * 53) % width, (i * 97) % height, 5, 5);
    }
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', quality));
    const response = await fetch(`/api/platform/candidate/proctor/media?kind=${kind}`, {
      method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'image/jpeg' }, body: blob,
    });
    return { status: response.status, size: blob.size };
  }, { kind, width, height, quality });
}

test('snapshots are compressed in the background and a failure halts it until resumed', async ({ browser, baseURL }, testInfo) => {
  test.setTimeout(240_000);
  test.skip(!hasAdmin, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const errors = [];
  const admin = await adminContext(browser, baseURL);
  const adminPage = await admin.newPage();
  watchErrors(adminPage, errors, 'admin: ');
  const candidateContext = await browser.newContext({ baseURL, viewport: { width: 1280, height: 900 } });
  const candidate = await candidateContext.newPage();
  try {
    // Start from a clean, paused schedule (an earlier run may have left it halted), so
    // these uploads wait for this test instead of an automatic run.
    await api(admin.request, 'POST', '/admin/snapshot-compaction/resume');
    expect((await api(admin.request, 'POST', '/admin/snapshot-compaction/pause')).body.status).toBe('paused');
    const suffix = unique();
    const assessment = await createAssessment(admin.request, {
      title: `Compression ${suffix}`, duration_minutes: 40, join_code: `ZIP-${suffix}`,
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
      rounds: { aptitude: { enabled: false, duration_minutes: 10, questions: [] }, coding: { enabled: true, duration_minutes: 30 } },
      proctoring: { lockdown: false, single_monitor: false, camera: 'optional' },
    });
    const { attempt } = await joinAs(candidateContext.request, assessment.join_code);
    await candidate.goto('/');
    await expect(candidate.getByRole('heading', { name: 'System check', exact: true })).toBeVisible();
    const uploads = [await upload(candidate, 'identity', 320, 240, 0.72), await upload(candidate, 'camera', 320, 240, 0.72),
                     await upload(candidate, 'screen', 1280, 720, 0.6)];
    expect(uploads.map((u) => u.status)).toEqual([201, 201, 201]);
    const sizeBefore = (await api(admin.request, 'GET', `/admin/assessments/${assessment.id}/media`)).body.total.bytes;

    // The live monitor's clean-up dialog shows the background compression.
    await adminPage.goto('/');
    await adminPage.getByRole('button', { name: 'Live monitor', exact: true }).click();
    await adminPage.getByRole('combobox', { name: 'Choose assessment to monitor' }).selectOption(assessment.id);
    await adminPage.getByRole('button', { name: 'Clean up snapshots', exact: true }).click();
    const dialog = adminPage.getByRole('dialog', { name: 'Clean up snapshots' });
    const strip = dialog.getByRole('region', { name: 'Background compression' });
    const waiting = strip.locator('.compaction-facts > span').filter({ hasText: 'waiting' });
    await expect(strip).toContainText('Background compression · Paused');
    await expect(waiting).toHaveText(/^[1-9]\d* waiting$/);
    await captureSurface(adminPage, testInfo, 'compaction-paused', [1440, 390]);

    // Resume: the scheduler starts the child process within seconds and drains the queue.
    await strip.getByRole('button', { name: 'Resume', exact: true }).click();
    await expect(strip).toContainText(/Background compression · (On|Compressing now)/);
    await expect(waiting).toHaveText('0 waiting', { timeout: 90_000 });
    await expect.poll(async () => (await api(admin.request, 'GET', '/admin/snapshot-compaction')).body.last_result.status, { timeout: 60_000 }).toBe('complete');
    await expect(strip).toContainText(/Every 60 minutes, a separate low-priority process re-encodes new snapshots/);
    await captureSurface(adminPage, testInfo, 'compaction-on', [1440, 390]);
    const after = (await api(admin.request, 'GET', `/admin/assessments/${assessment.id}/media`)).body.total.bytes;
    expect(after).toBeLessThan(sizeBefore);
    // Every snapshot is still a valid image; the screen capture is 1024 px wide now.
    const media = (await api(admin.request, 'GET', `/admin/monitor/${attempt.id}`)).body.media;
    expect(media).toHaveLength(3);
    const widths = await adminPage.evaluate(async (items) => {
      const result = {};
      for (const item of items) {
        const image = new Image();
        image.src = `${item.url}?fresh=${Date.now()}`;
        await image.decode();
        const bytes = new Uint8Array(await (await fetch(image.src)).arrayBuffer());
        result[item.kind] = { width: image.naturalWidth, marked: new TextDecoder('latin1').decode(bytes.slice(0, 64)).includes('walkwel-compressed-v1') };
      }
      return result;
    }, media);
    expect(widths).toEqual({ screen: { width: 1024, marked: true }, camera: { width: 320, marked: true }, identity: { width: 320, marked: true } });
    await expect(strip).toContainText('Background compression · On');

    // A failure halts it: nothing runs again until an administrator resumes it.
    expect((await admin.request.post('/__qa__/compaction-fail-next')).status()).toBe(200);
    await strip.getByRole('button', { name: 'Run now', exact: true }).click();
    await expect(strip).toContainText('Background compression · Halted', { timeout: 90_000 });
    await expect(strip).toContainText('QA: simulated failure (snapshot folder unavailable)');
    await expect(strip.getByRole('button', { name: 'Run now', exact: true })).toHaveCount(0);
    expect((await api(admin.request, 'POST', '/admin/snapshot-compaction/run')).status).toBe(409);
    await captureSurface(adminPage, testInfo, 'compaction-halted', [1440, 390]);
    await strip.getByRole('button', { name: 'Resume compression', exact: true }).click();
    await expect(strip).toContainText('Background compression · On');
    expect((await api(admin.request, 'GET', '/admin/snapshot-compaction')).body.status).toMatch(/waiting|running/);
    expect(errors).toEqual([]);
  } finally {
    await admin.close();
    await candidateContext.close();
  }
});
