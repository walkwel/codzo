# Rounds, aptitude tests, lockdown and proctoring

This document records how multi-round assessments, the aptitude & reasoning round, the
secure (locked) test window, live monitoring, resume requests and the written-grading
pipeline work, and which threats each control does and does not address.

## Assessment structure

An assessment has an **overall duration** and up to two ordered **rounds**:

1. **Aptitude & reasoning** – multiple-choice questions, four options, exactly one correct.
2. **Coding (DSA)** – the existing compiler-backed problems, with optional written approaches.

Either round can be used alone, or both together. Each enabled round has its own duration.
A round's deadline is `min(round start + round duration, overall deadline)`. Unused time in
one round is not carried into the next, and the overall deadline is never exceeded.

Candidates are still allocated one balanced, random set (Set A, B, C, ...). A set contains
its coding problems and its aptitude questions. The aptitude round can instead use **the
same questions for every set**. In both cases every candidate receives their own order of
questions, and (unless a question pins its option order, e.g. "All of the above") their own
order of options. Option identifiers are opaque per-candidate keys, so "the answer is B" is
meaningless to another candidate.

Assessments created through the public API without the new fields keep the original
behaviour (coding only, timer starts at join, no lockdown). The admin interface creates new
assessments with the ready page and secure-window defaults. Assessments published before
this release keep their original flow.

Editing a classic (pre-rounds) assessment in the wizard keeps it classic: its secure-window
settings start switched off, and saving does not add rounds. It becomes a multi-round
assessment only when the administrator turns on the aptitude round or any secure-window
protection; the wizard says so on the Rounds and Ready page steps. Candidates who already
joined keep the flow they started with.

Question figures (PNG, JPEG, WebP or GIF, up to 450 KB) are checked structurally on upload:
signature, PNG chunk checksums and end markers. A truncated or corrupt image is rejected with
a clear message instead of appearing blank to candidates; the candidate page also shows a
notice if a figure ever fails to load. Through the API, `same_for_all_sets` defaults to
`false` (per-set questions); the wizard defaults it to `true`.

Within one assessment, each coding problem, and each aptitude question of a set's own list,
belongs to one set only (a shared aptitude list for every set is the exception). In the
wizard, what one set holds is hidden from the other sets' pickers, with a note such as
"50 questions used in Set A are hidden"; unticking an item makes it available to the other
sets at once. A draft saved before this rule that still shares an item shows **Also in
Set B** on it and a warning, and the server refuses to save or publish it until each item
is in one set. Published assessments cannot change, so running and finished drives are
untouched.

## Candidate flow

1. **Join** with the access code, name, roll number, course, phone number and email
   address (all required; the PIN is optional). The phone and email are validated, stored
   with the candidate, shown to administrators in the candidate list, the candidate report
   and the live monitor, searchable there, and exported as `phone` and `email` columns of the
   CSV report. A candidate whose attempt began before these were collected supplies them the
   next time they sign in; details already on file are never overwritten. The form checks
   every field before sending and says under each one exactly what to change (for example
   "This has only 5 digits. Enter your full mobile number (10 digits)…"); the server gives
   the same messages. Two messages point at the deployment rather than the candidate:
   *"The assessment server has not been updated for this sign-in form…"* means the browser
   has the new page but the API is an older build (rebuild and restart the API; with Compose,
   `docker compose up -d --build api worker frontend`), and *"This page was opened from an
   address the assessment server does not accept…"* means the page was opened through an
   address other than `CODZO_PUBLIC_ORIGIN`. Joining
   allocates the set but does not start any timer.
2. **Ready page** – admin-managed instructions, the allocated set, the rounds with their
   durations, do's and don'ts, a system check (browser, fullscreen, keyboard lock, single
   display, camera and screen share when required) and explicit consent. **Start** begins
   the overall timer and the first round, then enters the secure window. If the camera
   stops or cannot start, the page says why (blocked by the site or by the operating
   system, missing, or in use by another app). With a required camera, Start waits until it
   is back on; with an *optional* camera (the default), Start never waits for it, see
   [Cameras](#cameras).
3. **Round 1 – aptitude**: question palette (answered / marked for review / not answered /
   not visited) with filters, section tabs, one selection per question, change or clear at
   any time, no correctness feedback. Keyboard: `1`–`4` choose, `←`/`→` move, `M` marks for
   review. Figures open full size. Answers save immediately (offline answers queue on the
   device and sync). On desktop widths the header with both timers and the palette stay
   fixed while only the question scrolls. The candidate's own camera preview sits in the
   palette (or as a small header chip on narrow screens) and can be hidden; hiding it never
   stops the camera. *Submit round* (or time up) ends it permanently.
4. **Transition** – a short screen introduces the coding round. It starts on click, or
   automatically after 60 seconds.
5. **Round 2 – coding**: the existing desk, now with its own round timer. A short guided
   tour opens as the round starts (once per attempt; *Skip tour*, or replay it from Help):
   reading the problem, writing code in any offered language, **Run code** (examples only,
   never scored), **Submit solution** (all tests; the latest code replaces the earlier
   code), the results console and, when written answers are allowed, the written approach
   and **Submit written answer**. Every submission is confirmed with a notice of what it
   replaced. When written answers are allowed, the latest code and the latest written
   approach are both evaluated, and a banner above the desk says candidates can submit
   code, a written approach, or both, until the candidate presses **Got it**.
6. **Finish** – ends the assessment; the candidate can request to continue if it was
   finished by mistake.

## Secure window (lockdown)

A web page cannot lock the operating system. The platform therefore combines four layers:

| Layer | What it does |
| --- | --- |
| Prevent | JavaScript fullscreen plus the Keyboard Lock API on Chrome/Edge (Escape and other system keys go to the page; leaving requires holding Escape for 2 seconds). Copy, cut, paste from outside the test, right-click, print, view-source and developer-tool shortcuts are blocked. |
| Detect | Leaving fullscreen, hidden tab, window blur (switching app/monitor), a second display, screen share or camera stopping, going offline, a second tab or device, devtools shortcuts. |
| Enforce (server) | A lock-breaking event opens a **grace window** (default 15 s). If the window is not restored before it closes, the server auto-submits the attempt. Each break counts as a violation; exceeding the limit (default 3) auto-submits immediately. A missing heartbeat for the reconnect allowance (default 3 minutes) auto-submits as a lost connection. Enforcement runs on every candidate request and in a background sweeper, so a modified browser cannot avoid it by not reporting. |
| Evidence | Webcam and screen snapshots, identity photo at start, a full event timeline, watermarks with the candidate's roll number. |

**Candidates see their own count.** While the secure window is on, a **Violations** chip in
both round headers and on the break between rounds shows the violations used so far against
the limit (for example `2 / 3`). It is neutral at zero, amber once the candidate has used some,
and rose at the limit, when the next break submits the test; its tooltip spells that out. The
count is the server's own, updated by every heartbeat and every signal it answers, and it keeps
running across rounds. An administrator's "reset violations" on a reopened attempt reaches the
candidate's screen with the next heartbeat. With no limit set the chip shows the plain count;
with the secure window off there is no chip.

**Limits stated plainly:** browser JavaScript cannot stop a phone, a second person, an
overlay app that hides itself from screen capture, a virtual machine, or a determined user
editing the page with tools opened before the test. Snapshots and the event timeline
provide evidence for human review; signals are not proof of misconduct on their own.
For an operating-system level lock, require **Safe Exam Browser** (optional setting): the
server then verifies SEB's Config Key hash on every candidate request.

Accidental endings (power failure, crash, auto-submit) are handled by **resume requests**:
the candidate requests to continue from the completion page (one pending request, at most
three); an administrator approves (optionally adding minutes) and the candidate returns to the
ready page, which shows the paused round and the exact time left, re-runs the checks and
consents, and continues the same round with the same answers. Administrators see such
candidates as **Ready to resume** and the round as **paused** until they press Resume.

When an assessment uses no full-screen lock and no camera or screen capture, there is no
gesture to wait for: after a page reload the secure session (heartbeats, clipboard rules,
messages, single-tab check) reconnects automatically.

## Cameras

Each assessment chooses whether it uses a camera at all, and how strictly (wizard step
**Secure window**, setting **Camera**). The camera is **optional by default**: nobody
needs one to start. Making it strict is the administrator's explicit choice (**Required**).
Many lab desktops have no webcam, and some cameras are present but will not start.

| Camera | Candidates who turn the camera on | Candidates who do not (or cannot) |
| --- | --- | --- |
| **Not included** | No camera check and no photos. | Start normally. |
| **Optional** (the default, also for API-created assessments that do not set it) | Used with consent to photos: identity photo, periodic snapshots, live view. A camera turned on by mistake can be turned off again on the ready page. | Start without it: nothing to confirm or toggle. The start is recorded for administrators (`camera_unavailable`, *info*, with the reason when the browser knows one) and the live monitor shows a **No camera** badge. |
| **Required** (strict) | No camera, no start; a camera that stops opens the grace countdown. | Wait on the ready page until an administrator allows them (below). |

The platform never records sound: neither the camera nor screen sharing asks for the
microphone.

### Allowing candidates without a camera

With a required camera, a ready page whose camera is missing, blocked or failing tells the
server (`POST /candidate/camera-check`) and shows the candidate *Waiting for the placement
team*. The live monitor's **Camera** bar counts these candidates, their tiles show **No
camera**, and they appear under *Needs attention*. **Review and allow** opens **Camera
access**:

- **Waiting**: everyone stuck on the ready page, all selected. One action with one audited
  reason allows them all; each ready page picks it up within 15 seconds and Start opens.
- **Roll numbers**: paste roll numbers separated by commas, spaces or new lines (up to
  2,000 at a time), for example a lab row known to have no webcams. Candidates who have
  joined are allowed at once; the others are allowed the moment they join. An advance
  allowance can be withdrawn until then.
- **Allowed**: every allowance, with its reason.

One candidate at a time still works from their live view (**Actions → Continue without a
camera**). For an allowed candidate the camera becomes *optional*: used if it works,
never a countdown. An open camera countdown closes at once, and every allowance is recorded
in the candidate's timeline (`camera_exempted`) and the audit log.

### Changing the rule after publishing

Questions and marks freeze when an assessment is published, but its camera rule can still
change from **Camera access** in the live monitor. Relaxing it (Required → Optional →
Not included) is always possible and applies to everyone at once: open camera countdowns
close, and with *Not included* running tests stop taking photos and release the camera. A
stricter rule is possible only until the first candidate starts, so nobody is stopped
mid-test. Every change is audited (`assessment.camera`).

With an *optional* camera, a camera that stops mid-test is recorded (`camera_ended`,
medium) and the candidate is invited to turn it on again from the camera panel; it never
opens a countdown or auto-submits.
Screen sharing is unchanged: when required, the entire screen must be shared. If
re-entering full screen used up the click, the restore asks for one more click to open the
screen picker; when the operating system blocks screen recording, the page says where to
allow it.

## Live monitoring

The admin **Live monitor** shows every candidate of an assessment, refreshed every few
seconds: phase and round, time left, progress, secure-window state, violations, connection,
the latest webcam/screen snapshot and flags. Opening a candidate shows the event timeline,
snapshot history and actions: send a warning message, watch live (faster snapshots for that
candidate only), extend time, end the attempt, let a candidate continue without a required
camera, and approve resume requests. The **Camera** bar under the counters shows the
assessment's camera rule and who cannot start without a camera; it opens **Camera access**
(see [Cameras](#cameras)).

Snapshots are small JPEGs stored on the server (not in the database) under
`CODZO_MEDIA_DIR` and served only to administrators. They add up quickly in a large drive
(candidates × duration ÷ snapshot interval), so finished candidates' snapshots can be
deleted to free storage:

- **One candidate**: their live view, Snapshots tab, **Delete all snapshots** (confirmed).
- **In bulk**: **Clean up snapshots** at the top of the live monitor lists storage per
  candidate, preselects everyone who has finished and deletes after confirmation.

Only finished attempts qualify; candidates still working or about to resume keep their
snapshots. Reports, scores and the integrity timeline are never deleted. The files are
removed after the database change commits, so a large clean-up does not hold the database
during a live drive, and the actions are audited. The API also offers
`DELETE /api/platform/admin/assessments/{id}/media` (every snapshot of an assessment) for
your institution's retention policy.

## Scoring and reports

Aptitude answers are scored only on the server, from the answer key frozen when the
assessment is published. Negative marking is a fraction of each question's marks for a wrong
answer; unanswered questions score zero. Reports show the aptitude score (by section), the
coding score and the overall total, plus round status and secure-window exits. A disputed
question can be corrected for everyone (change the correct option, award marks to all, or
exclude it); every correction needs a reason and is audited. The CSV export includes the
round scores. A candidate's report shows the score of each round and one card per coding
problem with its latest submission (a new submission replaces and removes the earlier one of
the same kind), its state and the points it earns; when written answers are allowed, the
card has a Code row and a Written approach row and counts the higher of the two. A submission the sandbox could
not evaluate is shown as **Evaluation failed**, not as a wrong answer, and can be run again
from the card; **Reports** also lists the round's failed code evaluations and requeues them
all at once (for example after a sandbox outage).

## Written-answer grading

Written (notepad) answers are graded by the configured OpenAI model with a strict rubric.
The pipeline was hardened for 300–500 candidates:

- **Evidence matching is tolerant of formatting** (indentation, whitespace, quotes, elided
  quotes). Evidence that genuinely does not occur in the answer removes that criterion's
  credit and flags the grade for review instead of failing the whole evaluation.
- **Grading starts during the test** (after a short delay, only for the currently selected
  answer) so most results are ready when the test ends. Candidates never see written
  grades while their attempt is in progress.
- **Throughput**: configurable concurrency (default 8), exponential backoff with jitter,
  `Retry-After`/rate-limit headers respected, quota errors surfaced for administrator action.
- **Diagnostics**: the precise failure reason is stored for administrators, and failed
  evaluations can be retried in bulk per assessment.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `CODZO_MEDIA_DIR` | `./data/media` | Snapshot storage; Compose mounts the `platform-media` volume at `/app/data/media`. Back it up with the database. |
| `CODZO_WRITTEN_WORKER_CONCURRENCY` | `8` | Parallel written-grading requests (1–64). |
| `CODZO_WRITTEN_MAX_ATTEMPTS` | `5` | Retries per written answer for transient failures (rate-limit waits do not count). |
| `CODZO_WRITTEN_GRADE_DELAY_SECONDS` | `90` | Grade the selected written answer this long after selection, during the test; `off` grades after the attempt ends. |
| `CODZO_WRITTEN_TEMPERATURE` | `0` | Sampling temperature for non-reasoning models; `none` omits it. Reasoning models never receive it. |

The attempt supervisor (grace windows, violation limits, lost connections) runs inside the
evaluation worker (`python -m codzo.platform.worker`), so keep the worker service running
during live drives. Browser coverage for these flows is in `frontend/e2e/rounds.spec.js`
(see [testing.md](testing.md)).
