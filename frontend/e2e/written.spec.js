import { test, expect } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const adminUsername = process.env.WALKWEL_E2E_ADMIN_USERNAME;
const adminPassword = process.env.WALKWEL_E2E_ADMIN_PASSWORD;
const acceptedPython = readFileSync(
  fileURLToPath(
    new URL("../../problems/two-sum/solutions/accepted.py", import.meta.url),
  ),
  "utf8",
);
const approach =
  "Use a hash map of seen values to their indices.\nFor each index i, compute target - nums[i] and return [seen[complement], i] if present.\nOtherwise store nums[i] = i after checking, so an element is never reused.\nTime: O(n) expected because each index does one hash lookup and insertion.\nSpace: O(n) auxiliary for at most n entries in the hash map.\nHandle duplicates, negative numbers, and a pair containing zero.\n";

async function snapshot(page, testInfo, name, widths = [1440, 390, 375]) {
  const directory = process.env.WALKWEL_E2E_SCREENSHOT_DIR;
  if (directory) mkdirSync(directory, { recursive: true });
  for (const width of widths) {
    await page.setViewportSize({ width, height: width < 600 ? 844 : 1000 });
    await page.evaluate(() => document.fonts.ready);
    const layout = await page.evaluate(() => ({
      viewport: innerWidth,
      width: document.documentElement.scrollWidth,
      clipped: [...document.querySelectorAll("button.btn, a.btn")]
        .filter((button) => {
          const box = button.getBoundingClientRect();
          return (
            box.width > 0 &&
            box.height > 0 &&
            box.right > 0 &&
            box.left < innerWidth &&
            button.scrollWidth > button.clientWidth + 2
          );
        })
        .map((button) => button.textContent.trim()),
    }));
    expect(layout.width, `${name} fits ${width}px`).toBeLessThanOrEqual(
      layout.viewport + 1,
    );
    expect(
      layout.clipped,
      `${name} shows complete action labels at ${width}px`,
    ).toEqual([]);
    await page.screenshot({
      path: directory
        ? join(directory, `${name}-${width}.png`)
        : testInfo.outputPath(`${name}-${width}.png`),
      fullPage: true,
      animations: "disabled",
    });
  }
  await page.setViewportSize({ width: 1440, height: 1000 });
}

async function sourceInEditor(page, source) {
  const editor = page.getByRole("textbox", {
    name: "Python solution editor",
    exact: true,
  });
  await expect(editor).toBeVisible();
  await editor.focus();
  await page.keyboard.press("ControlOrMeta+A");
  await page.evaluate((value) => navigator.clipboard.writeText(value), source);
  await page.keyboard.press("ControlOrMeta+V");
  await expect
    .poll(
      async () =>
        (
          await (
            await page.request.get(
              "/api/platform/candidate/problems/two-sum/draft?language=python",
            )
          ).json()
        ).code,
    )
    .toBe(source);
}

async function executeCode(page, mode) {
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/platform/candidate/submissions") &&
      r.request().method() === "POST",
  );
  await page
    .getByRole("button", {
      name: mode === "run" ? "Run code" : "Submit solution",
      exact: true,
    })
    .click();
  const job = await (await response).json();
  expect(job.kind).toBe("code");
  await expect
    .poll(
      async () => {
        const current = await (
          await page.request.get(
            `/api/platform/candidate/submissions/${job.id}`,
          )
        ).json();
        return current.status === "completed"
          ? current.result.verdict
          : current.status;
      },
      { timeout: 90_000 },
    )
    .toBe("ACCEPTED");
  await expect(page.locator(".result-summary")).toContainText("accepted", {
    timeout: 20_000,
  });
  return job;
}

async function submitWritten(page) {
  const response = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/platform/candidate/written-submissions") &&
      r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Submit written answer", exact: true })
    .click();
  const serverResponse = await response;
  const submission = await serverResponse.json();
  expect(submission.kind).toBe("written");
  expect(submission.status).toBe("awaiting_finish");
  const repeated = await page.request.post(
    "/api/platform/candidate/written-submissions",
    {
      data: serverResponse.request().postDataJSON(),
    },
  );
  expect(repeated.ok()).toBe(true);
  expect((await repeated.json()).id).toBe(submission.id);
  await expect(page.locator(".selected-answer-note")).toContainText(
    "written approach",
  );
  return submission;
}

test("written approaches preserve code, wait for finish, receive strict protocol grading and audited review", async ({
  browser,
  baseURL,
}, testInfo) => {
  test.setTimeout(420_000);
  test.skip(
    process.env.WALKWEL_E2E_WRITTEN !== "true",
    "Set WALKWEL_E2E_WRITTEN=true only for the isolated HTTP-fixture QA server.",
  );
  test.skip(
    !adminUsername || !adminPassword,
    "Use the isolated written QA server and its test-only credentials.",
  );
  const adminContext = await browser.newContext({
    baseURL,
    viewport: { width: 1440, height: 1000 },
  });
  const candidateContext = await browser.newContext({
    baseURL,
    viewport: { width: 1440, height: 1000 },
    permissions: ["clipboard-read", "clipboard-write"],
  });
  const lowContext = await browser.newContext({ baseURL });
  const admin = await adminContext.newPage();
  const candidate = await candidateContext.newPage();
  const browserErrors = [];
  for (const page of [admin, candidate]) {
    page.on("pageerror", (error) => browserErrors.push(error.message));
    page.on("console", (message) => {
      if (message.type() === "error") browserErrors.push(message.text());
    });
  }
  const suffix = Date.now().toString(36).toUpperCase();
  const title = `Written browser round ${suffix}`;
  const joinCode = `WR-${suffix}`;
  const name = `Written Candidate ${suffix}`;
  const lowName = `Low Written Candidate ${suffix}`;
  const providerCalls = async () =>
    await (await admin.request.get("/__qa__/provider-calls")).json();
  const initialProviderCount = (await providerCalls()).count;
  try {
    await admin.goto("/admin");
    await admin.getByLabel("Username", { exact: true }).fill(adminUsername);
    await admin.getByLabel("Password", { exact: true }).fill(adminPassword);
    await admin.getByRole("button", { name: "Enter your workspace" }).click();
    await admin
      .getByRole("button", { name: "Create assessment", exact: true })
      .first()
      .click();
    let dialog = admin.getByRole("dialog", { name: "Create an opportunity" });
    await dialog.getByLabel("Assessment title").fill(title);
    await dialog.getByLabel("Overall duration (minutes)").fill("30");
    await dialog.getByLabel("Access code").fill(joinCode);
    // A coding-only round with written approaches allowed.
    await dialog.getByRole("button", { name: "Next: Rounds" }).click();
    await dialog.getByLabel("Include Round 1 · Aptitude & Technical Questionnaire").uncheck();
    await dialog.getByLabel("Round duration (minutes)").fill("30");
    await dialog
      .getByRole("checkbox", { name: /Allow written approaches/ })
      .check();
    await expect(dialog.getByText(/^AI grader ready/)).toBeVisible();
    await dialog.getByRole("button", { name: "Next: Question sets" }).click();
    // Each problem can be in only one set: this rehearsal keeps one set
    // (set-exclusive.spec.js covers several).
    for (const setName of ["Set C", "Set B"]) {
      await dialog
        .locator(".sets-nav")
        .getByRole("button", { name: new RegExp(`^${setName}`) })
        .click();
      await dialog
        .getByRole("button", { name: "Remove this set", exact: true })
        .click();
    }
    await expect(dialog.locator(".sets-nav > button")).toHaveText([
      /^Set A/,
      /Add set/,
    ]);
    for (const [problemTitle, points] of [
      ["Two Sum", "70"],
      ["Valid Parentheses", "30"],
    ]) {
      await dialog
        .locator(".pick-problem")
        .filter({ has: admin.getByText(problemTitle, { exact: true }) })
        .getByRole("checkbox")
        .check();
      await dialog
        .getByRole("spinbutton", {
          name: `Points for ${problemTitle}`,
          exact: true,
        })
        .fill(points);
      await dialog
        .getByLabel(
          new RegExp(`^Written evaluation guidance for ${problemTitle}`),
        )
        .fill(
          problemTitle === "Two Sum"
            ? "Expected: one-pass hash map. Check complement before inserting to avoid reusing an element. Expected O(n) time, O(n) auxiliary space; duplicates and negatives must work."
            : "Expected: use a stack and matching bracket pairs; reject mismatched closing brackets and leftover openings. O(n) time and O(n) auxiliary space.",
        );
    }
    await snapshot(admin, testInfo, "written-assessment-authoring");
    // The rehearsal pastes from the system clipboard and has no camera.
    await dialog.getByRole("button", { name: "Next: Secure window" }).click();
    await dialog.getByLabel("Enable the secure window").uncheck();
    await dialog.getByRole("radio", { name: /Not included/ }).check();
    await dialog
      .getByRole("checkbox", { name: /Block copy, paste and right-click/ })
      .uncheck();
    await dialog.getByRole("button", { name: "Next: Ready page" }).click();
    await dialog.getByRole("button", { name: "Save draft assessment" }).click();
    const card = admin.locator(".assessment-card").filter({
      has: admin.getByRole("heading", { name: title, exact: true }),
    });
    await card.getByRole("button", { name: "Publish", exact: true }).click();
    await admin
      .getByRole("dialog", { name: "Publish assessment" })
      .getByRole("button", { name: "Publish assessment", exact: true })
      .click();
    await expect(card.getByText("published", { exact: true })).toBeVisible();

    await candidate.goto("/");
    await candidate.getByLabel("Assessment code").fill(joinCode);
    await candidate.getByLabel("Full name", { exact: true }).fill(name);
    await candidate
      .getByLabel("Roll / admission number")
      .fill(`WRITTEN-${suffix}`);
    await candidate
      .getByLabel("Course / program")
      .fill("B.Tech Computer Science");
    await candidate.getByLabel("Phone number").fill("+91 98765 43210");
    await candidate
      .getByLabel("Email address")
      .fill(`written-${suffix.toLowerCase()}@example.edu`);
    await candidate
      .getByRole("button", { name: "Join assessment", exact: true })
      .click();
    await candidate
      .getByRole("checkbox", { name: /I will complete this assessment on my own/ })
      .check();
    await candidate
      .getByRole("button", { name: "Start assessment", exact: true })
      .click();
    await expect(
      candidate.getByRole("heading", { name: "Two Sum", exact: true }),
    ).toBeVisible();
    // With written answers allowed, the tour also shows the written approach desk.
    const tour = candidate.getByRole("dialog", { name: "Coding round tour" });
    await expect(tour).toBeVisible();
    await expect(tour).toContainText("Step 1 of 9");
    await tour.getByRole("button", { name: "Skip tour", exact: true }).click();
    await expect(tour).toHaveCount(0);
    // Students are told they can submit code, a written approach, or both.
    await expect(candidate.locator(".both-approaches")).toContainText(
      "For each problem, submit your code, your written approach, or both, whichever suits you.",
    );
    const initialAttempt = await (
      await candidate.request.get("/api/platform/candidate/attempt")
    ).json();
    expect(initialAttempt.assessment.allow_written).toBe(true);
    await sourceInEditor(candidate, acceptedPython);
    await candidate
      .getByRole("button", { name: "Written approach", exact: true })
      .click();
    const textarea = candidate.getByRole("textbox", {
      name: "Written approach editor",
      exact: true,
    });
    await expect(textarea).toHaveAttribute("maxlength", "20000");
    await expect(
      candidate.getByRole("button", {
        name: "Submit written answer",
        exact: true,
      }),
    ).toBeDisabled();
    await candidate
      .getByRole("button", { name: "Insert outline", exact: true })
      .click();
    await expect(textarea).toHaveValue(/Space complexity/);
    await textarea.fill("x".repeat(20000));
    await textarea.press("End");
    await textarea.press("x");
    await expect(textarea).toHaveValue("x".repeat(20000));
    await textarea.fill(approach);
    await candidate
      .getByRole("button", { name: "Insert outline", exact: true })
      .click();
    await candidate
      .getByRole("dialog", { name: "Replace your draft with an outline?" })
      .getByRole("button", { name: "Keep my draft", exact: true })
      .click();
    await expect(textarea).toHaveValue(approach);
    await expect
      .poll(
        async () =>
          (
            await (
              await candidate.request.get(
                "/api/platform/candidate/problems/two-sum/draft?language=written",
              )
            ).json()
          ).code,
        { timeout: 20_000 },
      )
      .toBe(approach);
    await candidate.reload();
    await expect(textarea).toHaveValue(approach);
    await expect(
      candidate.getByRole("button", { name: "Written approach", exact: true }),
    ).toHaveAttribute("aria-pressed", "true");
    await snapshot(candidate, testInfo, "written-editor-draft");

    await candidate.getByRole("button", { name: "Code", exact: true }).click();
    await expect(
      candidate.getByRole("textbox", {
        name: "Python solution editor",
        exact: true,
      }),
    ).toBeVisible();
    expect(
      (
        await (
          await candidate.request.get(
            "/api/platform/candidate/problems/two-sum/draft?language=python",
          )
        ).json()
      ).code,
    ).toBe(acceptedPython);
    const firstCode = await executeCode(candidate, "submit");
    await expect(candidate.locator(".selected-answer-note")).toContainText(
      "Submitted: code. You can also submit a written approach.",
    );
    await candidate
      .getByRole("button", { name: "Written approach", exact: true })
      .click();
    await expect(candidate.locator(".selected-answer-note")).toContainText(
      "Submitted: code.",
    );
    const firstWritten = await submitWritten(candidate);
    // A written approach keeps the code: both will be evaluated.
    await expect(candidate.locator(".selected-answer-note")).toContainText(
      "Submitted: code and written approach. Both will be evaluated.",
    );
    expect((await providerCalls()).count).toBe(initialProviderCount);
    await candidate.getByRole("button", { name: "Code", exact: true }).click();
    await executeCode(candidate, "run");
    await expect(candidate.locator(".selected-answer-note")).toContainText(
      "Submitted: code and written approach.",
    );
    const latestCode = await executeCode(candidate, "submit");
    await expect(candidate.locator(".selected-answer-note")).toContainText(
      "Submitted: code and written approach.",
    );
    await candidate
      .getByRole("button", { name: "Written approach", exact: true })
      .click();
    const selectedWritten = await submitWritten(candidate);
    expect(selectedWritten.id).not.toBe(firstWritten.id);
    let attempt = await (
      await candidate.request.get("/api/platform/candidate/attempt")
    ).json();
    // The latest code and the latest written approach both count; each replaced
    // only the earlier one of its own kind.
    expect(attempt.answer_modes["two-sum"].kind).toBe("written");
    expect(attempt.answer_modes["two-sum"].code.submission_id).toBe(latestCode.id);
    expect(attempt.answer_modes["two-sum"].written.submission_id).toBe(selectedWritten.id);
    const kept = attempt.submissions.map((s) => s.id);
    expect(kept).not.toContain(firstCode.id);
    expect(kept).not.toContain(firstWritten.id);
    // During the test the code's own marks show; the written grade stays hidden.
    expect(attempt.score).toBe(70);
    expect((await providerCalls()).count).toBe(initialProviderCount);
    await candidate
      .getByRole("button", { name: "Submissions", exact: true })
      .click();
    await expect(
      candidate
        .locator(".candidate-submission")
        .filter({ hasText: "Written answer" })
        .first(),
    ).not.toContainText("undefined");
    await snapshot(candidate, testInfo, "written-submission-history");

    await candidate
      .locator(".question-list")
      .getByRole("button", { name: /Valid Parentheses/ })
      .click();
    // Switching saves and refreshes first; wait so the next click reaches the
    // Valid Parentheses desk rather than the outgoing Two Sum one.
    await expect(
      candidate.getByRole("heading", { name: "Valid Parentheses", exact: true }),
    ).toBeVisible();
    await candidate
      .getByRole("button", { name: "Written approach", exact: true })
      .click();
    await textarea.fill(
      "Unsumbitted draft only. This must not become an answer when I finish.",
    );
    await candidate
      .getByRole("button", { name: "Finish test", exact: true })
      .click();
    dialog = candidate.getByRole("dialog", {
      name: "Ready to call it a test?",
    });
    await expect(dialog).toContainText("1 of 2 problems");
    await expect(dialog.locator(".finish-answer-modes")).toContainText(
      "1 written answer",
    );
    await expect(dialog.locator(".finish-answer-modes")).toContainText(
      "1 code answer",
    );
    await snapshot(candidate, testInfo, "written-finish-confirmation");
    await dialog
      .getByRole("button", { name: "Finish assessment", exact: true })
      .click();
    await expect(
      candidate.getByRole("heading", {
        name: "You showed up. You solved.",
        exact: true,
      }),
    ).toBeVisible();
    await expect
      .poll(
        async () =>
          (
            await (
              await candidate.request.get(
                `/api/platform/candidate/submissions/${selectedWritten.id}`,
              )
            ).json()
          ).status,
        { timeout: 45_000 },
      )
      .toBe("completed");
    await expect
      .poll(async () => (await providerCalls()).count)
      .toBe(initialProviderCount + 1);
    attempt = await (
      await candidate.request.get("/api/platform/candidate/attempt")
    ).json();
    expect(attempt.answer_modes["valid-parentheses"]).toBeUndefined();
    // Two Sum counts the higher of its accepted code (100%) and its written
    // approach (79%, graded once): 70 of 70 points.
    expect(attempt.score).toBe(70);
    const protocol = (await providerCalls()).requests.at(-1);
    expect(protocol.context.candidate_answer).toBe(approach);
    expect(protocol.context.task_expectations).toContain(
      "Check complement before inserting",
    );
    expect(protocol.context).not.toHaveProperty("candidate");
    expect(protocol.context.problem).not.toHaveProperty("hidden_tests");
    await snapshot(candidate, testInfo, "written-assessment-completed");

    // A second independent session gives sorting and filtering two distinct marks.
    const joined = await lowContext.request.post(
      "/api/platform/candidate/join",
      {
        data: {
          join_code: joinCode,
          name: lowName,
          roll_number: `WRITTEN-LOW-${suffix}`,
          course: "B.Tech",
          phone: "+91 98765 43210",
          email: `written-low-${suffix.toLowerCase()}@example.edu`,
          pin: `private-low-${suffix}`,
        },
      },
    );
    expect(joined.ok()).toBe(true);
    // Rounds open only after the ready page's declaration is accepted.
    const started = await lowContext.request.post(
      "/api/platform/candidate/start",
      { data: { accept: true, consents: { rules: true } } },
    );
    expect(started.ok()).toBe(true);
    const lowSubmission = await lowContext.request.post(
      "/api/platform/candidate/written-submissions",
      {
        data: {
          problem_id: "two-sum",
          text: "QA_LOW_CASE\nTry every pair and return two indices that add to the target.",
          idempotency_key: `low-${suffix}`,
        },
      },
    );
    expect(lowSubmission.ok()).toBe(true);
    const lowId = (await lowSubmission.json()).id;
    expect((await providerCalls()).count).toBe(initialProviderCount + 1);
    expect(
      (await lowContext.request.post("/api/platform/candidate/finalize")).ok(),
    ).toBe(true);
    await expect
      .poll(
        async () =>
          (
            await (
              await lowContext.request.get(
                `/api/platform/candidate/submissions/${lowId}`,
              )
            ).json()
          ).status,
        { timeout: 45_000 },
      )
      .toBe("completed");

    await admin
      .getByRole("button", { name: "Reports & insights", exact: true })
      .click();
    await admin
      .getByRole("combobox", { name: "Filter by assessment" })
      .selectOption(initialAttempt.assessment.id);
    await admin
      .getByRole("combobox", { name: "Filter by response type" })
      .selectOption("written");
    await admin
      .getByRole("combobox", { name: "Filter by grading state" })
      .selectOption("needs_attention");
    await expect(
      admin.getByRole("button", { name, exact: true }),
    ).toBeVisible();
    await expect(
      admin.getByRole("button", { name: lowName, exact: true }),
    ).toBeVisible();
    // Code and written answers for one problem: the student is in both filters.
    await admin
      .getByRole("combobox", { name: "Filter by response type" })
      .selectOption("code");
    await expect(
      admin.getByRole("button", { name, exact: true }),
    ).toBeVisible();
    await expect(
      admin.getByRole("button", { name: lowName, exact: true }),
    ).toHaveCount(0);
    await admin
      .getByRole("combobox", { name: "Filter by response type" })
      .selectOption("written");
    await expect(
      admin.getByRole("button", { name, exact: true }),
    ).toBeVisible();
    await admin.getByLabel("Minimum score (points)").fill("20");
    await admin.getByLabel("Maximum score (points)").fill("80");
    await expect(
      admin.getByRole("button", { name: lowName, exact: true }),
    ).toHaveCount(0);
    await expect(
      admin.getByRole("button", { name, exact: true }),
    ).toBeVisible();
    await admin.getByLabel("Minimum score (points)").fill("");
    await admin.getByLabel("Maximum score (points)").fill("");
    await expect(
      admin.getByRole("button", { name: lowName, exact: true }),
    ).toBeVisible();
    await admin
      .getByRole("combobox", { name: "Sort candidates" })
      .selectOption("score_desc");
    await expect(
      admin.locator(".candidate-name .table-link").first(),
    ).toHaveText(name);
    await admin
      .getByRole("combobox", { name: "Sort candidates" })
      .selectOption("score_asc");
    await expect(
      admin.locator(".candidate-name .table-link").first(),
    ).toHaveText(lowName);
    await snapshot(admin, testInfo, "written-report-filters");
    await admin.getByRole("button", { name, exact: true }).click();
    dialog = admin.getByRole("dialog", { name, exact: true });
    // One card per problem with its latest code and its latest written approach,
    // one row each; the problem counts the higher.
    const twoSum = dialog.locator(".latest-solution").filter({ hasText: "Two Sum" });
    await expect(twoSum.locator(".latest-solution-title small")).toHaveText("Latest code and latest written approach · both evaluated");
    await expect(twoSum.locator(".latest-solution-score")).toContainText("70.0");
    await expect(twoSum.locator(".latest-solution-score")).toContainText("higher of code and written");
    const answerRows = twoSum.locator(".latest-solution-answer");
    await expect(answerRows).toHaveCount(2);
    await expect(answerRows.nth(0).locator(".latest-solution-kind")).toContainText("Code");
    await expect(answerRows.nth(0)).toContainText("tests passed");
    await expect(answerRows.nth(0).locator(".latest-solution-answer-score")).toContainText("70.0");
    await expect(answerRows.nth(1).locator(".latest-solution-kind")).toContainText("Written approach");
    await expect(answerRows.nth(1)).toContainText("AI graded · review needed");
    await expect(answerRows.nth(1).locator(".latest-solution-answer-score")).toContainText("55.3");
    await snapshot(admin, testInfo, "written-both-answers-card");
    const unanswered = dialog.locator(".latest-solution").filter({ hasText: "Valid Parentheses" });
    await expect(unanswered).toContainText("No submission");
    // Its saved written draft is shown for review, unmarked; the submitted answers are unchanged.
    await expect(unanswered.locator(".saved-work-detail", { hasText: "Saved written approach" })).toHaveCount(1);
    await expect(unanswered.locator(".saved-work-note")).toContainText("Not submitted · not marked.");
    await expect(dialog.locator(".written-submission-detail")).toHaveCount(1);
    let selectedDetail = twoSum.locator(".written-submission-detail");
    await selectedDetail.locator(":scope > summary").click();
    await expect(selectedDetail.locator(".written-response-text")).toHaveText(
      approach,
    );
    await expect(selectedDetail.locator(".written-grade")).toContainText("79");
    await selectedDetail
      .getByRole("button", { name: "Review & approve grade", exact: true })
      .click();
    await expect(
      selectedDetail.getByLabel("Final human grade (out of 100)"),
    ).toHaveValue("79");
    await selectedDetail
      .getByLabel("Required review reason")
      .fill(
        "Reviewed algorithm and complexity evidence; approve the provisional grade.",
      );
    await snapshot(admin, testInfo, "written-human-review");
    await selectedDetail
      .getByRole("button", { name: "Save audited human grade", exact: true })
      .click();
    await expect(
      selectedDetail.getByText("Audited human grade", { exact: true }),
    ).toBeVisible();
    await selectedDetail
      .getByRole("button", { name: "Update human grade", exact: true })
      .click();
    await selectedDetail
      .getByLabel("Final human grade (out of 100)")
      .fill("80");
    await selectedDetail
      .getByLabel("Required review reason")
      .fill(
        "Rechecked duplicate handling and award one additional justified point.",
      );
    await selectedDetail
      .getByRole("button", { name: "Save audited human grade", exact: true })
      .click();
    await expect(selectedDetail.locator(".written-human-review")).toContainText(
      "80",
    );
    await expect(answerRows.nth(1).locator(".latest-solution-answer-score")).toContainText("56.0");
    const audit = await (
      await admin.request.get("/api/platform/admin/audit")
    ).json();
    expect(
      audit.filter(
        (item) =>
          item.action === "written.review" &&
          item.subject_id === selectedWritten.id,
      ),
    ).toHaveLength(2);
    await dialog
      .getByRole("button", { name: "Close dialog", exact: true })
      .click();
    await expect(admin.getByRole("button", { name, exact: true })).toHaveCount(
      0,
    );
    await admin
      .getByRole("combobox", { name: "Filter by grading state" })
      .selectOption("complete");
    await expect(
      admin.getByRole("button", { name, exact: true }),
    ).toBeVisible();
    await expect(
      admin.getByRole("button", { name: lowName, exact: true }),
    ).toHaveCount(0);
    // The detailed file: every field, with the page's filters.
    const exportLink = admin.getByRole("link", {
      name: "Detailed CSV",
      exact: true,
    });
    const href = await exportLink.getAttribute("href");
    expect(href).toContain("response_type=written");
    expect(href).toContain("grading_state=complete");
    expect(href).toContain("sort=score_asc");
    const csvResponse = await admin.request.get(href);
    expect(csvResponse.ok()).toBe(true);
    const csv = await csvResponse.text();
    expect(csv).toContain(name);
    expect(csv).not.toContain(lowName);
    expect(csv).toContain("56.0");
    expect(csv).toContain("written_review_pending");
    // The results sheet: the same students, with the marks of each part (written counts as coding).
    const resultsHref = await admin
      .getByRole("link", { name: "Download results", exact: true })
      .getAttribute("href");
    expect(resultsHref).toContain("grading_state=complete");
    expect(resultsHref).toContain("layout=results");
    const results = (await (await admin.request.get(resultsHref)).text()).replace(/^﻿/, "");
    const [header, ...lines] = results.trim().split(/\r?\n/);
    expect(header).toMatch(/^Name,Roll number,Email,Aptitude marks.*,Coding marks.*,Total marks/);
    expect(lines).toHaveLength(1);
    expect(lines[0]).toContain(name);
    const columns = header.split(",");
    const cell = (title) => lines[0].split(",")[columns.findIndex((c) => c.startsWith(title))];
    // Code and written approach have their own columns; the total counts the
    // higher of the two for each problem.
    expect(cell("Coding marks")).toBe("70");
    expect(cell("Written approach marks")).toBe("56");
    expect(cell("Total marks")).toBe("70");
    // No aptitude round, so no aptitude times; the coding time and the address are filled in.
    expect(columns.slice(-4)).toEqual(["Avg seconds per aptitude question", "Avg seconds per technical question", "Coding time (minutes)", "IP address"]);
    expect([cell("Avg seconds per aptitude question"), cell("Avg seconds per technical question")]).toEqual(["", ""]);
    expect(Number(cell("Coding time (minutes)"))).toBeGreaterThan(0);
    expect(cell("IP address")).toBe("127.0.0.1");
    await snapshot(admin, testInfo, "written-reviewed-report");
    expect(browserErrors).toEqual([]);
  } finally {
    await adminContext.close();
    await candidateContext.close();
    await lowContext.close();
  }
});
