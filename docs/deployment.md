# Running Walkwel Assess

Read [the platform plan](platform-plan.md) for the architecture, enrollment assumptions and release checklist. The existing compiler is retained; this deployment adds a database, website/API and durable judge workers.

## Local development

Python 3.10+ and Node 24 are required. On Windows use `npm.cmd` if PowerShell blocks `npm.ps1`.

After installing the requirements below, Windows users can run `powershell -ExecutionPolicy Bypass -File scripts/start-local.ps1`. The helper builds the frontend, asks privately for an initial administrator password and serves the app at `http://127.0.0.1:8078`. Use `-SkipBuild` after an unchanged successful build or `-Port 8077` to select another free port. The default avoids replacing an existing compiler playground on port 8077. Existing administrator passwords are retained in the database.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install pytest
Set-Location frontend
npm.cmd ci
npm.cmd run build
Set-Location ..
```

Set an initial administrator password, then start the API. The password must contain at least 12 characters; do not put it in source control or paste it into shared terminal logs.

```powershell
$env:CODZO_ADMIN_USERNAME = 'admin'
$env:CODZO_ADMIN_PASSWORD = Read-Host 'Initial administrator password'
$env:CODZO_DATABASE_URL = 'sqlite:///./data/walkwel.db'
$env:CODZO_COOKIE_SECURE = 'false'
.\.venv\Scripts\python.exe -m uvicorn codzo.api:app --host 127.0.0.1 --port 8077 --timeout-keep-alive 60
```

The built application is at `http://127.0.0.1:8077`; administrator sign-in is available from its header. SQLite and an embedded worker make local development convenient. They are not the 400-candidate deployment. The API can serve enrollment, authoring and reports while go-judge is unavailable, but code evaluation requires a reachable sandbox. `/api/ready` checks database readiness; `/api/health` checks the compiler service. When candidates see *The execution service is temporarily unavailable* after **Run** or **Submit**, the sandbox is unreachable (for example, Docker Desktop is stopped): their code is saved, but nothing is compiled. Start the sandbox, confirm `/api/health` answers `ok`, then re-run the failed evaluations from the administrator's code-evaluation queue.

For frontend hot reload, run `npm.cmd run dev` from `frontend` and use the Vite URL. Its `/api` proxy targets port 8077. Leave `CODZO_PUBLIC_ORIGIN` unset locally so same-origin requests work through either host.

## Docker Compose

Docker Desktop on Windows or Docker Engine on a Linux host must be running. The sandbox needs privileged execution to create its namespaces and cgroups.

1. Ensure the existing `common-postgres` container is running and its database and login are provisioned.
2. Copy `.env.example` to `.env`, set `CODZO_DATABASE_URL_DOCKER` to the PostgreSQL URL using host `common-postgres`, and generate unique values for `CODZO_ADMIN_PASSWORD` and `CODZO_SANDBOX_TOKEN`. URL-encode credentials if they contain reserved URL characters. The administrator account is created on first initialization; later changing the bootstrap environment is not a password reset.
3. Set `CODZO_PUBLIC_ORIGIN` to the exact browser origin, including scheme and port. The sample uses `http://localhost:8077`; use that address consistently. `CODZO_API_PORT` is the published frontend port (the variable name is retained for compatibility); changing it also requires updating the origin.
4. Start and inspect services:

```sh
sh scripts/deploy-compose.sh
docker compose ps
docker compose logs --tail 100 api worker
```

To run the non-sandbox tests without installing Python on the host, use the test image:

```powershell
docker compose --profile test run --build --rm test
```

Compose builds separate backend, frontend and test images from `docker/backend.Dockerfile`, `docker/frontend.Dockerfile` and `docker/test.Dockerfile`. All services join `codzo-net`; the API and worker also connect to the separately managed PostgreSQL container over `common-backend`. The sandbox additionally joins the internal `judge` network, and the worker joins `grading` for outbound HTTPS. The worker and frontend wait for the API health check. Proctoring snapshots (administrator-only JPEGs) persist in `platform-media` mounted at `/app/data/media`. The API has no host port; the frontend binds host loopback only. Put an HTTPS reverse proxy on that host for external access. Monaco and other frontend assets are served from the frontend image by default; the optional host Nginx configuration below serves `/assets/` directly from the host. There is no public editor CDN. Because the privileged sandbox shares `codzo-net`, treat containers on that network as trusted and never publish sandbox port 5050.

### Host Nginx

For deployments using the host Nginx configuration in [`docker/host-nginx.conf`](../docker/host-nginx.conf), install it as `/etc/nginx/conf.d/talent-frontend.conf`. The deployment script copies the frontend image's built `/assets/` directory to `codzo/static/app/assets` after bringing up the frontend; this matches the config's host `root`. The frontend image also generates `.gz` sidecars for text assets, which `gzip_static` serves when the client accepts gzip. If the repository is checked out somewhere other than `/var/www/gitlab/walkwel/walkwel-codzo`, update the `root` in the host config to match.

Raise host Nginx connection limits in `/etc/nginx/nginx.conf` (not in the `conf.d` vhost). `worker_rlimit_nofile` must be at the top level, outside both `events {}` and `http {}`; `worker_connections` belongs inside the existing `events {}` block. For example:

```nginx
worker_processes auto;
worker_rlimit_nofile 16384;

events {
    worker_connections 4096;
}

http {
    # Keep the existing http configuration here.
}
```

Merge those directives into the existing file; do not replace its `http` settings or add a second `events` block. Ensure the Nginx service's OS file-descriptor limit is at least 16384, then validate with `nginx -t` and reload Nginx.

### PostgreSQL in Docker

The PostgreSQL service is managed separately from this Compose project. `scripts/deploy-compose.sh` creates the user-defined `common-backend` network if needed, connects the existing `common-postgres` container to it, and starts Compose; the API and worker are attached to the same network by `docker-compose.yml`. Docker resolves `common-postgres` to that container. Set `CODZO_DATABASE_URL_DOCKER` in `.env` to the correct account and database, for example `postgresql+psycopg://postgres:<password>@common-postgres:5432/codzo`. Do not use `127.0.0.1`: inside the API container that points back to the API itself.

```sh
sh scripts/deploy-compose.sh
```

Keep the frontend bound to loopback and point the host HTTPS reverse proxy at `127.0.0.1:8077`. Set `CODZO_PUBLIC_ORIGIN` to the public HTTPS origin and `CODZO_COOKIE_SECURE=true`.

The API defaults to four Uvicorn processes. The worker service runs four evaluation jobs concurrently, with sandbox parallelism six, and the sandbox is capped at 3.5 CPUs and 2 GiB of memory to leave host capacity for the API. These are deployment starting points, not guarantees; rehearse the real compiler/language mix and lower `CODZO_API_WORKERS`, `CODZO_WORKER_CONCURRENCY`, `CODZO_SANDBOX_PARALLELISM` or `CODZO_SANDBOX_CPUS` if the host becomes saturated.

```powershell
docker compose up -d --scale worker=2
```

`CODZO_API_WORKERS` defaults to `4`, `CODZO_WORKER_CONCURRENCY` to `4`, `CODZO_SANDBOX_PARALLELISM` to `6`, and `CODZO_SANDBOX_CPUS` to `3.5`; Compose caps sandbox memory at 2 GiB. Scaling to two worker containers gives eight concurrent jobs, all still sharing the same sandbox capacity. Independent judge hosts require one configured sandbox endpoint per worker deployment. Keep API/DB resources separate from untrusted code execution on production infrastructure.

Four API processes can each use up to 24 PostgreSQL connections; the worker process can use another 24. Budget at least 120 connections plus other database clients. The per-student rate limiter is process-local, so its aggregate limit can be up to four times looser with four API processes. The frontend checks attempt status every 60 seconds, sends secure-window heartbeats every 30 seconds, and autosaves drafts after 12 seconds without typing. The Nginx frontend compresses text assets, caches `/assets/` files for one day, and leaves `index.html` revalidatable.

The PostgreSQL container is external to this Compose project; do not add a second database service here. Update the Compose configuration owned by the database deployment to allow the required connections and memory, for example:

```yaml
command: ["postgres", "-c", "max_connections=200", "-c", "shared_buffers=256MB"]
```

Merge those options with any existing database command, confirm the host has enough memory, and restart PostgreSQL during a maintenance window. Four API pools plus the worker can reach roughly 120 connections before other clients.

## Production configuration and operating procedure

Use dedicated Linux judge machines, HTTPS and `CODZO_COOKIE_SECURE=true`. Set `CODZO_PUBLIC_ORIGIN` to the public HTTPS origin; never allow arbitrary origins with credentials. The host Nginx config overwrites `X-Forwarded-For` with the actual client address before proxying; the frontend container passes that sanitized value through to Uvicorn. Uvicorn trusts forwarded headers only from peers on loopback and private networks (`CODZO_FORWARDED_ALLOW_IPS`; default `127.0.0.1,::1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7`) and takes the last address a trusted proxy added, so an `X-Forwarded-For` value sent by a student cannot replace their real address when a tunnel or proxy appends to the header. That address is what the platform records (the sign-in, Start and secure-window addresses in the candidate report and both downloads) and what the per-address rate limits use. Set `CODZO_FORWARDED_ALLOW_IPS='*'` to trust every peer, as earlier releases did. Every container on the API's Docker networks is still trusted; the API shares networks with the privileged sandbox and worker, so do not attach untrusted containers to them or publish port 8000.

Use PostgreSQL, separate web and worker processes, persistent disks and monitored free space. Schema versions 2 and 3 are additive migrations (written submissions; rounds, aptitude, proctoring and grading diagnostics); back up and stop all old API/worker processes before deploying them. Existing assessments remain code-only. There is no rolling-upgrade guarantee; subsequent incompatible changes require a reviewed migration and backup.

Proctored rounds need HTTPS: browsers allow the camera, screen capture and the Keyboard Lock API (which keeps Escape inside the secure window) only on secure origins. Plain HTTP works only on `localhost`, so a campus deployment reached over a LAN address must still use HTTPS. Keep the worker service running throughout a drive; besides evaluation it runs the attempt supervisor that enforces secure-window countdowns, violation limits and lost connections. Allow request bodies of at least 8 MB on the aptitude import endpoints; all other requests stay under 1 MB. Snapshot storage grows with candidates × duration ÷ snapshot interval (each image is at most 250 KB), so size the media volume; background compression (below) reduces it. During or after a drive, delete finished candidates' snapshots from the live monitor (one candidate from their Snapshots tab, or everyone finished at once with **Clean up snapshots**), and delete an assessment's snapshots when your retention period ends. The camera is **Optional** by default: candidates may start without one. With **Required**, an administrator can let candidates continue without one from the live monitor, one at a time or in bulk.

### Background snapshot compression

Every 15 minutes the API process starts a separate, low-priority process (`python -m codzo.platform.media_compaction`; below-normal priority on Windows, `nice` 10 on Linux) that re-encodes the snapshots stored since its last run: camera and identity photos at JPEG quality 55, screen captures scaled to at most 1024 px wide (still legible). On real snapshots this saves about 15–25% of a camera photo and 30–40% of a screen capture. It runs where the snapshots are stored, so it needs the media volume (in Compose: the `api` service); several API processes coordinate through the database so only one runs it at a time. It needs Pillow, which `requirements.txt` installs.

It is built never to disturb a live test or damage a snapshot:

- An original is replaced only by a smaller image that was fully written, decoded and verified, atomically, and only while its database row is still unprocessed, so deleting snapshots at the same moment always wins and leaves no stray file. Undecodable files are never touched. Each re-encoded file carries a JPEG comment marker, so an interrupted run never re-encodes a file twice.
- Before starting, and between small batches, it checks the server's CPU, memory and database response time. If the server is busy it stops at once; the next run starts only when the server is quiet again (set `CODZO_MEDIA_COMPACTION_HALT_ON_LOAD=1` to halt it for good on load instead).
- Any error — an exception, a run exceeding its time limit, an unsupported server (no Pillow, an unreadable media folder), a failed verification — stops the run and **halts** compression: no further runs until an administrator presses **Resume compression** in the live monitor's **Clean up snapshots**, which shows the reason, the space saved and how many snapshots are waiting. **Pause** and **Run now** are there too. The child's last log is kept in `<media>/.compaction/last-run.log`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `CODZO_MEDIA_COMPACTION` | `on` | `off` disables background compression on this server. |
| `CODZO_MEDIA_COMPACTION_INTERVAL_MINUTES` | `15` | Time between runs. |
| `CODZO_MEDIA_COMPACTION_MAX_RUN_MINUTES` | `10` | A run stops after this; the process is stopped (and compression halted) one minute later if it has not. |
| `CODZO_MEDIA_COMPACTION_MAX_CPU` / `_MAX_MEMORY` | `75` / `92` | Percent of CPU and memory in use above which a run does not start or stops. |
| `CODZO_MEDIA_COMPACTION_HALT_ON_LOAD` | off | Treat a busy server like an error (halt until resumed) instead of trying again later. |
| `CODZO_MEDIA_COMPACTION_QUALITY` | `55` | JPEG quality of re-encoded snapshots (30–90). |
| `CODZO_MEDIA_COMPACTION_SCREEN_WIDTH` | `1024` | Maximum width of re-encoded screen captures. |
| `CODZO_MEDIA_COMPACTION_MIN_AGE_SECONDS` | `120` | Only snapshots older than this are processed (the live monitor's latest photo stays untouched). |
| `CODZO_MEDIA_COMPACTION_START_DELAY_SECONDS` | `120` | Wait after the server starts before the first check. |

For LAN camera/screen checks, `http://192.168.x.x:8078` is not a secure context:
browsers hide `navigator.mediaDevices`, so allowing camera permissions cannot
enable capture there. `http://localhost` and `http://127.0.0.1` are trusted
exceptions on the computer opening the browser; those addresses refer to each
student's own computer, not the assessment server. Serve the existing application
through HTTPS with a certificate trusted by every candidate computer and valid
for the hostname or IP in the assessment link. Use that exact HTTPS origin for
`CODZO_PUBLIC_ORIGIN` and secure cookies for the HTTPS deployment. The setting
accepts several comma-separated origins when the same server is reached two ways,
for example an HTTPS tunnel for candidates plus `http://127.0.0.1:8078` for the
administrator on the server itself; every origin listed is trusted. This transport
requirement is independent of SQLite/PostgreSQL or the compiler container. The
readiness page now explains the HTTPS requirement and leaves unavailable capture
controls disabled, while assessments without capture requirements can still
proceed. See [browser secure-context requirements](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).

Written/pseudocode answers are optional. Set `CODZO_OPENAI_API_KEY` and `CODZO_WRITTEN_MODEL` in API and worker environments, restart both, then enable the option on a draft assessment. Worker outbound HTTPS is required; the sandbox stays private. See [written solutions](written-solutions.md) for the rubric, human review, failure recovery, upgrade steps and provider calibration.

Tune worker concurrency, sandbox parallelism and per-process run concurrency separately. Keep sandbox parallelism within physical core and memory capacity, disable swap for real rounds, and test Java/compiler peaks. A failed infrastructure job is visible in the report and must not be mistaken for a candidate's wrong answer. Watch queue age, queue depth, failed jobs, CPU pressure, database connection counts and API errors during the round.

Do a campus rehearsal using the real problem bank and language mix before a hiring round. Test browser refresh, expired sessions, unexpected disconnects, final-minute submissions, a restarted worker, and a full database restore. Review source/imported expected outputs independently. An admission identifier plus assessment access code is an enrollment flow; it is not institutional identity verification. Validate candidates against your roster and share enrollment/rejoin credentials privately.

### Invite-only assessments and invitation emails

When publishing an assessment, choose who can join: **Anyone with the code** (as before) or **Invite only**. An invite-only assessment needs an invitation list, uploaded as a CSV with the columns Name, Roll No, Email and Course (Excel: File → Save As → CSV UTF-8; the parser also reads ANSI and UTF-16 files, `;`/tab separators and title rows above the header). Every row is checked in a preview before anything is saved: invalid or doubled emails, an email listed twice with different details, roll numbers Excel turned into `2.1E+11`, and extra columns are shown per line, and rows with problems can be skipped. The list can be replaced or added to later, and edited one student at a time, from **Invitations** on the assessment card.

Email is the key. On an invite-only assessment a new attempt needs an email on the list (compared without case or spaces), and each email starts one attempt; a student who returns with the same roll number continues as before. Anyone else sees "use the email address your invitation was sent to" under the email field. Switching an assessment back to **Anyone with the code** takes effect immediately.

Invitation emails are queued in the database and sent by the **worker** service, at the pace set on the Email settings page (shared by every worker) and spread evenly (at 30 a minute, 5 every 10 seconds), so 250 students take about 9 minutes. Each email is filled in when it is queued, so later edits to the message apply only to emails sent after them. A temporary failure is retried up to 6 times (after 30 s, 1, 2, 5 and 10 minutes); an address the mail server rejects is marked **Failed** with the reason, and **Retry failed** sends those again. A rate limit or quota pauses sending until it clears. Wrong credentials, a sender the account may not send as, or a missing permission **halt** sending for everyone until the email settings are fixed and saved (saving changed settings clears the halt) or an administrator presses **Try again**. Queued emails survive restarts. The panel shows each student's email status and whether they have joined; **Send a test** sends the current message to any address.

#### Email settings (admin panel)

The placement team sets up email in the admin workspace under **Email settings**; nothing about the sending service is kept in `.env`. Saved settings apply to the next email (the worker reads them before each batch), so no restart is needed.

- **Sending service**: Off, SMTP or Microsoft 365. Off stops all emails; invitation lists and the join check still work.
- **Sender**: display name (default `Talent by Walkwel`), sender address (a mailbox the account may send as), an optional reply-to address, and **emails a minute** (1–600; Microsoft 365 allows 30 a minute per mailbox).
- **SMTP**: server name, port, security (STARTTLS on 587, SSL/TLS on 465, or none for a relay on your own network), username and password (both, or neither for a relay without sign-in). Quick fills set the server for Microsoft 365, Google Workspace and Brevo, with what each sign-in needs.
- **Microsoft 365**: Directory (tenant) ID, Application (client) ID and client secret of an app registration (below).

Every setting is checked when saving, with the reason beside it. **Test connection** signs in with the settings on the form (saved or not) and sends nothing; **Send a test email** sends a short message with the saved settings through the worker and shows whether the mail service accepted it. The status card shows whether sending is ready, paused or stopped, and whether the worker's email sender is running.

Passwords and client secrets are write-only: after saving, the page shows only that one is saved; leaving the box empty keeps it, and typing replaces it. They are encrypted in the database with `CODZO_SECRET_KEY` (Fernet: AES with an HMAC check), so a database backup alone does not reveal them. Set the key once per server in `.env` (the API and worker both read it) to a long random value:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Keep the key with the server's other secrets. Without it, the page says passwords are stored unencrypted; after setting it, save the email settings once to encrypt them. If the key is lost or changed, the saved password can no longer be read: the page asks for it again. To change the key, set `CODZO_SECRET_KEY=new-key,old-key`, save the email settings once (every save encrypts with the first key), then remove the old key. **If you use Onboarding, keep the old key in the list**: candidates' answers and documents stay encrypted with the key they were saved with (see [Onboarding](onboarding.md#for-whoever-runs-the-server)). Each save is written to the audit log as `mail.settings`, naming the settings that changed (never a password); two administrators editing at once cannot overwrite each other (the second save is refused with a prompt to reload).

Two email-related settings stay in `.env`, since they belong to the server rather than the mail service:

| Variable | Default | Meaning |
| --- | --- | --- |
| `CODZO_SECRET_KEY` | empty (secrets stored unencrypted) | Encrypts the saved email password or client secret (above), and all onboarding answers and documents. Onboarding does not start without it. |
| `CODZO_INVITE_LINK_BASE` | first `https://` origin in `CODZO_PUBLIC_ORIGIN` | The link in emails is `<base>/?code=CODE`, which opens the join page with the code filled in. |
| `CODZO_MAIL_TIMEZONE` | `Asia/Kolkata` | Time zone of the opening/closing times in emails (an IANA name, or an offset such as `+05:30`). |

**Microsoft 365** sends through Microsoft Graph with an app registration (no user password is stored). Microsoft is retiring password (basic) authentication for SMTP AUTH in Exchange Online, so choose **Microsoft 365** rather than SMTP with `smtp.office365.com` for a Microsoft 365 mailbox.

1. In the Microsoft Entra admin center, open **App registrations → New registration** (single tenant). Copy the **Directory (tenant) ID** and **Application (client) ID** into the Email settings page.
2. Under **Certificates & secrets**, add a client secret and copy its **Value** into **Client secret**. Note when it expires and replace it before then; an expired secret halts sending with a sign-in error until the new one is saved.
3. Under **API permissions**, add **Microsoft Graph → Application permissions → Mail.Send**, then **Grant admin consent**.
4. Limit the app to the sending mailbox (Exchange Online RBAC for Applications, or an application access policy). Without this, Mail.Send lets the app send as any mailbox in the tenant.
5. Set the sender address to that mailbox (a user or shared mailbox). Exchange Online accepts about 30 messages a minute and 10,000 recipients a day per mailbox, so keep **emails a minute** at 30.

**SMTP** works with any provider that offers it (Google Workspace with an app password: `smtp.gmail.com`, port 587; Brevo with an SMTP key: `smtp-relay.brevo.com`, port 587; a college relay; Amazon SES; Zoho). Check the provider's daily sending limit against the batch size (Brevo's free plan, for example, sends 300 emails a day).

Deliverability: the sender's domain should publish SPF and DKIM (and ideally DMARC) records that cover the provider, or invitations may land in spam. Send a test to a Gmail and an Outlook address before the first batch, and ask students to check their spam folder. The worker needs outbound access to the mail server (port 587/465, or HTTPS for Microsoft Graph); in Compose it is on the `grading` network, which has it.

## Backups and restoration

Back up the separately managed PostgreSQL database, the problem bank and the `platform-media` volume (snapshots and onboarding documents) together before and after each assessment. Reports contain personal information (including each candidate's phone number and email address) and candidate source code; restrict backup access and establish your retention policy. When the retention period ends, an administrator can delete an assessment from **Assessments** (the trash icon on its card). This permanently removes the assessment with its candidates, answers, submissions, scores, session events and stored snapshots, and writes an `assessment.delete` entry to the audit log (the title and counts only). It is refused while a candidate is still taking the assessment: close it first, which ends their attempts. Export the CSV report beforehand if the results must be kept.

Example for a PostgreSQL container named `common-postgres` and database/user `codzo`/`postgres`: write the binary archive inside the container, then copy it out. Adapt names to your database configuration.

```powershell
New-Item -ItemType Directory -Path backups -Force
docker exec common-postgres pg_dump -U postgres -d codzo -Fc -f /tmp/codzo.dump
docker cp common-postgres:/tmp/codzo.dump backups/codzo.dump
```

Rehearse restoration into a **separate empty database** while workers are stopped; verify attempt counts, reports and a resumed candidate before using the restored service. Do not run destructive restore flags against a live assessment database. Preserve the `problems` directory and application release with the dump. The PostgreSQL container and its volume are managed by its owning deployment; back them up there as well.

## Verification and capacity measurements

```powershell
.\.venv\Scripts\python.exe -m pytest -m 'not sandbox' -q
Set-Location frontend
npm.cmd run build
npm.cmd test:e2e
Set-Location ..
```

Platform integration tests use a deterministic fake judge to validate authentication, isolation, deadlines, job persistence and scoring independently of compiler availability. They do **not** replace sandbox end-to-end checks. Existing real compiler tests use the `sandbox` pytest marker and a reachable go-judge URL; the production Compose sandbox is deliberately private. You can run compiler self-tests inside the API container:

```powershell
docker compose exec api python -m codzo selftest
```

Run the load harness only against your authorized deployment, using a dedicated rehearsal assessment whose enrollment capacity permits the test. See `python scripts/load_test.py --help`. The harness creates real candidate enrollments and, if explicitly enabled, real queued judge jobs. It reports HTTP latencies separately from completed evaluation latency. Increasing HTTP concurrency is not evidence of enough CPU to judge 400 synchronized final submissions.

Primary references for the queue/deployment behavior: [PostgreSQL row locking and queue consumers](https://www.postgresql.org/docs/18/sql-select.html), [Compose health-dependent startup](https://docs.docker.com/compose/how-tos/startup-order/) and [internal networks](https://docs.docker.com/reference/compose-file/networks/).
