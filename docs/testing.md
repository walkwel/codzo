# Verification record

This record distinguishes platform behavior, real code execution and deployment
capacity. Passing one does not imply that the others are established. Results
below were measured on the development Windows machine on 16 October 2026.

## Automated checks

The platform suite in `tests/test_platform.py` covers opaque sessions and hashed
passwords, revoked cookies, same-origin mutation checks, random balanced set
allocation, PIN-protected rejoin, assignment and deadline persistence, question
and submission isolation, immutable live assessments, exact-source autosave and
stale-tab conflicts, idempotency, queue admission, server deadlines, finalization,
weighted best-submit scoring, hidden-test confidentiality, spreadsheet-safe CSV
and integrity events. Queue tests verify recovery with unique lease tokens,
rejection of stale completion, jobs completing after finalization and bounded
infrastructure retries without marks. They use a deterministic judge double;
they do not execute submitted programs.

Nineteen platform integration tests passed. The initial non-sandbox run passed
**202 tests**, with 20 sandbox tests excluded, in 30.09 seconds. The subsequent
complete suite passed **223 tests**, including all 20 real sandbox tests, in
155.18 seconds while the Docker build ran concurrently. This includes
problem import validation, core compiler static/unit checks and additional
administrator-control tests. The installed Starlette/httpx combination emitted
one deprecation warning about a future test transport; it did not fail a test.
This Windows sandbox denied pytest access to its default user temporary
directory; an explicit workspace temporary directory resolved that environment
issue:

```powershell
New-Item -ItemType Directory -Path data -Force
.\.venv\Scripts\python.exe -m pytest -m 'not sandbox' -q --basetemp D:/codzo/data/pytest-final
```

On a Docker host, run the same non-sandbox suite without installing Python on
the host:

```powershell
docker compose --profile test run --build --rm test
```

The GitLab build job uses this test container before building and deploying the
application images.

The existing `tests/test_sandbox.py` is a separate real go-judge test suite.
Its 15 tests passed against the running sandbox, and five additional real
snapshot/import sandbox tests passed. These cover the retained compiler and
snapshot execution rather than the fake platform judge.
Browser tests in `frontend/e2e/platform.spec.js` likewise enqueue real code for
the two-sum run and submit journey. They require a built application, reachable
sandbox and dedicated authorized test database. Browser execution results are
reported separately from the integration tests.

After adding HTTP compression and completing frontend session/network recovery,
the affected platform, operational-control and import suites passed **95/95**
checks. Both final browser tests passed in **29.0 seconds** against the built
application and real sandbox, including review controls, time extension,
autosave restoration, language switching and mobile enrollment.

## Packaged application and PostgreSQL checks

The previous multi-stage `docker/api.Dockerfile` built successfully using Node 24 and
Python 3.12. The current deployment builds separate frontend and backend images
from `docker/frontend.Dockerfile` and `docker/backend.Dockerfile`. A disposable
application container passed the UI response,
administrator sign-in, assessment creation and publication, enrollment, durable
queue execution through the real Python sandbox, hidden-test redaction, a
100-point report and finalization. The container was removed afterward.
The production frontend dependency audit reported zero vulnerabilities.

A separate disposable PostgreSQL 17 container passed 48 simultaneous enrollment
requests with 12 request threads: allocation was exactly 16/16/16 across three
sets. Checks also covered PIN-protected rejoin preserving the attempt and
deadline, optimistic draft conflicts, idempotent submission acceptance, two
concurrent `SKIP LOCKED` claims returning distinct jobs, two real Python
ACCEPTED evaluations, weighted reports, CSV and rejection after closing the
assessment. The container and its disposable database were removed. This
verifies the PostgreSQL path; it is not a full production capacity rehearsal.

Both Chromium browser tests passed against the built application and real
sandbox. The full journey created and edited three equally weighted sets,
published the assessment, previewed/imported a JSON problem, enrolled a candidate
with a private PIN, pasted and autosaved a real Python solution in Monaco,
refreshed without changing assignment/deadline, switched language and question,
ran visible examples and submitted all tests successfully, checked the weighted
70/100 administrator report and retained source, exported CSV, saved a private
shortlist review, granted a documented time extension, finalized the assessment
and confirmed that a new submission was rejected. No uncaught browser JavaScript
errors occurred. A second test verified the 390-pixel entry layout without
horizontal overflow. Screenshots are retained under `frontend/test-results`.

## Local 400-candidate HTTP rehearsal

The authorized harness created 400 independent candidate sessions against an
isolated local API at port 8099, using SQLite, one API process, no judge worker,
40 concurrent HTTP requests, three autosave/poll rounds per candidate and a
three-set assessment. It did not execute any candidate code. The browser asset
and Monaco workload were not part of this HTTP-only measurement.

The first run enrolled **400 of 400** candidates in 21.51 seconds. All 400
problem-detail requests succeeded. Of 1,200 autosaves, 1,194 succeeded and six
experienced transport errors. Of 1,200 attempt polls, 1,194 succeeded and six
experienced transport errors. The API emitted no application exception logs.
The measurements include a long-lived pool of 400 independent HTTP clients;
connection keepalive behavior was investigated with a separate repeated run.

| First run request | Requests | HTTP 200 | Transport errors | p95 latency |
| --- | ---: | ---: | ---: | ---: |
| Enrollment | 400 | 400 | 0 | 5,766.84 ms |
| Problem detail | 400 | 400 | 0 | 1,063.60 ms |
| Autosave | 1,200 | 1,194 | 6 | 1,554.49 ms |
| Attempt poll | 1,200 | 1,194 | 6 | 728.84 ms |

The repeated run used a new enrollment prefix, the same assessment/database,
60-second HTTP client and Uvicorn keepalive settings, and the same 40-request
concurrency. **All 3,200 requests succeeded with zero transport or HTTP errors**
in 53.34 seconds: 26.28 seconds for enrollment and 27.06 seconds for the presence
workload. This is consistent with idle-connection turnover causing the earlier
transport failures, although changing both client/server settings is not an
isolated proof of the cause.

| Repeated run request | Requests | HTTP 200 | p95 latency |
| --- | ---: | ---: | ---: |
| Enrollment | 400 | 400 | 6,345.95 ms |
| Problem detail | 400 | 400 | 980.48 ms |
| Autosave | 1,200 | 1,200 | 1,413.15 ms |
| Attempt poll | 1,200 | 1,200 | 494.96 ms |

The complete first-run measurement is in the gitignored
`data/load-results-400.json`. The harness reports transport failures rather than
silently retrying and reporting only successes. No candidate PIN, cookie or
administrator password appears in its report.
The repeated measurement is `data/load-results-400-keepalive.json`.

These numbers are a development baseline, **not certification for a real
400-person hiring round**. Production verification remains a PostgreSQL-backed
rehearsal on the target infrastructure, real language and hidden-test mix,
timeouts and memory-limit programs, synchronized final submissions, worker
recovery, TLS/reverse-proxy behavior, backup restore and observed queue wait.

## Reproducing a rehearsal

Create a new published assessment containing a real question in every set, then
use a unique roll prefix. The explicit flag authorizes rehearsal enrollment;
the harness writes real candidate records:

```powershell
.\.venv\Scripts\python.exe scripts/load_test.py --base-url http://127.0.0.1:8077 --join-code YOUR-REHEARSAL-CODE --allow-create-candidates --candidates 400 --concurrency 40 --rounds 3 --output data/load-results.json
```

Add `--submit-code problems/two-sum/solutions/accepted.py --problem-id two-sum
--language python` to enqueue real judge work. HTTP acceptance and completed
evaluation latencies are separate report sections; inspect both. Do not use
these commands against a live hiring assessment or someone else's server.

Browser checks use explicit credentials from the test deployment environment:

```powershell
$env:WALKWEL_E2E_BASE_URL = 'http://127.0.0.1:8090'
$env:WALKWEL_E2E_ADMIN_USERNAME = $env:CODZO_ADMIN_USERNAME
$env:WALKWEL_E2E_ADMIN_PASSWORD = $env:CODZO_ADMIN_PASSWORD
Set-Location frontend
npm.cmd test:e2e
```

If Playwright Chromium is not installed, install it with `npx.cmd playwright
install chromium`, or set `WALKWEL_E2E_CHROME` to an installed Chrome/Edge
executable. Tests retain screenshots and traces on failure; protect these
artifacts because they can contain candidate details and submitted source.

## UI theme refresh — 16 October 2026

The visual refresh uses the existing local variable fonts with their full weight
ranges, a shared midnight/indigo palette, stronger type hierarchy, and consistent
cards, controls, navigation and dialogs. The candidate and administrator flows
retain their existing state and API behavior. Assessment-code input validation
also uses a browser-compatible pattern for the same letters, digits, underscore
and hyphen characters.

The expanded browser regression checks viewport overflow and action-label
clipping while capturing the main pages and dialogs at 1440, 1280 and 390 px,
plus a narrower candidate editor. It exercises the actual Monaco editor, its
theme/font controls, autosave and recovery, real compiler evaluation, imports,
weighted reports, CSV, hiring review, time extension and finalization. Browser
console errors are treated as failures. Screenshots can be written to a private
directory using `WALKWEL_E2E_SCREENSHOT_DIR`.

Final result: **2 browser tests passed in 44.5 seconds**, with **47 responsive
captures**, no horizontal document overflow or clipped action labels, and no
uncaught JavaScript or browser-console errors. The 375 px candidate header/editor
also passed. Both real run and mobile submission passed 13/13 cases and retained
the configured 70/100 weighted report. The production frontend build passed.
The existing local application serves the refreshed assets after a page reload.

## Written solutions — 19 October 2026

The add-on preserves compiler evaluation and adds immutable written revisions,
separate drafts, one selected submission mode per problem, deferred OpenAI
grading, a frozen rubric/model policy, and audited human review. Existing
assessments remain code-only. See [the feature and setup guide](written-solutions.md).

Verification completed on disposable databases, without changing the existing
local application's assessment records:

- **279 non-sandbox pytest checks passed**, including 42 grading adapter/rubric
  checks and 34 written-platform cases. Coverage includes authorization,
  disabled opt-in, immutable revisions, idempotent network retries, concurrent
  save/finalize races, deadlines and closure without a browser, extensions,
  latest-mode scoring, worker lease recovery/fencing, configuration loss,
  rejected credentials, bounded failures, human overrides, private-guidance
  isolation, code/written queue separation, report filters/CSV, and the additive
  version 1 to 2 migration. The final full run took 159.13 seconds while browser
  checks also ran.
- **20 real sandbox pytest checks passed** in 47.22 seconds, retaining the
  original compiler/driver behavior across supported languages.
- **Three browser workflows passed**: the existing real-compiler administrator
  and candidate workflow (50.3 seconds), mobile enrollment (1.2 seconds), and
  the new written-answer workflow (52.0 seconds). The latter checks both code
  and written submissions for the same problem, separate drafts and refresh,
  the 20,000-character limit, outline replacement confirmation, no provider
  request until finish, no silent submission of drafts, weighted results,
  highest/lowest sorting, response/grading/score filters, human approval and
  override history, and filtered CSV export. Browser error arrays were empty.
  Desktop/mobile layout checks include 1440, 390 and 375 px. Screenshots are in
  the private `data/written-qa/screenshots` directory.
  After the final report-badge stacking and rubric-spacing adjustment, the
  written workflow passed again in 52.5 seconds using the tracked test harness.
  There are 71 responsive captures, with no document overflow or clipped action
  labels. The harness readiness probe and default written-spec skip also passed.
- The production frontend build and Compose configuration validation passed.
  Compose was validated with disposable placeholder secrets. The existing
  Monaco bundle-size warning and FastAPI TestClient deprecation warning remain.

The browser harness uses the actual API, database, worker, compiler and
`WrittenGrader` serialization/validation path. Only the external OpenAI HTTP
transport is replaced with explicit 79/100 and 15/100 protocol fixtures. No
production grading fallback exists. This validates integration and failure
handling, **not real model judgment or fairness**. No real OpenAI key/model was
available; verify access, schema acceptance, project rate limits and grading
calibration using the chosen model before a live round.

PostgreSQL deployment and its version-2 migration were not rerun: the Docker
daemon was unresponsive. SQLite migration/recovery checks passed, and Compose
configuration could be checked without the daemon. A rehearsal on the production
PostgreSQL host remains required. The earlier 400-session HTTP baseline does
not measure OpenAI capacity or the new completion burst.

One new public-contract test initially expected an `amount` field of type
`long`; the actual problem declares `int`. Correcting that test expectation
produced 42 passing grader checks, followed by the complete passing run above.
Initial browser failures were test locator ambiguity after adding nested
problem context, an exact accessible-label match including a field hint, a
stale fixture contract, and a test starting before API readiness. These were
corrected before the passing run. C: exhausted its free space during checks;
temporary files were redirected to D: without deleting user data.

To reproduce, build the frontend and start the isolated test server in a
separate terminal:

```powershell
.\.venv\Scripts\python.exe tests/written_browser_server.py
```

Wait for `http://127.0.0.1:8092/api/ready`. Then run:

```powershell
$env:WALKWEL_E2E_BASE_URL = 'http://127.0.0.1:8092'
$env:WALKWEL_E2E_ADMIN_USERNAME = 'written-qa-admin'
$env:WALKWEL_E2E_ADMIN_PASSWORD = 'written-browser-test-only-2026'
$env:WALKWEL_E2E_WRITTEN = 'true'
$env:WALKWEL_E2E_SCREENSHOT_DIR = 'D:/codzo/data/written-qa/screenshots'
Set-Location frontend
npm.cmd test:e2e
```

These are test-only credentials for a loopback server with an isolated database;
never configure them on the normal deployment. The written browser spec skips
unless explicitly enabled, because its provider-observation endpoint exists
only in the test harness. A running sandbox is necessary for its code regression
steps. Set `WALKWEL_E2E_CHROME` when using an installed Chrome/Edge instead of
Playwright Chromium. Stop the disposable server after verification.

## Rounds, aptitude and secure window — 21 October 2026

This release adds the aptitude & reasoning round, multi-round timing, the ready
page, the secure window, live monitoring, resume requests and written-grading
hardening. See [rounds and proctoring](rounds-and-proctoring.md).

- **337 pytest checks passed** (full suite, 6 min 20 s), including 19 multi-round
  cases: question bank validation (corrupt or truncated figures rejected), CSV/JSON
  import, configuration rules, paper privacy and shuffling, round gating and
  transitions, the overall time cap, server-side scoring with negative marking and
  audited key corrections, grace windows and their expiry, the background
  supervisor, violation limits, single sessions, resume, monitoring, messages,
  snapshots, termination, Safe Exam Browser key checks, the classic flow and early
  written grading.
- **Four browser workflows passed** in two consecutive full runs (5.2 and 4.5 minutes) on the final build: the
  real-compiler administrator/candidate workflow and the written workflow, both
  updated for the five-step wizard and the ready page; mobile enrollment; and the
  new `e2e/rounds.spec.js`. The rounds workflow covers start gating until the
  camera and consents are ready, a paper carrying no answer key or explanation,
  coding problems hidden until their round, mouse and keyboard answering, the
  full-screen exit countdown and restore, round submission with late answers
  rejected (409), the round transition, the coding round, the live monitor
  timeline, finishing, a resume request approved from the monitor, the paused
  round on the ready page, and the aptitude report. Browser error arrays were
  empty. The candidate's webcam is a painted canvas stream injected before the
  page loads, so the application's own `getUserMedia` path runs unchanged. The
  spec also stops that camera on purpose: on the ready page (the page names the
  problem and Start waits) and mid-round (a countdown, then restore).

- **Visual audit**: 173 checks across 46 candidate and administrator screens at
  1440–360 px found no horizontal overflow and no clipped action labels. The only
  console error was the expected 401 from the audit's wrong-password sign-in.

Two intermittent failures during verification were traced to the test machine,
not the application. Chrome's built-in synthetic camera
(`--use-fake-device-for-media-stream`) died in 1 of 6 bare launches of a
standalone script, after which Chrome reported no camera at all; the rounds spec
therefore uses the canvas camera above. One written-spec request failed with
`ECONNRESET` because the test harness kept Uvicorn's 5-second keep-alive default
while production runs with 60 seconds; both harnesses now match production. The
same investigation added a clear message when a real camera stops on the ready
page, instead of silently showing the enable button again.

Problems found and fixed during verification: the camera preview covered the
palette legend and coding-rail identity (now docked in each layout), question
palette rings were clipped by their scroller, a header style collided with an
existing admin class name, several narrow-width headers and the monitor toolbar
overflowed, the laptop-width report table needed a sideways scroll, editing a
classic assessment would have enabled the strict secure-window defaults, and an
unguarded attempt lost its heartbeat after a reload.

Not verified here: a real Safe Exam Browser client, the version 3 migration on the
production PostgreSQL host, and model grading quality (the browser harness replaces
only the OpenAI transport; the evidence-matching fix itself was checked against the
real provider during diagnosis). Rehearse a full drive on the production host with
the real model before a live round.

The harness above also serves these checks (`CODZO_MEDIA_DIR` keeps snapshots in
its artifacts folder, and written grading waits for the attempt to end so the
written spec can count provider calls). Run all specs with the same environment
variables; `e2e/rounds.spec.js` needs no extra setup.

## LAN capture readiness — 21 October 2026

The HTTP LAN failure was reproduced in Chrome at a documentation-only IP origin:
`window.isSecureContext` is false and `navigator.mediaDevices` is undefined.
Loopback has the browser's secure-context exception. The isolated correction
adds shared capture guards, an explicit HTTPS explanation on the ready page,
and disables unavailable capture actions. It changes no assessment policy,
server enforcement, database or compiler behavior. Actual LAN capture still
requires HTTPS with a certificate trusted by the client computers.

The production frontend build passed. **Seven targeted browser checks passed
in 17 seconds** in `frontend/e2e/capture-environment.spec.js`: genuine insecure
HTTP origin behavior; required capture remaining blocked; no-capture policies
remaining usable; the existing loopback camera and entire-screen capture path;
each missing API independently; and both shared methods returning explicit
errors without dereferencing missing APIs. The capture success checks use canvas
streams, not physical hardware or an actual desktop chooser. Desktop 1440 px and
mobile 390 px layouts passed overflow checks. Two screenshots are retained under
`frontend/test-results`.

This suite fulfils real built frontend assets and API fixtures through Playwright
routes; it requires no application server, credentials, camera, assessment records
or database. After `npm.cmd run build`, run from `frontend`:

```powershell
npx.cmd playwright test e2e/capture-environment.spec.js --reporter=list
```

Set `WALKWEL_E2E_CHROME` if using an installed Chrome/Edge executable. TLS
certificates and LAN HTTPS hosting were not configured or changed by this fix.

## Camera rule and bulk camera allowances — 23 October 2026

Changes covered: the camera as an explicit per-assessment choice (*Not included*, *When
available*, *Required*), a camera rule that can be relaxed after publishing (stricter only
before anyone starts), ready pages reporting a required camera that cannot work, and the
live monitor's **Camera access** dialog for allowing many candidates at once (everyone
waiting, or pasted roll numbers, including ones that have not joined). See
[rounds and proctoring](rounds-and-proctoring.md#cameras).

- **Backend: 325 passed** (the 20 `sandbox` tests were skipped because go-judge was not
  running). Two new tests cover the rule change (stricter before the first start, relax
  any time, open camera countdowns closed, *Not included* for running and new candidates,
  archived and unknown assessments refused) and the bulk allowances (ready-page reports
  recorded once and cleared by a working camera, monitor counts, allowing everyone
  waiting, roll numbers allowed now or on joining, duplicates, withdrawal, the camera
  report removed at start, and refusal when no camera is required).
- **Browser: 19 of 19 passed in one run (5.0 minutes).** `capture-environment.spec.js`
  gained two required-camera checks: a computer with no camera reports itself, shows
  *Waiting for the placement team* and starts once allowed (picked up by the page's own
  refresh); a listed camera is tried first and a blocked one is reported with its reason.
  The plain-HTTP required-camera check now expects that report (and still no Start).
  `platform.spec.js` and `written.spec.js` choose *Not included* instead of unticking the
  former checkbox. As on 22 October, the compiler step ran against the judge double;
  re-run both specs against go-judge before a drive.
- **Visual audit: 205 checks across 58 screens, 0 failures**, plus a dedicated pass over
  the camera bar, every tab of Camera access and the editor's camera choice at 1440–360
  px. Screenshot review found and fixed three problems the automated checks missed: the
  *Best for lab desktops* tag and its card text ran past the card (no break between the
  label and the tag), the dialog's three tabs needed a sideways scroll at 360 px (the
  phone tab rule outranked the dialog's), and the middle tab label was shortened to fit.

Not verified here: physical webcams on lab computers, many simultaneous ready-page reports
against PostgreSQL, and the real compiler for these flows.

## Cameras, latest-only submissions, coding tour, snapshot clean-up — 22 October 2026

Changes covered: a camera setting of *when available* (and a per-candidate waiver
when it is required), only the latest submission of a problem counting (earlier
submissions are removed), per-problem latest-solution reports with re-runs of
failed code evaluations, the coding-round tour and submission confirmations, and
deleting finished candidates' snapshots one by one or in bulk. See
[rounds and proctoring](rounds-and-proctoring.md) and
[written solutions](written-solutions.md).

- **Backend: 323 passed** (the 20 `sandbox` tests were deselected because go-judge
  was not running). New tests cover the camera-when-available start rules and
  heartbeats, the administrator waiver (including closing a running camera
  countdown), latest-only scoring with replaced submissions and runs removed,
  administrator re-runs of failed code (one and per assessment), and snapshot
  deletion (finished only, files and monitor links removed, audited). Six existing
  written-answer tests asserted the previous rule (superseded revisions kept, best
  code score counted) and were updated to the new one.
- **Browser: 17 of 17 passed in one run (3.5 minutes).** New `e2e/coding-guide.spec.js`
  serves the built app with API fixtures (no server) and checks the nine tour steps,
  their highlights, the replay from Help, the phone layout and every submission
  confirmation. `capture-environment.spec.js` gained four camera-when-available
  checks (a failed camera, no HTTPS, a working camera, a waived candidate), and
  `rounds.spec.js` now skips the tour, finds the waiver control and deletes a
  finished candidate's snapshots. Docker was not running, so the compiler step of
  `platform.spec.js` and `written.spec.js` ran against the isolated QA server with a
  deterministic judge double (`data/ui-rich-theme/qa_server_judge_double.py`: every
  evaluation is accepted). Re-run both specs against go-judge before a drive.
- **Visual audit: 205 checks across 58 screens** at 1440–360 px found no overflow and
  no clipped labels or headings; the only console error was the expected 401 from
  the wrong-password sign-in. Screenshot review (not the automated checks) found and
  fixed two problems: the camera choice's radio buttons were stretched by the base
  input rule, and a third header button squeezed the live monitor title at 1024 px.
  The audit's multi-round candidate now uses the painted camera, because Chrome's
  synthetic device stopped mid-run twice and read as "camera stopped".

Not verified here: physical webcams and operating-system camera or screen-recording
prompts on lab computers, the real compiler for these flows, and PostgreSQL.

## Both answers evaluated, one set per question — 10 December 2026

Changes covered: each problem's latest code and latest written approach are both
evaluated and the problem counts the higher; the results download gains a **Written
approach marks** column; a banner on the coding screen says candidates can submit
code, a written approach, or both, until they press **Got it**; and in the assessment builder each
coding problem and per-set aptitude question belongs to one set (the server refuses
overlaps on save and publish). See [written solutions](written-solutions.md) and
[rounds and proctoring](rounds-and-proctoring.md).

- **Backend: 556 passed, 21 skipped** (the `sandbox` tests; go-judge was not running).
  New `tests/test_both_answers.py` (9 tests): code only, written only, both and neither
  with exact marks and the results columns; either order with one grading per written
  approach; pending, failed and retried code; review and retry of a written approach
  after later code; a replaced written grade discarded; the deploy safety net; attempts
  saved before the change scoring the same; the upgrade of an existing database; and
  the same number of SQL statements for the reports and downloads with 1 or 7 students.
  New `tests/test_set_exclusive.py` (6 tests): overlaps refused with the item and the
  sets named, a shared aptitude list or a switched-off round not checked, saving and
  publishing a draft saved before the rule, and published assessments left alone.
- **PostgreSQL (5442): 123 tests** across the new files and the written, export, question
  time, invitation and reopen copies. One question-times test failed once while the
  browser suite ran alongside; it passed alone and in three further runs of its file.
- **Browser: every changed spec passes.** `coding-guide.spec.js` (5): the new wording
  and toasts, the banner (pulse every 1.6 s, Got it, remembered after a reload, fits
  1440, 1366 and 390 px), reduced motion and a code-only assessment. New
  `set-exclusive.spec.js`: hidden items and the note across three sets, items freed by
  unticking, no *Copy to all sets*, and an old overlapping draft (shown by rewriting the
  draft in the browser) with its badges, warnings and the server's refusal.
  `written.spec.js` (on the written-grading server, 8095): code and a written approach for
  one problem, both kept, one grading, 70 of 70 counted, the two-row card, review, and
  the results columns 70 / 56 / 70. `platform.spec.js`, `written-pace.spec.js` and
  `snapshot-compaction.spec.js` pass; the last two need the 8095 server's hooks. In the
  full run on 8094, `platform.spec.js` timed out under load and passed alone.
- **Not caused by this change:** the camera-allowance check in
  `capture-environment.spec.js` and the audit's resume step wait 20–30 seconds for the
  candidate page to refresh, which now happens every 60 seconds (commit 60032df).
- **Visual audit: 111 checks across 34 candidate and monitor screens, 0 failures**, plus
  screenshot review of the banner (1440, 1366, 1024, 820, 390), the builder pickers and
  the two-row card. Review found and fixed two problems: the banner's star and button on
  a phone, and the review form's button clipped at 375 px inside the card's new rows.

Not verified here: go-judge for these flows, a real OpenAI grader, and a deploy with
old and new containers running together (the safety net is covered by a test).

## Onboarding, and code saved but never submitted — 31 December 2026

Changes covered: the **Onboarding** section for HR and the private joining page for
selected candidates (see [onboarding](onboarding.md)); and the candidate card and
Invigilation PDF now show code or a written approach that was saved but never submitted,
without marks.

- **Onboarding backend: 93 tests** in `tests/test_onboarding.py`, on SQLite and (all but
  the 59 shared rule examples, which need no database) on PostgreSQL 16. They cover who can
  open a link, the sign-in code and its limits, every answer rule, documents checked by
  content and stored encrypted, submit, corrections, questions, everything HR can change,
  downloads, and deletion.
- **Microsoft 365:** the application's own mail code sends every kind of onboarding email to
  a stand-in for Microsoft's sign-in and send addresses. The tests check what arrives, and
  what HR sees when Microsoft asks to slow down or refuses.
- **Other backend tests: 607 passed, 21 skipped** (the `sandbox` tests; go-judge was not
  running). `tests/test_saved_work.py`: 7, also on PostgreSQL.
- **As the pipeline runs it:** the whole backend suite also passes on Python 3.12 with the
  newest package versions `requirements.txt` allows (FastAPI 0.170, SQLAlchemy 2.1,
  Starlette 1.11). Two of the new tests did not at first, and were corrected.
- **Unit tests: 70 passed.** `onboardingRules.test.js` judges the same examples as the
  server (`tests/onboarding_rules.json`).
- **Browser: `onboarding.spec.js` (4 journeys) passes:** HR selects and sends; HR changes
  the form, emails, ending page, company brief and options; only the invited person gets
  in; a joiner fills in the whole form, submits, reads the brief and asks, then HR answers,
  asks for a change, approves, downloads and deletes. Screens were reviewed at 1440 and
  390 px.
- **Found while testing and fixed:** a spreadsheet or ZIP download failed when someone was
  deleted at the same moment. Downloads now read first, note the download in a short step
  of their own, and leave out anyone deleted meanwhile.
- **Browser regression: every other spec passes** except the known camera-allowance check
  in `capture-environment.spec.js` (see 10 December). With two or three suites at once,
  `platform`, `rounds`, `question-times` and `snapshot-compaction` each timed out once and
  passed alone. In one such run a deleted person was still listed after 15 seconds.
- **Likely cause of the timeouts:** a loaded machine and slow writes to the SQLite test
  database, not the application. A watcher on the server caught a request waiting inside
  SQLite's commit for 2.7 seconds, and *Publish* took 14.5 seconds in a loaded run. The
  live server uses PostgreSQL. The list now drops a deleted person as soon as the server
  confirms, and the spec checks the server's reply.

Not verified here: delivery through a real mail provider (the tests use a local SMTP
server and a stand-in for Microsoft 365), and the live server's own settings.

## Joining day on the ending page — 31 December 2026

Changes covered: the page candidates see after submitting now has the company brief and the
joining day as two separate sections. The brief opens in full screen when clicked, and links
to walkweltech.com. The joining day, stop by stop, is always open on the page. HR can change
both and see the whole page as candidates do (see [onboarding](onboarding.md)). The form and
the page now also cope with replies that a weak connection loses.

- **Onboarding backend: 96 tests** in `tests/test_onboarding.py`, on SQLite and (all but the
  59 shared rule examples) on PostgreSQL 16. The 3 new ones cover the joining day candidates
  receive and when it starts in India time, what HR can save for it, and the website link,
  which must be an ordinary web page.
- **The whole backend suite as the pipeline runs it** (Python 3.12, newest package versions
  `requirements.txt` allows, without the `sandbox` tests): 703 passed.
- **Unit tests: 84 passed.** New: `joiningDay.test.js`, `onboardingPreview.test.js` and
  `onboardingClient.test.js`.
- **Browser: `onboarding.spec.js` (6 journeys) passes.** Two are new. In one, HR plans the day
  and a joiner finds it on the ending page, walks through it with the buttons, the arrow keys,
  a tap and *Play*, opens the brief and its website link, and asks a question. The website
  isn't told the page's address, which is the candidate's private link. In the other, the
  replies to a save, an upload, the submission and the brief never reach the page.
- **Browser regression:** `platform`, `invitations`, `email-settings`, `contact-and-delete`,
  `invigilation-pdf`, `results-export` and `saved-work` pass.
- **Screens** were reviewed from 320 to 1920 px wide, on a phone held sideways, in HR's
  previews, and printed. Also checked: one stop and twelve, a day without a date, the joining
  day itself (now, next, over), reduced motion, touch, and the keyboard alone.
- **Found while testing and fixed: lost replies.** This was in the version before too. When
  the server had done its part but its reply got lost, a save was taken for a change "in
  another tab" and saving stopped; an uploaded document was reported as failed and could not
  be sent again; and a reply cut off halfway could take the whole page down. The same save
  sent again is now recognized, the page asks which documents have arrived, and half a reply
  counts as none. Six simulated candidates typed for half a minute while about half of their
  saves were lost, cut off or answered with an error: every answer was kept, with no false
  alarm.
- **Found while testing and fixed: a page that never rested.** Small animations kept a slow
  phone's processor (this computer, slowed down four times) 40 to 75 % busy with the page
  standing still. They now stop when they are off screen or after a while: 3 to 8 % then.
- **Smaller fixes, also in the version before:** the buttons of an opened part in the Company
  brief editor had their icons upside down; a part of the brief several screens tall stayed
  blank; on phones, the icon buttons in the page's header had no name for screen readers; and
  a very long word pushed the ending page sideways.
- **While an update goes live,** the page and the server can be a version apart for a moment.
  Checked both ways: a newer admin page says that Onboarding is being updated and carries on
  after *Try again*, a newer candidate page works with the older server, and a company brief
  saved from an admin tab opened before the update keeps the website link.
- **For the next tester:** headless Chrome draws without a graphics card here, so more than
  two or three at once starve the computer. Page loads then time out although the server is
  fine: a computation of 73 ms took up to 5.7 seconds at the same moments.

Not verified here: the live server's own settings, and delivery through a real mail provider.
