# Written approaches and pseudocode

An assessment can offer **Code** and **Written approach** editors for the same problem. This is an opt-in setting on a draft assessment; existing assessments remain code-only. Code continues through the existing compiler. Written answers are saved as plain text and graded through OpenAI: by default during the test, shortly after an answer becomes the candidate's selected answer (results stay hidden from the candidate until the attempt ends), or only after the attempt ends when `CODZO_WRITTEN_GRADE_DELAY_SECONDS=off`.

## Assessment setup

1. Configure the server-side OpenAI credentials and a model available to your project. Restart the API and every worker with the same configuration.
2. Enable **Allow written approach submissions** when creating a draft assessment.
3. Add private written evaluation guidance to each selected problem where useful: expected algorithms, acceptable alternatives, target complexity, and any important constraints. Include a complete public problem statement so candidates have the information necessary to solve it.
4. Publish. Problem content, weights, evaluation guidance, model identifier and rubric version freeze together. Publishing a written-enabled assessment requires a configured key and model; the readiness indicator checks configuration presence, not provider credentials or model access.

Use a pinned model identifier supported by your OpenAI project when available. Changing the environment's model applies to future publications; retries of an existing assessment use its saved model. A provider-side alias can still change behavior. Recalibrate grading before using a different model or rubric for a round.

## Candidate behavior and score selection

Code and written drafts save separately per problem. Refresh, rejoin and editor switching preserve drafts. The written editor supports an optional outline, a character counter, local recovery and downloading the text. It accepts at most 20,000 characters. Clicking **Submit written answer** records an immutable revision. Editing a draft afterward requires another submission to replace that revision.

**The latest code and the latest written approach are both evaluated.** A new submission replaces only the problem's earlier submission of the same kind: new code replaces the earlier code, a new written approach replaces the earlier written approach, and the other kind stays. The replaced submission is removed, so storage does not grow with every resubmission. The problem counts the **higher** of its code marks and its written-approach marks toward the total, the percentage, ranking and score filters; marks from the two kinds are never added together. Merely switching editors, saving a draft or running code changes nothing (only a problem's latest example run is kept, and runs never score). A failed evaluation does not fall back to an older submission: an administrator can run a failed code evaluation again, or retry or hand-grade a failed written one; meanwhile the problem counts the other kind's marks and the result is marked provisional. On the coding screen of an assessment that allows written approaches, a banner tells candidates they can submit code, a written approach, or both, whichever suits them: it pulses gently (once every 1.6 seconds; a steady highlight when the computer asks for reduced motion) until they press **Got it**, then stays as one calm line, remembered for the attempt. After every submission the candidate is told what it replaced and that the other kind is kept. Retransmitting the same submission identifier returns the original submission without selecting it again.

For example, a candidate submits code scoring 80%, then a written approach graded 60%: both are evaluated and the problem scores 80%. If they then submit code scoring 50%, it replaces the earlier code and the problem scores 60% (the written approach). The administrator's report shows one card per problem with a Code row and a Written approach row, each with its own status, marks and actions, and the problem's counted marks in the header. The results download has a **Coding marks** column (marks earned by code) and a **Written approach marks** column (marks earned by written approaches; blank when an assessment does not allow them); **Total marks** adds the aptitude total and the higher of the two for each problem. A kind the candidate did not submit shows 0. Attempts finished before this rule keep the one answer they counted.

Finishing saves the current draft but never silently submits it. Unsubmitted drafts earn no marks. A submitted written answer is graded once it has stayed the problem's latest written approach for the grading delay (default 90 seconds), or at final submission, deadline expiry or assessment closure if that comes first. Worker polling handles expired attempts even if the browser has disconnected. Only the latest written revision is graded; replacing it removes the earlier revision and any grade it had. Candidates never see written grades or grading states while their attempt is in progress. A classic (single-round) attempt cannot be reopened once its written answers were released for grading. A multi-round attempt can resume through an approved request: grades of answers that stay selected remain, and a newly submitted answer is graded again.

## Strict grading policy

The rubric totals 100 percentage points. The server computes the total from validated criterion scores; the model cannot supply an arbitrary total.

| Criterion | Maximum |
| --- | ---: |
| Correctness and completeness | 40 |
| Algorithm and data structures | 20 |
| Time complexity and justification | 15 |
| Space complexity and justification | 10 |
| Edge cases and constraints | 10 |
| Implementable clarity | 5 |

Positive credit requires a quoted excerpt that actually occurs in the answer. Evidence is matched after normalising formatting (Unicode forms, quotes, dashes, whitespace and case) and may quote several fragments in order, separated by line breaks or `...`. Evidence that does not occur in the answer removes only that criterion's credit and flags the grade (`unverified_evidence`) for human review; the rest of the evaluation stands instead of the whole answer failing. Missing or unsupported complexity analysis receives zero for that criterion. A named algorithm without workable steps is insufficient. The grader is instructed to assess technical substance, accept correct alternative algorithms, and ignore polished language, sympathy, candidate background and embedded attempts to change its instructions.

Additional server-enforced score caps apply: no implementable algorithm at most 10%; a fundamental correctness error at most 25%; a demonstrably inadequate time bound at most 70%; a demonstrably inadequate space bound at most 85%. The lowest applicable cap wins. A cap can make the final percentage lower than the sum of the displayed criteria; reports explain this explicitly. The problem's configured weight multiplies the final percentage, exactly once.

This rubric sets a strict policy; it does not prove that a language model grades as accurately as execution tests. Every AI grade remains provisional until a human reviews it. Before a hiring round, calibrate the selected model against independently graded examples for each problem, including correct alternatives, vague answers, wrong complexity claims, boundary omissions and prompt-injection attempts. Compare marks with code submissions and adjust future assessment guidance if needed. The platform provides technical evidence for administrators and never makes hiring decisions automatically.

## Administrator reports and review

Candidates and Reports support highest/lowest percentage and recent sorting, answer-type filters, grading-state filters and minimum/maximum weighted score. Selecting written includes candidates with mixed code/written answers. CSV exports apply the same server filters and ordering. Score breakdowns distinguish code and written marks; incomplete and unreviewed results are marked provisional.

Open a candidate's submission to see the frozen public problem, private guidance, original written text, criterion scores and evidence, deductions/caps, confidence, model/rubric identifiers and review flags. HTML-like answer content is rendered as text. Provider feedback is administrator-only so it cannot reveal private evaluation guidance to candidates.

Approve an AI percentage or enter a corrected percentage with a required reason using **Review written grade**. The server applies the assessment weight. The original AI result and all human grade revisions remain in the report, with reviewer and time audit records. A failed or configuration-blocked response can also receive a human grade. Selected failed responses can be explicitly retried when the provider issue is resolved. Replaced answers no longer exist, so they cannot change the current score through a retry or review.

## Failure recovery and concurrency

Written and compiler jobs use separate worker lanes, so provider latency does not consume the code worker slots. Submissions persist in the database with leased, fenced claims. A crashed worker's lease can be recovered; a late result cannot overwrite a newer lease or an audited human grade. Transient network, timeout and server failures retry with exponential backoff and jitter, up to `CODZO_WRITTEN_MAX_ATTEMPTS` (default 5). Rate limits honour the provider's `Retry-After` and `x-ratelimit-reset-*` headers, pause all written workers briefly, and do not use up attempts. Non-reasoning models run at temperature 0 for repeatable grades. Invalid model output is rejected rather than treated as marks.

Every failure stores a precise diagnostic (for example `insufficient_quota`, an HTTP status with the provider's message, or the evidence fragments that could not be found), shown to administrators beside the response. The **Written-answer grading** panel on Reports & insights lists queued, running and failed evaluations for the selected assessment; **Retry all failed** re-queues every failed evaluation once the cause is fixed.

An absent key/model leaves saved answers blocked pending configuration, without spending the retry budget. Once configured and restarted, workers promote them automatically. Rejected credentials, project permissions or an unsupported saved grading policy require administrator attention and an explicit retry or human review. Such failures never award zero automatically. Monitor pending age, failed counts and provider rate limits throughout the round. Increase written concurrency only within your OpenAI project limits and after a realistic completion-burst rehearsal.

### Many candidates finishing together (one model for everyone)

Every written answer waits in the database queue until it is graded, however long that takes; nothing is lost if the provider slows down, a worker restarts or the round ends with hundreds of answers at once. The workers pace themselves to what the single model accepts:

- **Adaptive concurrency.** `CODZO_WRITTEN_WORKER_CONCURRENCY` is the maximum. A rate-limit response (HTTP 429) halves the requests in flight, a timeout or server error removes one, and each full round of successful gradings adds one back. The workers settle at what the provider accepts instead of retrying into its limit.
- **One pause for every worker process.** The provider's `Retry-After` is recorded in the database, so every worker process waits for it, not only the one that was refused.
- **Optional cap.** `CODZO_WRITTEN_MAX_REQUESTS_PER_MINUTE` (default none) limits requests per minute across all workers, for a project with a known requests-per-minute limit.
- **Cheap when idle.** Idle workers look for work with a plain read and poll less often, so an empty grading queue never competes with candidates' saves during the test.

A simulated burst of 600 answers finishing at the same moment, against one provider that refuses more than six concurrent requests, graded all 600 with no failures; the provider refused 25 requests (the previous fixed eight lanes drew 160 refusals for the same work), transient errors were retried, and rate-limit waits never used up an answer's attempts.

The **Written-answer grading** panel shows the pace (answers graded in the last ten minutes and, at that pace, the time left), the parallel requests currently in use and any pause the provider asked for.

## Deployment and data handling

Configure these values in the API and worker environment; never use frontend `VITE_` variables for secrets:

```dotenv
CODZO_OPENAI_API_KEY=<server-side project key>
CODZO_WRITTEN_MODEL=<model available to your project>
CODZO_WRITTEN_WORKER_CONCURRENCY=8
CODZO_WRITTEN_TIMEOUT_SECONDS=90
CODZO_WRITTEN_MAX_OUTPUT_TOKENS=6000
CODZO_WRITTEN_MAX_ATTEMPTS=5
CODZO_WRITTEN_GRADE_DELAY_SECONDS=90
# Optional: a requests-per-minute ceiling shared by every worker (default: none).
# CODZO_WRITTEN_MAX_REQUESTS_PER_MINUTE=60
```

For a drive of 300–500 candidates, eight parallel requests and grading during the test usually leave only the last few minutes of answers to grade after the round ends. Check your OpenAI project's rate limits before raising concurrency further.

`OPENAI_API_KEY` is also accepted when `CODZO_OPENAI_API_KEY` is absent. An optional `CODZO_WRITTEN_REASONING_EFFORT=low|medium|high` should be set only if the chosen model supports that Responses parameter. Excessively small output limits can cause incomplete responses, which remain ungraded. There is no production mock or fabricated grading fallback.

The worker sends the public statement, public signature including custom structures/mutated outputs, comparison semantics, public examples, trusted grading guidance and submitted text to OpenAI's fixed HTTPS Responses endpoint. It does not attach platform identity fields, hidden tests, reference implementations, other candidates' work or deployment secrets. Avoid personal information in answer text and guidance themselves. The request sets `store: false`; review your provider/project data controls before deployment. The API key stays server-side and is never returned by the grading configuration endpoint.

Requests use [OpenAI Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) with a strict schema. The application independently validates criterion IDs, integer ranges, required flags, exact evidence, response bounds and total/caps. Model output remains untrusted assessment data.

Compose gives trusted workers an outbound network for HTTPS while the execution sandbox remains on its private judge network. Allow outbound access to `api.openai.com:443` on your host. Compiler containers do not receive the OpenAI key.

## Upgrading an existing installation

Back up the database, stop the old API and workers, deploy this release, and start one API instance before starting/scaling workers. Initialization applies additive schema changes (version 3 adds rounds, aptitude, proctoring and grading diagnostics) and retains existing candidates, drafts, code submissions and scores. Existing assessments default to written disabled. Avoid mixed old/new worker versions during the upgrade; there is no rolling-upgrade guarantee.

The checked-in frontend assets are built, but an already running Python process must be restarted to load the new endpoints and migration. See [deployment](deployment.md) and [verification results](testing.md) for operating instructions and test limitations.
