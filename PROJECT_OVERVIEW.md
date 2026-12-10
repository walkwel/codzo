# Technical Assessment Platform

## Project overview

Walkwel Assess is a configurable platform for creating and running structured technical assessments online. Teams prepare an assessment, participants complete timed tests in a browser, and administrators evaluate results from one workspace. The platform is designed for a range of technical evaluation needs, including hiring, skills screening, internal assessments and training cohorts; it is not limited to college placement tests.

An assessment can be a coding test or combine multiple rounds, such as aptitude and reasoning questions followed by coding problems. Organizers control the content, timing, scoring, candidate instructions and session settings for each assessment.

## What the platform provides

- **Assessment authoring:** Create and schedule assessments, organize questions into balanced sets, assign marks, and reuse or edit content in a coding test library and an aptitude and technical question bank. Administrators can also preview and import problem packs.
- **Candidate test experience:** Participants join with an assessment access code, receive their assigned questions, and work in a timed browser session. Progress and code drafts are saved so a refresh or reconnect does not discard work.
- **Coding assessments:** Candidates solve programming problems in C, C++, Java or Python using a browser-based Monaco editor. They can run visible examples while working and submit solutions for evaluation against hidden tests.
- **Written reasoning:** When enabled, a coding problem can accept a written algorithm or pseudocode response as an alternative to code. Optional AI-assisted grading uses a defined rubric and remains available for administrator review.
- **Session oversight:** Administrators can monitor candidate progress, review submitted code and results, and configure secure-window controls such as fullscreen, focus monitoring, camera or screen capture, and Safe Exam Browser support. These controls provide session signals and review evidence; they do not guarantee that browser-based tests cannot be bypassed.
- **Scoring and reporting:** The platform calculates scores from configured question weights and evaluation results; each problem's latest code and latest written approach are both evaluated, and the problem counts the higher of the two. Administrators can inspect submissions and review status, audit or adjust written grades, and export assessment reports as CSV: a results sheet (marks per part, with code and written-approach marks in their own columns, average time per aptitude and technical question, coding time, IP address) and a detailed file. The candidate's browser times each aptitude question (on screen, away from the test, visits) on requests it already sends; the aptitude review compares each time with everyone's median and flags fast or away-then-correct answers for review.

## How an assessment works

1. **Prepare:** An administrator creates an assessment, selects or authors questions, configures rounds, durations, sets, marks and instructions, then publishes it.
2. **Take the test:** Participants join and are assigned a set. They answer objective questions, write and run code, or submit a written approach where those options are enabled. Timers and assessment state are managed by the platform.
3. **Evaluate:** Objective answers are scored by the application. Code is compiled and run in an isolated judge against the problem's test cases. Written answers can be graded with the configured rubric and reviewed by an administrator.
4. **Review:** Administrators monitor progress, inspect submissions and verdicts, review scores and written-grade evidence, and export results for follow-up decisions.

## How the platform is put together

The React web application provides separate candidate and administrator workspaces. A FastAPI service manages assessments, access, timers, saved work, submissions and reports. PostgreSQL stores assessment data and durable evaluation jobs; background workers process those jobs, while the existing compiler judge runs submitted programs in isolated go-judge sandboxes. SQLite is available for local development. Persistent records let candidate sessions and queued work recover after a page refresh or service restart.

## In short

Walkwel Assess brings assessment setup, timed candidate sessions, code execution, scoring, monitoring and result review together in one configurable technical testing platform.
