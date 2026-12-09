import { test, expect } from '@playwright/test';

// Multi-round journey: ready page and consent, the locked aptitude round, the
// secure-window countdown, round transition, coding round, live monitoring,
// a resume request approved by an administrator, and the aptitude report.
const adminUsername = process.env.WALKWEL_E2E_ADMIN_USERNAME;
const adminPassword = process.env.WALKWEL_E2E_ADMIN_PASSWORD;
const API = '/api/platform';

async function expectFits(page, name, widths = [1440, 1280, 390]) {
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
    await page.evaluate(() => document.fonts.ready);
    const layout = await page.evaluate(() => ({
      viewport: innerWidth,
      document: document.documentElement.scrollWidth,
      clipped: [...document.querySelectorAll('button.btn, a.btn')].filter((button) => {
        const box = button.getBoundingClientRect();
        return box.width > 0 && box.height > 0 && box.right > 0 && box.left < innerWidth &&
          getComputedStyle(button).visibility !== 'hidden' && button.scrollWidth > button.clientWidth + 2;
      }).map((button) => button.textContent.trim()),
    }));
    expect(layout.document, `${name} at ${width}px should fit the viewport`).toBeLessThanOrEqual(layout.viewport + 1);
    expect(layout.clipped, `${name} at ${width}px should show complete action labels`).toEqual([]);
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

// The candidate's webcam: a painted canvas stream. Chrome's synthetic capture device
// (--use-fake-device-for-media-stream) died in about 1 of 6 bare launches on the test
// machine, after which Chrome reported no camera at all. The application code path is
// the same: getUserMedia, a live video track, the preview, snapshots and "ended".
function paintedCamera() {
  const original = navigator.mediaDevices?.getUserMedia?.bind(navigator.mediaDevices);
  if (!original) return;
  navigator.mediaDevices.getUserMedia = async (constraints) => {
    if (!constraints?.video) return original(constraints);
    const canvas = Object.assign(document.createElement('canvas'), { width: 640, height: 480 });
    const g = canvas.getContext('2d');
    let tick = 0;
    const paint = () => {
      tick += 1;
      g.fillStyle = '#1c2675';
      g.fillRect(0, 0, 640, 480);
      g.fillStyle = '#eacb86';
      g.beginPath();
      g.arc(320 + 140 * Math.sin(tick / 8), 240, 80, 0, Math.PI * 2);
      g.fill();
    };
    paint();
    setInterval(paint, 100);
    return canvas.captureStream(10);
  };
}

// What a real unplug does: the track ends and fires "ended".
async function unplugCamera(page, videoSelector) {
  await page.locator(videoSelector).evaluate((video) => {
    const track = video.srcObject.getVideoTracks()[0];
    track.stop();
    track.dispatchEvent(new Event('ended'));
  });
}

test('aptitude and coding rounds in a secure window, monitored, resumed and reported', async ({ browser, baseURL }) => {
  test.setTimeout(300_000);
  test.skip(!adminUsername || !adminPassword, 'Set WALKWEL_E2E_ADMIN_USERNAME/PASSWORD for an authorized fresh test deployment.');
  const suffix = Date.now().toString(36).toUpperCase();
  const adminContext = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 } });
  const candidateContext = await browser.newContext({ baseURL, viewport: { width: 1440, height: 1000 }, permissions: ['camera'] });
  await candidateContext.addInitScript(paintedCamera);
  const admin = await adminContext.newPage();
  const candidate = await candidateContext.newPage();
  const browserErrors = [];
  for (const [label, page] of [['admin', admin], ['candidate', candidate]]) {
    page.on('pageerror', (error) => browserErrors.push(`${label}: ${error.message}`));
    page.on('console', (message) => {
      // Rejected requests (409/422) are expected where the test probes the rules.
      if (message.type() === 'error' && !/409|422/.test(message.text())) browserErrors.push(`${label}: ${message.text()}`);
    });
  }
  try {
    expect((await admin.request.post(`${API}/admin/login`, { data: { username: adminUsername, password: adminPassword } })).ok()).toBe(true);
    const figure = await admin.evaluate(() => {
      const canvas = Object.assign(document.createElement('canvas'), { width: 360, height: 120 });
      const g = canvas.getContext('2d');
      g.fillStyle = '#fff';
      g.fillRect(0, 0, 360, 120);
      g.lineWidth = 4;
      g.strokeStyle = '#2b3990';
      g.strokeRect(20, 30, 60, 60);
      g.beginPath();
      g.arc(150, 60, 30, 0, Math.PI * 2);
      g.stroke();
      g.strokeRect(220, 30, 60, 60);
      return canvas.toDataURL('image/png');
    });
    const bank = [
      ['Quantitative aptitude', 'What is 15% of 240?', ['32', '34', '36', '38'], 2],
      ['Quantitative aptitude', 'A train **150 m** long passes a pole in 15 seconds. Its speed in km/h?', ['30', '36', '40', '45'], 1],
      ['Logical reasoning', 'Next in the series 2, 6, 12, 20, 30, ?', ['36', '40', '42', '44'], 2],
      ['Logical reasoning', 'Which shape repeats in the figure?', ['Square', 'Circle', 'Triangle', 'Hexagon'], 0, figure],
      ['Verbal ability', 'Closest in meaning to **candid**?', ['Frank', 'Secretive', 'Careless', 'Proud'], 0],
      ['Verbal ability', 'Pick the correctly spelt word.', ['Accomodate', 'Acommodate', 'Accommodate', 'Acomodate'], 2],
    ];
    const ids = [];
    for (const [category, prompt, options, correct, image] of bank) {
      const created = await admin.request.post(`${API}/admin/aptitude/questions`, {
        data: { category, prompt: `${prompt} (${suffix})`, options, correct_index: correct, difficulty: 'Medium',
                explanation: `Worked solution ${suffix}.`, ...(image ? { image } : {}) },
      });
      expect(created.ok(), await created.text()).toBe(true);
      ids.push((await created.json()).id);
    }
    const joinCode = `RND-${suffix}`;
    const createdAssessment = await admin.request.post(`${API}/admin/assessments`, { data: {
      title: `Rounds rehearsal ${suffix}`, duration_minutes: 40, join_code: joinCode,
      instructions: 'Bring your college ID card.',
      sets: [{ name: 'Set A', problems: [{ problem_id: 'two-sum', points: 100 }] }],
      rounds: { aptitude: { enabled: true, duration_minutes: 10, same_for_all_sets: true, negative_marking: 0.25,
                            questions: ids.map((id) => ({ question_id: id, marks: 1 })) },
                coding: { enabled: true, duration_minutes: 25 } },
      proctoring: { lockdown: true, grace_seconds: 15, max_violations: 3, camera: 'required', screen: 'off', snapshot_interval_seconds: 20,
                    block_clipboard: true, single_monitor: true, chromium_only: false, reconnect_grace_seconds: 180, single_session: true,
                    watermark: true, seb_config_key: '' },
      ready_page: {},
    } });
    expect(createdAssessment.ok(), await createdAssessment.text()).toBe(true);
    const assessment = await createdAssessment.json();
    expect((await admin.request.post(`${API}/admin/assessments/${assessment.id}/publish`)).ok()).toBe(true);

    // Ready page: nothing starts until the checks pass and the candidate consents.
    await candidate.goto('/');
    await candidate.getByLabel('Assessment code').fill(joinCode);
    await candidate.getByLabel('Full name', { exact: true }).fill(`Rounds Candidate ${suffix}`);
    await candidate.getByLabel('Roll / admission number').fill(`RND-${suffix}`);
    await candidate.getByLabel('Course / program').fill('B.Tech Computer Science');
    await candidate.getByLabel('Phone number').fill('+91 98765 43210');
    await candidate.getByLabel('Email address').fill(`rounds-${suffix.toLowerCase()}@example.edu`);
    await candidate.getByRole('button', { name: 'Join assessment', exact: true }).click();
    const start = candidate.getByRole('button', { name: 'Start assessment', exact: true });
    await expect(start).toBeDisabled();
    await expect(candidate.getByText(/Still needed: camera/)).toBeVisible();
    const before = await (await candidate.request.get(`${API}/candidate/attempt`)).json();
    expect(before.status).toBe('ready');
    expect(before.set.problems).toEqual([]);
    expect((await candidate.request.get(`${API}/candidate/aptitude/paper`)).ok()).toBe(false);
    await expectFits(candidate, 'ready page');
    await candidate.getByRole('button', { name: 'Enable camera', exact: true }).click();
    await expect(candidate.locator('.camera-preview')).toBeVisible();
    // A camera that stops before the start is named, and the start waits for it.
    await unplugCamera(candidate, '.camera-preview');
    await expect(candidate.getByText('Your camera stopped. Check that no other app is using it, then turn it on again.')).toBeVisible();
    await expectFits(candidate, 'ready page, camera stopped', [1440, 390, 360]);
    for (const box of await candidate.locator('.consents input[type=checkbox]').all()) await box.check();
    await expect(start).toBeDisabled();
    await expect(candidate.getByText('Still needed: camera.')).toBeVisible();
    await candidate.getByRole('button', { name: 'Turn camera on again', exact: true }).click();
    await expect(candidate.locator('.camera-preview')).toBeVisible();
    await start.click();

    // Aptitude round, inside the secure window.
    await expect(candidate.locator('.question-card')).toBeVisible({ timeout: 20_000 });
    expect(await candidate.evaluate(() => Boolean(document.fullscreenElement))).toBe(true);
    await expect(candidate.locator('.palette .camera-dock video')).toBeVisible();
    await expect(candidate.locator('.camera-bubble')).toHaveCount(0);
    // The candidate's paper carries text and opaque option keys only: no key, no explanation.
    const paper = await (await candidate.request.get(`${API}/candidate/aptitude/paper`)).json();
    expect(paper.questions).toHaveLength(6);
    for (const question of paper.questions) {
      expect(Object.keys(question).sort()).toEqual(['answer', 'id', 'image', 'marked', 'marks', 'number', 'options', 'prompt', 'section', 'time', 'visited']);
      // The candidate's own saved time on the question (on screen, away, visits), or nothing yet.
      if (question.time !== null) expect(question.time.map((n) => typeof n)).toEqual(['number', 'number', 'number']);
      for (const option of question.options) expect(Object.keys(option).sort()).toEqual(['key', 'text']);
    }
    expect(JSON.stringify(paper)).not.toContain(`Worked solution ${suffix}`);
    // The coding problem stays hidden until its round opens.
    expect((await candidate.request.get(`${API}/candidate/problems/two-sum`)).ok()).toBe(false);

    await candidate.locator('.option').nth(1).click();
    await expect(candidate.locator('.save-pill')).toHaveText(/Saved/);
    await candidate.keyboard.press('ArrowRight');
    await candidate.keyboard.press('3');
    await candidate.keyboard.press('m');
    await expect(candidate.getByRole('button', { name: 'Marked for review' })).toBeVisible();
    await expect(candidate.locator('.palette-progress b')).toHaveText('2');
    await expectFits(candidate, 'aptitude round');

    // Leaving full screen opens the countdown; returning closes it.
    await candidate.evaluate(() => document.exitFullscreen());
    await expect(candidate.locator('.lock-overlay')).toBeVisible();
    await expect(candidate.locator('.lock-card')).toContainText('Warning 1 of 3');
    await candidate.getByRole('button', { name: 'Return to secure window', exact: true }).click();
    await expect(candidate.locator('.lock-overlay')).toHaveCount(0);
    // A camera that stops mid-round counts like leaving: countdown, then restore.
    await unplugCamera(candidate, '.palette .camera-dock video');
    await expect(candidate.locator('#lock-title')).toHaveText('Your camera stopped');
    await expect(candidate.locator('.lock-card')).toContainText('Warning 2 of 3');
    await candidate.getByRole('button', { name: 'Return to secure window', exact: true }).click();
    await expect(candidate.locator('.lock-overlay')).toHaveCount(0);
    await expect(candidate.locator('.palette .camera-dock video')).toBeVisible();

    await candidate.getByRole('button', { name: 'Submit round', exact: true }).first().click();
    const submitDialog = candidate.getByRole('dialog', { name: 'Submit the aptitude round?' });
    await expect(submitDialog).toContainText('2');
    await submitDialog.getByRole('button', { name: 'Submit round', exact: true }).click();
    await expect(candidate.locator('.transition-card')).toBeVisible();
    // A submitted round accepts no more answers.
    const late = await candidate.request.put(`${API}/candidate/aptitude/answers/${paper.questions[0].id}`, {
      data: { option: paper.questions[0].options[0].key },
    });
    expect(late.status()).toBe(409);
    await candidate.getByRole('button', { name: /Begin coding round/ }).click();
    await expect(candidate.getByRole('textbox', { name: 'Python solution editor' })).toBeVisible({ timeout: 60_000 });
    // The coding round starts with its tour, which stays dismissed after a skip.
    await candidate.getByRole('dialog', { name: 'Coding round tour' }).getByRole('button', { name: 'Skip tour', exact: true }).click();
    await expect(candidate.getByRole('dialog', { name: 'Coding round tour' })).toHaveCount(0);
    await expect(candidate.locator('.candidate-sidebar-bottom .camera-dock')).toBeVisible();

    // Live monitor: the candidate, their round and the recorded exit.
    await admin.goto('/');
    await admin.getByRole('button', { name: 'Live monitor', exact: true }).first().click();
    await admin.selectOption('.monitor-select', assessment.id);
    const tile = admin.locator('.monitor-tile').first();
    await expect(tile).toContainText(`Rounds Candidate ${suffix}`);
    await expect(tile).toContainText('Coding');
    await tile.click();
    const live = admin.getByRole('dialog', { name: `Rounds Candidate ${suffix}` });
    await live.getByRole('button', { name: /Timeline/ }).click();
    await expect(live.locator('.timeline')).toContainText('fullscreen exit', { ignoreCase: true });
    // The dialog holds still while the page polls and its clocks tick: typing over
    // several seconds is not interrupted, and the scroll position stays put.
    await admin.setViewportSize({ width: 1440, height: 640 });
    await live.getByRole('button', { name: 'Actions', exact: true }).click();
    // A required camera can be waived for this one candidate, with an audited reason.
    await expect(live.getByRole('button', { name: 'Allow without camera', exact: true })).toBeDisabled();
    const note = live.getByRole('textbox', { name: 'Message' });
    await note.click();
    await note.pressSequentially('Please keep your face visible.', { delay: 150 });
    await expect(note).toHaveValue('Please keep your face visible.');
    await expect(note).toBeFocused();
    await live.evaluate((el) => { el.scrollTop = el.scrollHeight; });
    const scrolled = await live.evaluate((el) => el.scrollTop);
    expect(scrolled).toBeGreaterThan(0);
    await admin.waitForTimeout(5000);
    expect(await live.evaluate((el) => el.scrollTop)).toBe(scrolled);
    await admin.setViewportSize({ width: 1440, height: 1000 });
    await live.getByRole('button', { name: 'Close dialog' }).click();

    // Finishing by mistake, then asking to continue.
    await candidate.getByRole('button', { name: 'Finish test', exact: true }).click();
    await candidate.getByRole('dialog', { name: 'Ready to call it a test?' }).getByRole('button', { name: 'Finish assessment', exact: true }).click();
    await expect(candidate.getByRole('heading', { name: 'You showed up. You solved.', exact: true })).toBeVisible();
    expect(await candidate.evaluate(() => Boolean(document.fullscreenElement))).toBe(false);
    // Once finished, the candidate's snapshots can be deleted to free storage.
    await expect(admin.locator('.monitor-tile').first()).toContainText('Completed', { timeout: 20_000 });
    await admin.locator('.monitor-tile').first().click();
    const finishedView = admin.getByRole('dialog', { name: `Rounds Candidate ${suffix}` });
    await finishedView.getByRole('button', { name: /^Snapshots \([1-9]/ }).click();
    await finishedView.getByRole('button', { name: 'Delete all snapshots', exact: true }).click();
    await finishedView.getByRole('button', { name: 'Delete snapshots', exact: true }).click();
    await expect(finishedView.getByText(/^Deleted \d+ snapshots?/)).toBeVisible();
    await expect(finishedView.getByRole('heading', { name: 'No snapshots stored' })).toBeVisible();
    await finishedView.getByRole('button', { name: 'Close dialog' }).click();
    await candidate.getByRole('textbox', { name: 'Reason for your request' }).fill('My laptop battery died during the coding round.');
    await candidate.getByRole('button', { name: 'Request to continue', exact: true }).click();
    await expect(candidate.getByText('Your request to continue is with the placement team.')).toBeVisible();
    await admin.reload();
    await admin.getByRole('button', { name: 'Live monitor', exact: true }).first().click();
    await admin.selectOption('.monitor-select', assessment.id);
    const requests = admin.locator('.resume-panel');
    await expect(requests).toContainText('My laptop battery died');
    await requests.getByRole('button', { name: 'Approve', exact: true }).click();
    await expect(candidate.getByRole('button', { name: 'Resume assessment', exact: true })).toBeVisible({ timeout: 30_000 });
    await expect(candidate.locator('.ready-round.paused')).toContainText('Coding');

    // The aptitude report: two answers, scored on the server only.
    await admin.getByRole('button', { name: 'Reports & insights', exact: true }).first().click();
    await admin.getByRole('combobox', { name: 'Filter by assessment' }).selectOption(assessment.id);
    await expect(admin.locator('tbody')).toContainText('Ready to resume', { ignoreCase: true });
    await admin.getByRole('button', { name: `Rounds Candidate ${suffix}`, exact: true }).click();
    const report = admin.getByRole('dialog', { name: `Rounds Candidate ${suffix}` });
    await report.getByRole('button', { name: /Aptitude answers/ }).click();
    await expect(report.locator('.aptitude-item')).toHaveCount(6);
    const summary = await report.locator('.aptitude-score small').textContent();
    const [, correct, wrong] = summary.match(/(\d+) correct · (\d+) wrong/);
    expect(Number(correct) + Number(wrong)).toBe(2);
    expect(browserErrors).toEqual([]);
  } finally {
    await adminContext.close();
    await candidateContext.close();
  }
});
