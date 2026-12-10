# Walkwel Technology assessment platform

## Scope and execution boundary

The existing compiler is the execution core. `Judge` generates language-specific drivers, compiles once, runs each test in a fresh go-judge sandbox, and produces verdicts, timings and a test pass percentage. Its C, C++, Java and Python toolchains, signature/type system, comparison logic and sandbox limits remain the source of truth. The platform adds identity, assessment orchestration, durable work, scoring, reporting and a browser interface around that core.

The public product is a React application with two authenticated workspaces: a candidate assessment desk and an administrator operating center. Monaco provides language-aware editing, keyboard shortcuts and autosaved drafts. Browser suggestions are editor features; they are not a language server or an AI coding assistant.

## Architecture and data ownership

```mermaid
flowchart LR
    C[Candidate browser] -->|HTTPS, same-origin session| A[FastAPI API + built React app]
    D[Administrator browser] -->|HTTPS, same-origin session| A
    A --> P[(PostgreSQL: attempts, assignments, drafts, jobs, reports)]
    W[Judge workers] -->|claim durable jobs| P
    W --> J[Existing Judge]
    J --> S[Private go-judge sandbox]
    A --> B[Validated problem bank]
    W --> B
```

SQLite supports a local single-process demonstration. PostgreSQL is the intended multi-worker deployment. The database owns enrollment identity, sessions, immutable set assignment, deadlines, submitted code and evaluation state. Refreshing a tab or restarting the web process cannot reset a timer, reroll a set or lose an accepted queue item.

Each candidate belongs to an assessment and receives one set. The candidate supplies a roll/admission identifier, name, course, phone number, email address and the assessment access code. Enrollment credentials identify the assessment; they do not prove that the person owns a roll number. For a real campus round, distribute access details privately, verify the roster on site and keep candidate session cookies private. Existing registrations cannot be taken over using only their public roll number.

Administrators bootstrap through deployment secrets, sign in with a hashed password, and use a separate administrator session. Cookies are HttpOnly and SameSite; production uses Secure cookies behind HTTPS. Mutation routes require same-origin requests. Hidden tests, reference solutions, administrator exports and other candidates' records are never candidate API fields.

## End-to-end workflow

1. The administrator imports or authors validated problems, including function signature, statements, examples and hidden tests. A JSON import preview/schema makes bulk test creation reviewable; importing does not automatically trust generated expected outputs.
2. The administrator creates a draft assessment, its duration, access code, course instructions and A/B/C sets, then selects problems and positive problem weights. The assessment becomes available only when each usable set has problems and consistent weights.
3. Opening enrollment freezes the live assessment structure. Random allocation happens on the server once per enrollment; balancing uses existing counts. A unique database constraint prevents concurrent duplicate identifiers from becoming separate attempts.
4. Starting an attempt records a server deadline. Candidate pages use server time to display the countdown. Drafts are saved by attempt, problem and language. Refresh/rejoin restores the same assignment, timer and drafts.
5. Run checks visible examples only. Submit creates a durable job against the allocated problem, copies the source into the job, and returns immediately. A worker claims the job and calls the existing compiler. The candidate polls for completion. A repeated request identifier returns the original submission.
6. Problem marks are the configured weight multiplied by the higher of the scores of the problem's **latest code** and **latest written approach**; a new submission replaces and removes only the earlier one of the same kind. Written revisions are assessed during or after the attempt. Switching editors, drafts and example runs never change the selected mode or earn marks. See [written solutions](written-solutions.md) for the strict rubric and audited human review. Pending accepted jobs may finish after an attempt is closed, but new answers cannot be accepted after the server deadline or final submission.
7. Ending an assessment is idempotent, blocks further code changes/submissions, and preserves previously accepted queue work. The administrator sees allocation, completion, code, verdicts and weighted marks and can export a CSV report.

## Feature and edge-case checklist

| Area | Required behavior and checks |
| --- | --- |
| Identity | Trim and normalize identifiers; reject empty/oversized fields; unique enrollment per assessment; avoid identifier enumeration and candidate-session takeover; admin and candidate permissions stay separate. |
| Scheduling | Reject invalid durations and missing sets; use UTC server times; reject submissions strictly after the deadline; expired attempts remain readable; refreshing or changing the client clock does not extend a session. |
| Allocation | Assign a nonempty valid set once; concurrent enrollments cannot duplicate attempts; preserve the set through reconnect; forbid live edits that could change another candidate's assigned content. |
| Drafts | Save separately per language/problem; never overwrite submitted source; show save failures and permit retries; switching questions/languages preserves work; reject edits for unassigned questions and closed attempts. |
| Jobs | Validate language, source size and membership before enqueue; reject duplicate in-flight requests or use request identifiers; apply bounded pending work; persist status; reclaim abandoned worker claims; avoid double counting scores when a job is retried. |
| Evaluation | Score only submit jobs; count each problem's latest submission; include all configured tests in the denominator; keep compile/runtime diagnostics useful; never reveal hidden inputs, outputs or reference code. Distinguish infrastructure failures from incorrect candidate code. |
| Imports | JSON schema/type validation, safe identifiers and paths, bounded payloads/tests, supported signature/language checks, unique test names and positive weights. Reject the complete transaction on errors; never partially install malformed content. Validate generated expectations against an independently reviewed reference solution. |
| Reports | Scores come from server data; pending jobs remain visible; stable tie ordering; retain submitted source; escape spreadsheet formulas in CSV; show assessment/set identity and completion state. |
| UI recovery | Keyboard-accessible dialogs and controls, small-screen layouts, empty/loading/error states, clear irreversible finish action, polling backoff and reconnect messages. Network failures must not appear as accepted saves or submissions. |
| Integrity | Record focus/visibility events as review signals, with bounded frequency and clear disclosure. They are not proof of misconduct; browser scripts cannot guarantee proctoring or prevent external assistance. |
| Operations | Health probes, durable volumes, no public sandbox port, secret configuration, backups plus restoration rehearsal, real compiler smoke tests, workload-specific capacity measurements and log retention. |

## Capacity: 300–400 connected candidates

Presence and judging are different workloads. Four hundred open editors can mostly serve cached assets, small draft saves and status requests. Four hundred simultaneous compiles/tests require compute capacity and a queue. A candidate's slow code can consume the full CPU and wall-time limit for every hidden test, so reference-solution timings do not establish production capacity.

Use PostgreSQL and separate API and worker processes. Set sandbox parallelism at or below available dedicated physical cores, account for Java/compiler peak memory, and limit API admission and pending work. More API processes do not add judging capacity. More workers against one sandbox do not add CPU capacity. Add independent sandbox hosts and route each worker's complete submission to its configured sandbox when measured demand requires it.

Measure enrollment latency, autosave latency, submission acceptance latency, queue wait, evaluation wall time, error rate and maximum queue depth. `scripts/load_test.py` provides an explicit opt-in load harness against an authorized deployment. A rehearsal needs the expected language mix, real hidden cases, worst-case TLE programs, synchronized arrivals and final-minute submissions. It must distinguish HTTP workload results from actual completed judged submissions. No claim of 400-candidate readiness is valid until that rehearsal passes on the target hardware.

## Delivery sequence and acceptance

1. Inspect and preserve compiler behavior; record this architecture and threat/edge-case checklist.
2. Build persistent enrollment, authentication, assessments, allocation, deadlines, drafts, durable jobs and reports; add transactional and authorization tests with a deterministic judge double.
3. Add safe problem/test JSON import and validation plus authoring guidance.
4. Build the Walkwel UI, Monaco desk, administrator workflows, report views and recovery states.
5. Package the production frontend with API/worker/PostgreSQL/sandbox services. Document local startup, production secrets, backups and deployment limits.
6. Run compiler unit tests, platform integration tests, frontend build, browser workflow checks and real sandbox submission checks where the environment permits. Record failures and any unverified infrastructure checks explicitly.

Tests reduce risk; they do not establish that a substantial application is free of all bugs. Production release requires a target-environment deployment rehearsal, TLS configuration, reviewed problem content and verified restore procedures.
