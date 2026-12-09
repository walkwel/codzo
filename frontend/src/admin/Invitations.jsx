// Invite-only assessments: the invitation list (CSV upload, one-by-one edits), who can
// join, and the invitation email (message editor, test emails, sending and progress).
import React, { useEffect, useMemo, useRef, useState } from "react";
import DOMPurify from "dompurify";
import {
  AlertTriangle,
  Ban,
  CheckCircle2,
  ChevronRight,
  Clock3,
  Download,
  FileSpreadsheet,
  Globe,
  LockKeyhole,
  Mail,
  Pencil,
  RefreshCw,
  RotateCcw,
  Send,
  Trash2,
  Upload,
  UserCheck,
  UserPlus,
} from "lucide-react";
import { api, date, time } from "../api";
import { SearchBox, ago, formatBytes, plural, useData } from "./common";
import { Alert, Badge, Button, Field, Loading, Modal } from "../ui";

const MAX_FILE = 2 * 1024 * 1024; // the server's limit for a list upload
const PAGE = 100; // rows shown before "Show more"
const ROWS_SHOWN = 60; // preview rows listed (problems first)
const TEMPLATE = "Name,Roll No,Email,Course\r\nAsha Verma,21CS001,asha.verma@example.com,B.Tech CSE\r\n";
const TEST_ADDRESS_KEY = "walkwel-invite-test-to";

export const EMAIL_STATUS = {
  not_sent: { label: "Not sent", tone: "gray" },
  queued: { label: "Sending", tone: "amber" },
  sent: { label: "Sent", tone: "green" },
  failed: { label: "Failed", tone: "rose" },
};
const OUTCOME = {
  new: { label: "New", tone: "green" },
  update: { label: "Details updated", tone: "blue" },
  same: { label: "Already on the list", tone: "gray" },
  skipped: { label: "Skipped", tone: "rose" },
};
const TEST_STATUS = { queued: "amber", sending: "amber", sent: "green", failed: "rose", cancelled: "gray" };
const FILTERS = [
  ["all", "All"],
  ["not_sent", "Not sent"],
  ["queued", "Sending"],
  ["sent", "Sent"],
  ["failed", "Failed"],
  ["joined", "Joined"],
  ["waiting", "Not joined"],
];

const when = (t) => (t ? `${date(t)}, ${time(t)}` : "");
const minutesLeft = (count, perMinute) => Math.max(1, Math.ceil(count / Math.max(1, perMinute)));

function downloadTemplate() {
  const url = URL.createObjectURL(new Blob([TEMPLATE], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = "invitation-list.csv";
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

// Field problems a refused form came back with ({email: "…"}), for showing beside each field.
const fieldProblems = (error) =>
  Array.isArray(error?.detail)
    ? Object.fromEntries(
        error.detail.filter((x) => x.loc?.[0] === "body" && x.loc[1]).map((x) => [x.loc[1], x.msg.replace(/^Value error, /, "")]),
      )
    : {};

// ---------------------------------------------------------------- who can join

export function AccessChoice({ value, onChange, disabled, name = "access" }) {
  const options = [
    { key: "open", icon: Globe, title: "Anyone with the code", text: "Students join with the assessment code or link." },
    { key: "invite_only", icon: LockKeyhole, title: "Invite only", text: "Only email addresses on your list can join, one attempt each." },
  ];
  return (
    <div className="access-choice" role="radiogroup" aria-label="Who can join">
      {options.map(({ key, icon: Icon, title, text }) => (
        <label key={key} className={`access-option${value === key ? " selected" : ""}`}>
          <input type="radio" name={name} value={key} checked={value === key} disabled={disabled} onChange={() => onChange(key)} />
          <span className="access-icon">
            <Icon size={18} />
          </span>
          <span>
            <b>{title}</b>
            <small>{text}</small>
          </span>
        </label>
      ))}
    </div>
  );
}

// The publish dialog's part: choose who can join, and for invite only, make sure a list is there.
export function PublishAccess({ assessmentId, access, onAccess, invited, onListSaved }) {
  const [replacing, setReplacing] = useState(false);
  return (
    <div className="publish-access">
      <h4>Who can join</h4>
      <AccessChoice value={access} onChange={onAccess} name="publish-access" />
      {access === "invite_only" &&
        (invited > 0 && !replacing ? (
          <div className="invite-ready">
            <CheckCircle2 size={20} />
            <span>
              <b>{plural(invited, "student")} on the invitation list</b>
              <small>Only these email addresses can join. Send the invitation emails after publishing.</small>
            </span>
            <Button variant="secondary" icon={Upload} onClick={() => setReplacing(true)}>
              Upload a file
            </Button>
          </div>
        ) : (
          <InviteListUpload
            assessmentId={assessmentId}
            currentSize={invited}
            onSaved={(result) => {
              setReplacing(false);
              onListSaved(result);
            }}
            onCancel={invited > 0 ? () => setReplacing(false) : undefined}
          />
        ))}
    </div>
  );
}

// ---------------------------------------------------------------- the CSV upload

export function InviteListUpload({ assessmentId, currentSize = 0, onSaved, onCancel }) {
  const [file, setFile] = useState(null), // { name, data: Blob } read once, so preview and save see the same bytes
    [mode, setMode] = useState("add"),
    [preview, setPreview] = useState(null),
    [busy, setBusy] = useState(""),
    [error, setError] = useState("");
  const picker = useRef(null);
  const request = useRef(0);
  const base = `/admin/assessments/${assessmentId}/invitations`;

  const check = async (chosen, chosenMode) => {
    const id = ++request.current;
    setBusy("preview");
    setError("");
    setPreview(null);
    try {
      const result = await api(`${base}/preview?mode=${chosenMode}`, { method: "POST", body: chosen.data });
      if (id === request.current) setPreview(result);
    } catch (e) {
      if (id === request.current) setError(e.message);
    } finally {
      if (id === request.current) setBusy("");
    }
  };
  const pick = async (event) => {
    const chosen = event.target.files?.[0];
    event.target.value = ""; // choosing the same file again (after fixing it) still loads it
    if (!chosen) return;
    request.current += 1;
    setPreview(null);
    setFile(null);
    if (!chosen.size) return setError(`“${chosen.name}” is empty.`);
    if (chosen.size > MAX_FILE)
      return setError(`“${chosen.name}” is ${formatBytes(chosen.size)}; a list can be at most 2 MB. Save it as CSV (not Excel) with only the student list.`);
    try {
      const loaded = { name: chosen.name, data: new Blob([await chosen.arrayBuffer()]) };
      setFile(loaded);
      check(loaded, mode);
    } catch {
      setError(`Couldn't read “${chosen.name}”. Close it in Excel (or any other program) and choose it again.`);
    }
  };
  const changeMode = (next) => {
    setMode(next);
    if (file) check(file, next);
  };
  const save = async () => {
    setBusy("save");
    setError("");
    try {
      const result = await api(`${base}/import?mode=${mode}&skip_invalid=${preview.invalid > 0}`, { method: "POST", body: file.data });
      request.current += 1;
      setFile(null);
      setPreview(null);
      onSaved?.(result);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  const rows = preview?.rows || [];
  const listed = useMemo(() => {
    const rank = (r) => (r.errors.length ? 0 : r.warnings.length ? 1 : 2);
    return [...rows].sort((a, b) => rank(a) - rank(b) || a.line - b.line).slice(0, ROWS_SHOWN);
  }, [rows]);
  const plan = preview?.plan;
  const blocked = Boolean(preview?.problems.length);
  const canSave = preview && !blocked && preview.ready > 0;
  return (
    <div className="invite-upload">
      <div className="invite-upload-pick">
        <span className="invite-upload-icon">
          <FileSpreadsheet size={22} />
        </span>
        <span>
          <b>{file ? file.name : "Upload the student list"}</b>
          <small>
            A CSV file with the columns <b>Name</b>, <b>Roll No</b>, <b>Email</b> and <b>Course</b>. In Excel: File → Save As → CSV UTF-8.
          </small>
        </span>
        <div>
          <Button variant="ghost" icon={Download} onClick={downloadTemplate}>
            Template
          </Button>
          <Button variant={file ? "secondary" : "primary"} icon={Upload} busy={busy === "preview"} onClick={() => picker.current?.click()}>
            {file ? "Choose another file" : "Choose CSV file"}
          </Button>
        </div>
        <input
          ref={picker}
          type="file"
          accept=".csv,.tsv,.txt,text/csv,text/plain"
          hidden
          aria-label="Student list (CSV)"
          onChange={pick}
        />
      </div>
      {currentSize > 0 && file && (
        <div className="invite-mode" role="radiogroup" aria-label="What to do with the current list">
          <label className="toggle-row">
            <input type="radio" name="invite-mode" checked={mode === "add"} onChange={() => changeMode("add")} />
            <span>
              <b>Add to the list</b>
              <small>The {plural(currentSize, "student")} already on it stay; anyone in the file who is already on it gets their details updated.</small>
            </span>
          </label>
          <label className="toggle-row">
            <input type="radio" name="invite-mode" checked={mode === "replace"} onChange={() => changeMode("replace")} />
            <span>
              <b>Replace the list</b>
              <small>Students who aren't in this file are removed, except anyone who has already joined.</small>
            </span>
          </label>
        </div>
      )}
      {preview && (
        <>
          {blocked ? (
            <ul className="import-errors">
              {preview.problems.map((p) => (
                <li key={p}>{p}</li>
              ))}
            </ul>
          ) : (
            <div className="import-preview-summary" aria-live="polite">
              <span className="ok">
                <CheckCircle2 size={15} /> {plural(preview.ready, "student")} ready
              </span>
              {preview.invalid > 0 && (
                <span className="bad">
                  <AlertTriangle size={15} /> {plural(preview.invalid, "row")} to fix
                </span>
              )}
              {preview.duplicates > 0 && <span>{plural(preview.duplicates, "repeated row")} skipped</span>}
              {plan && currentSize > 0 && (
                <span>
                  {plan.added} new · {plan.updated} updated · {plan.unchanged} unchanged
                  {mode === "replace" && ` · ${plan.removed} removed`}
                </span>
              )}
              {plan && mode === "replace" && plan.kept_joined > 0 && <span>{plural(plan.kept_joined, "joined student")} kept</span>}
            </div>
          )}
          {preview.notes.map((note) => (
            <p className="invite-note" key={note}>
              {note}
            </p>
          ))}
          {!blocked && Object.keys(preview.columns || {}).length > 0 && (
            <p className="invite-columns">
              Columns read:{" "}
              {Object.entries(preview.columns).map(([key, header]) => (
                <span key={key}>
                  {{ name: "Name", roll_number: "Roll No", email: "Email", course: "Course" }[key]} ← “{header}”
                </span>
              ))}
            </p>
          )}
          {listed.length > 0 && (
            <div className="invite-preview-table table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Line</th>
                    <th>Name</th>
                    <th>Roll No</th>
                    <th>Email</th>
                    <th>Course</th>
                    <th>Result</th>
                  </tr>
                </thead>
                <tbody>
                  {listed.map((row) => (
                    <tr key={row.line} className={row.errors.length ? "row-bad" : row.warnings.length ? "row-warn" : ""}>
                      <td>{row.line}</td>
                      <td>{row.name || "—"}</td>
                      <td>{row.roll_number || "—"}</td>
                      <td className="invite-email">{row.email || "—"}</td>
                      <td>{row.course || "—"}</td>
                      <td>
                        {row.errors.length ? (
                          <span className="invite-issue bad">{row.errors.join(" ")}</span>
                        ) : (
                          <>
                            {row.duplicate_of ? (
                              <Badge tone="gray">Repeat, skipped</Badge>
                            ) : (
                              row.outcome && OUTCOME[row.outcome] && <Badge tone={OUTCOME[row.outcome].tone}>{OUTCOME[row.outcome].label}</Badge>
                            )}
                            {row.warnings.map((w) => (
                              <span className="invite-issue warn" key={w}>
                                {w}
                              </span>
                            ))}
                          </>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {rows.length > listed.length && (
                <p className="invite-more">
                  Showing {listed.length} of {rows.length} rows{preview.invalid + listed.filter((r) => r.warnings.length).length ? ", problems first" : ""}.
                </p>
              )}
            </div>
          )}
        </>
      )}
      <Alert>{error}</Alert>
      {(onCancel || file) && (
        <div className="invite-upload-actions">
          {onCancel && (
            <Button variant="ghost" onClick={onCancel}>
              Cancel
            </Button>
          )}
          {file && (
            <Button icon={CheckCircle2} busy={busy === "save"} disabled={!canSave || busy === "preview"} onClick={save}>
              {!preview || blocked
                ? "Save the list"
                : preview.invalid > 0
                  ? `Save ${preview.ready} and skip ${preview.invalid}`
                  : `Save ${plural(preview.ready, "student")}`}
            </Button>
          )}
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- the panel

export function InvitationsPanel({ assessmentId, onClose, onChanged, onEmailSettings }) {
  const base = `/admin/assessments/${assessmentId}`;
  const [fast, setFast] = useState(false);
  // Faster while emails are going out, so the counts move; otherwise slow, to pick up joins.
  const { data, error, loading, reload } = useData(`${base}/invitations`, fast ? 3000 : 15000);
  useEffect(() => setFast(Boolean(data?.queue?.pending)), [data]);
  const [tab, setTab] = useState("students");
  const [messageDirty, setMessageDirty] = useState(false);
  const [closing, setClosing] = useState(false);
  const changed = () => {
    reload();
    onChanged?.();
  };
  const close = () => {
    if (messageDirty && !closing) {
      setTab("message");
      setClosing(true);
      return;
    }
    onClose();
  };
  // Leaves for the Email settings page (after the same unsaved-message check as closing).
  const openEmailSettings =
    onEmailSettings &&
    (() => {
      if (messageDirty) {
        setTab("message");
        setClosing(true);
        return;
      }
      onEmailSettings();
    });
  return (
    <Modal wide title="Invitations" description={data?.assessment.title} onClose={close}>
      {!data ? (
        loading ? (
          <Loading label="Loading the invitation list…" />
        ) : (
          <>
            <Alert>{error}</Alert>
            <div className="modal-actions">
              <Button variant="secondary" icon={RefreshCw} onClick={reload}>
                Try again
              </Button>
            </div>
          </>
        )
      ) : (
        <>
          <div className="tabs invite-tabs" role="tablist" aria-label="Invitations">
            {[
              ["students", "Students", data.counts.total],
              ["message", "Email message", null],
            ].map(([key, label, count]) => (
              <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "active" : ""} onClick={() => setTab(key)}>
                {label}
                {count !== null && <span>{count}</span>}
                {key === "message" && messageDirty && <i className="unsaved-dot" aria-label="unsaved changes" />}
              </button>
            ))}
          </div>
          {closing && messageDirty && (
            <div className="mail-banner warn" role="alert">
              <AlertTriangle size={18} />
              <span>
                <b>The message has unsaved changes.</b> Save them, or close without saving.
              </span>
              <Button variant="secondary" onClick={onClose}>
                Close without saving
              </Button>
            </div>
          )}
          <div hidden={tab !== "students"}>
            <StudentsTab data={data} base={base} changed={changed} onEmailSettings={openEmailSettings} />
          </div>
          <div hidden={tab !== "message"}>
            <MessageEditor data={data} base={base} changed={changed} onDirty={setMessageDirty} />
          </div>
        </>
      )}
    </Modal>
  );
}

function MailBanner({ email, queue, onResume, busy, onEmailSettings }) {
  const now = Date.now() / 1000;
  const settingsButton = onEmailSettings && (
    <Button variant="secondary" onClick={onEmailSettings}>
      Email settings <ChevronRight size={15} />
    </Button>
  );
  if (!email.configured)
    return (
      <div className="mail-banner warn">
        <Mail size={18} />
        <span>
          <b>Invitation emails can't be sent yet.</b> {email.problem} The list and the join check work without it.
        </span>
        {settingsButton}
      </div>
    );
  if (email.halted)
    return (
      <div className="mail-banner bad" role="alert">
        <AlertTriangle size={18} />
        <span>
          <b>Sending stopped.</b> {email.halted_reason} Fix the email settings, or try again if the problem was temporary.
        </span>
        {settingsButton}
        <Button variant="secondary" icon={RefreshCw} busy={busy} onClick={onResume}>
          Try again
        </Button>
      </div>
    );
  const stale = queue.pending > 0 && (!email.sender_seen_at || now - email.sender_seen_at > 90);
  return (
    <>
      {email.paused_until && (
        <div className="mail-banner warn">
          <Clock3 size={18} />
          <span>
            <b>Sending paused until {time(email.paused_until)}.</b> {email.pause_reason} It carries on by itself.
          </span>
        </div>
      )}
      {stale && (
        <div className="mail-banner warn">
          <AlertTriangle size={18} />
          <span>
            <b>
              Emails are waiting, but the email sender{" "}
              {email.sender_seen_at ? `last checked ${ago(email.sender_seen_at, now)}` : "hasn't started"}.
            </b>{" "}
            Make sure the worker service is running.
          </span>
        </div>
      )}
      {email.link_problem && (
        <div className="mail-banner warn">
          <AlertTriangle size={18} />
          <span>{email.link_problem}</span>
        </div>
      )}
      <p className="mail-sender">
        <Mail size={14} /> Sent from <b>{email.sender_name}</b> &lt;{email.sender}&gt; via {email.provider_label}, up to {email.per_minute} a minute.
      </p>
    </>
  );
}

function StudentsTab({ data, base, changed, onEmailSettings }) {
  const { assessment, invitations, counts, email, queue } = data;
  const editable = assessment.status !== "archived";
  const [uploading, setUploading] = useState(editable && !invitations.length),
    [editing, setEditing] = useState(null), // {} adds a student; an invitation edits it
    [removing, setRemoving] = useState(null),
    [resendAll, setResendAll] = useState(false),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [search, setSearch] = useState(""),
    [filter, setFilter] = useState("all"),
    [limit, setLimit] = useState(PAGE);
  useEffect(() => setLimit(PAGE), [search, filter]);

  const run = async (key, action) => {
    setBusy(key);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const blocker = !email.configured
    ? "Email isn't set up on the server, so invitations can't be sent yet."
    : assessment.status === "draft"
      ? "Publish the assessment to send invitations: its code doesn't work until then."
      : assessment.status !== "published"
        ? "This assessment is closed, so its link doesn't work. Reopen it to send invitations."
        : "";
  const sendTo = (scope, ids = [], key = scope) =>
    run(key, async () => {
      const result = await api(`${base}/invitations/send`, { method: "POST", body: { scope, ids } });
      setNotice(
        result.queued
          ? `${plural(result.queued, "invitation")} queued. ${result.queued > email.per_minute ? `They go out over about ${plural(minutesLeft(result.queued, email.per_minute), "minute")}.` : "They go out within a minute."}`
          : "Nothing to send: those students already have an email on its way.",
      );
      setResendAll(false);
      changed();
    });
  const stop = () =>
    run("cancel", async () => {
      const result = await api(`${base}/invitations/cancel`, { method: "POST" });
      setNotice(
        `${plural(result.cancelled, "email")} stopped.` +
          (result.sending ? ` ${plural(result.sending, "email")} already handed to the mail server may still arrive.` : ""),
      );
      changed();
    });
  const setAccess = (access) => {
    if (access === "invite_only" && !counts.total) return setError("Add students to the list first, then switch to invite only.");
    run("access", async () => {
      await api(`${base}/access`, { method: "PUT", body: { access } });
      setNotice(access === "invite_only" ? "Only students on the list can join now." : "Anyone with the code can join now.");
      changed();
    });
  };
  const resume = () =>
    run("resume", async () => {
      await api("/admin/mail/resume", { method: "POST" });
      setNotice("Sending will be tried again within a few seconds.");
      changed();
    });

  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    return invitations.filter(
      (i) =>
        (filter === "all" ||
          (filter === "joined" ? i.joined : filter === "waiting" ? !i.joined : i.email_status === filter)) &&
        (!needle || [i.name, i.email, i.roll_number, i.course].some((x) => (x || "").toLowerCase().includes(needle))),
    );
  }, [invitations, search, filter]);
  const resendable = invitations.filter((i) => !i.joined && i.email_status !== "queued");

  return (
    <div className="invite-students">
      <section className="invite-section">
        <h4>Who can join</h4>
        <AccessChoice value={assessment.access} onChange={setAccess} disabled={!editable || busy === "access"} name="panel-access" />
        {assessment.access === "invite_only" && (
          <p className="invite-hint">
            Each listed email can start one attempt. Students who use another email are told to use the one their invitation was sent to.
          </p>
        )}
      </section>
      <MailBanner email={email} queue={queue} busy={busy === "resume"} onResume={resume} onEmailSettings={onEmailSettings} />
      <div className="invite-counts">
        <span>
          <b>{counts.total}</b> on the list
        </span>
        <span className="joined">
          <b>{counts.joined}</b> joined
        </span>
        <span>
          <b>{counts.not_sent}</b> not sent
        </span>
        {counts.queued > 0 && (
          <span className="sending">
            <b>{counts.queued}</b> sending
            {email.configured && !email.halted && ` · about ${plural(minutesLeft(queue.pending, email.per_minute), "minute")} left`}
          </span>
        )}
        <span className="sent">
          <b>{counts.sent}</b> sent
        </span>
        {counts.failed > 0 && (
          <span className="failed">
            <b>{counts.failed}</b> failed
          </span>
        )}
      </div>
      {blocker && counts.total > 0 && <p className="invite-hint">{blocker}</p>}
      <div className="invite-actions">
        {counts.not_sent > 0 && (
          <Button icon={Send} busy={busy === "unsent"} disabled={Boolean(blocker)} onClick={() => sendTo("unsent")}>
            Send to {plural(counts.not_sent, "student")}
          </Button>
        )}
        {counts.failed > 0 && (
          <Button variant="secondary" icon={RefreshCw} busy={busy === "failed"} disabled={Boolean(blocker)} onClick={() => sendTo("failed")}>
            Retry {counts.failed} failed
          </Button>
        )}
        {counts.queued > 0 && (
          <Button variant="secondary" icon={Ban} busy={busy === "cancel"} onClick={stop}>
            Stop sending
          </Button>
        )}
        {!counts.not_sent && resendable.length > 0 && (
          <Button variant="ghost" icon={Send} disabled={Boolean(blocker)} onClick={() => setResendAll(true)}>
            Resend to everyone who hasn't joined
          </Button>
        )}
        <span className="invite-actions-gap" />
        {editable && !uploading && (
          <>
            <Button variant="secondary" icon={Upload} onClick={() => setUploading(true)}>
              Upload CSV
            </Button>
            <Button variant="secondary" icon={UserPlus} onClick={() => setEditing({})}>
              Add student
            </Button>
          </>
        )}
      </div>
      <Alert>{error}</Alert>
      <Alert success>{notice}</Alert>
      {uploading && (
        <InviteListUpload
          assessmentId={assessment.id}
          currentSize={counts.total}
          onCancel={counts.total ? () => setUploading(false) : undefined}
          onSaved={(result) => {
            setUploading(false);
            setNotice(
              [
                result.added && `${plural(result.added, "student")} added`,
                result.updated && `${result.updated} updated`,
                result.removed && `${result.removed} removed`,
                result.skipped_invalid && `${plural(result.skipped_invalid, "row")} with problems skipped`,
              ]
                .filter(Boolean)
                .join(", ") + `. The list now has ${plural(result.list_size, "student")}.`,
            );
            changed();
          }}
        />
      )}
      {invitations.length > 0 && (
        <>
          <div className="invite-toolbar">
            <div className="tabs">
              {FILTERS.map(([key, label]) => (
                <button key={key} className={filter === key ? "active" : ""} onClick={() => setFilter(key)}>
                  {label}
                </button>
              ))}
            </div>
            <SearchBox value={search} onChange={setSearch} placeholder="Find a student…" />
          </div>
          <div className="table-scroll invite-table">
            <table>
              <thead>
                <tr>
                  <th>Student</th>
                  <th>Email</th>
                  <th>Invitation</th>
                  <th>Joined</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, limit).map((i) => {
                  const status = EMAIL_STATUS[i.email_status] || EMAIL_STATUS.not_sent;
                  return (
                    <tr key={i.id}>
                      <td>
                        <b>{i.name}</b>
                        <small className="table-meta">{[i.roll_number, i.course].filter(Boolean).join(" · ") || "—"}</small>
                      </td>
                      <td className="invite-email">{i.email}</td>
                      <td>
                        <Badge tone={status.tone}>{status.label}</Badge>
                        {i.email_status === "failed" && i.email_error ? (
                          <small className="table-meta flagged">{i.email_error}</small>
                        ) : (
                          i.email_sent_at && (
                            <small className="table-meta">
                              {when(i.email_sent_at)}
                              {i.emails_sent > 1 && ` · sent ${i.emails_sent}×`}
                            </small>
                          )
                        )}
                      </td>
                      <td>
                        {i.joined ? (
                          <span className="invite-joined">
                            <UserCheck size={15} /> {when(i.joined_at)}
                          </span>
                        ) : (
                          <span className="table-meta">Not yet</span>
                        )}
                      </td>
                      <td>
                        <div className="invite-row-actions">
                          {i.email_status !== "queued" && !blocker && (
                            <button
                              className="icon-btn"
                              aria-label={`${i.email_status === "not_sent" ? "Send" : "Resend"} invitation to ${i.name}`}
                              title={i.email_status === "not_sent" ? "Send invitation" : "Resend invitation"}
                              disabled={busy === "row-" + i.id}
                              onClick={() => sendTo("selected", [i.id], "row-" + i.id)}
                            >
                              <Send size={15} />
                            </button>
                          )}
                          {editable && (
                            <>
                              <button className="icon-btn" aria-label={`Edit ${i.name}`} title="Edit" onClick={() => setEditing(i)}>
                                <Pencil size={15} />
                              </button>
                              <button
                                className="icon-btn danger"
                                aria-label={`Remove ${i.name}`}
                                title="Remove from the list"
                                onClick={() => setRemoving(i)}
                              >
                                <Trash2 size={15} />
                              </button>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {!rows.length && <p className="invite-more">No students match.</p>}
          </div>
          {rows.length > limit && (
            <div className="invite-show-more">
              <Button variant="ghost" onClick={() => setLimit((x) => x + PAGE)}>
                Show more ({rows.length - limit} left)
              </Button>
            </div>
          )}
        </>
      )}
      {editing && (
        <StudentForm
          base={base}
          invitation={editing.id ? editing : null}
          onClose={() => setEditing(null)}
          onSaved={(saved, added) => {
            setEditing(null);
            setNotice(added ? `${saved.name} added to the list.` : `${saved.name}'s details saved.`);
            changed();
          }}
        />
      )}
      {removing && (
        <RemoveStudent
          base={base}
          invitation={removing}
          inviteOnly={assessment.access === "invite_only"}
          onClose={() => setRemoving(null)}
          onRemoved={() => {
            setNotice(`${removing.name} removed from the list.`);
            setRemoving(null);
            changed();
          }}
        />
      )}
      {resendAll && (
        <Modal title="Resend invitations" onClose={() => setResendAll(false)}>
          <p className="modal-copy">
            This sends the invitation email again to {plural(resendable.length, "student")} who {resendable.length === 1 ? "hasn't" : "haven't"}{" "}
            joined yet, with the current message. Students who have joined don't get it.
          </p>
          <div className="modal-actions">
            <Button variant="secondary" onClick={() => setResendAll(false)}>
              Cancel
            </Button>
            <Button
              icon={Send}
              busy={busy === "resend"}
              onClick={() =>
                sendTo(
                  "selected",
                  resendable.map((i) => i.id),
                  "resend",
                )
              }
            >
              Resend to {plural(resendable.length, "student")}
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

function StudentForm({ base, invitation, onClose, onSaved }) {
  const [form, setForm] = useState({
    name: invitation?.name || "",
    roll_number: invitation?.roll_number || "",
    email: invitation?.email || "",
    course: invitation?.course || "",
  });
  const [problems, setProblems] = useState({}),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const update = (key) => (e) => {
    setForm((f) => ({ ...f, [key]: e.target.value }));
    setProblems((p) => ({ ...p, [key]: "" }));
  };
  const submit = async (e) => {
    e.preventDefault();
    const local = {
      name: form.name.trim() ? "" : "Enter the student's name.",
      email: /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email.trim()) ? "" : "Enter a valid email address.",
    };
    if (local.name || local.email) return setProblems(local);
    setBusy(true);
    setError("");
    try {
      const saved = await api(invitation ? `${base}/invitations/${invitation.id}` : `${base}/invitations`, {
        method: invitation ? "PUT" : "POST",
        body: form,
      });
      onSaved(saved, !invitation);
    } catch (err) {
      const fields = fieldProblems(err);
      if (Object.keys(fields).length) setProblems(fields);
      else setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const field = (key, label, props = {}) => (
    <Field label={label} required={key === "name" || key === "email"} error={problems[key]} errorId={`invite-${key}-problem`} hint={props.hint}>
      <input
        value={form[key]}
        onChange={update(key)}
        aria-invalid={problems[key] ? true : undefined}
        aria-describedby={problems[key] ? `invite-${key}-problem` : undefined}
        {...props.input}
      />
    </Field>
  );
  return (
    <Modal title={invitation ? "Edit student" : "Add a student"} onClose={onClose}>
      <form className="invite-form" onSubmit={submit} noValidate>
        {field("name", "Name", { input: { maxLength: 120, autoFocus: true } })}
        {field("roll_number", "Roll No", { input: { maxLength: 80 } })}
        {field("email", "Email", {
          input: { type: "email", maxLength: 254, disabled: Boolean(invitation?.joined) },
          hint: invitation?.joined
            ? "This student has already joined with this email, so it can't change."
            : invitation
              ? "Changing the email stops any invitation on its way to the old address."
              : "",
        })}
        {field("course", "Course", { input: { maxLength: 120 } })}
        <Alert>{error}</Alert>
        <div className="modal-actions">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" icon={invitation ? CheckCircle2 : UserPlus} busy={busy}>
            {invitation ? "Save" : "Add student"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function RemoveStudent({ base, invitation, inviteOnly, onClose, onRemoved }) {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const remove = async () => {
    setBusy(true);
    setError("");
    try {
      await api(`${base}/invitations/${invitation.id}`, { method: "DELETE" });
      onRemoved();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return (
    <Modal title="Remove student" onClose={onClose}>
      <p className="modal-copy">
        {invitation.joined
          ? `${invitation.name} has already joined. Removing them from the list doesn't end their attempt or delete their results.`
          : inviteOnly
            ? `${invitation.email} will no longer be able to join. Any invitation email still waiting to go out is stopped.`
            : "Any invitation email still waiting to go out is stopped."}
      </p>
      <h3 className="confirm-name">{invitation.name}</h3>
      <Alert>{error}</Alert>
      <div className="modal-actions">
        <Button variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button className="btn-danger" icon={Trash2} busy={busy} onClick={remove}>
          Remove from the list
        </Button>
      </div>
    </Modal>
  );
}

// ---------------------------------------------------------------- the message

function MessageEditor({ data, base, changed, onDirty }) {
  const { message, placeholders, assessment, email, tests } = data;
  const editable = assessment.status !== "archived";
  const [saved, setSaved] = useState({ subject: message.subject, body: message.body }),
    [subject, setSubject] = useState(message.subject),
    [body, setBody] = useState(message.body),
    [preview, setPreview] = useState(null),
    [previewError, setPreviewError] = useState(""),
    [busy, setBusy] = useState(""),
    [error, setError] = useState(""),
    [notice, setNotice] = useState(""),
    [testTo, setTestTo] = useState(() => localStorage.getItem(TEST_ADDRESS_KEY) || "");
  const subjectRef = useRef(null),
    bodyRef = useRef(null),
    lastField = useRef("body");
  const dirty = subject !== saved.subject || body !== saved.body;
  const isDefault = subject.trim() === message.default_subject && body.trim() === message.default_body;
  useEffect(() => onDirty(dirty), [dirty, onDirty]);

  // The preview follows the typing, a moment after it stops.
  useEffect(() => {
    let current = true;
    const id = setTimeout(async () => {
      try {
        const result = await api(`${base}/invitation-message/preview`, { method: "POST", body: { subject, body } });
        if (current) {
          setPreview(result);
          setPreviewError("");
        }
      } catch (e) {
        if (current) setPreviewError(e.message);
      }
    }, 350);
    return () => {
      current = false;
      clearTimeout(id);
    };
  }, [base, subject, body]);

  const insert = (key) => {
    const token = `{${key}}`;
    const inSubject = lastField.current === "subject";
    const target = inSubject ? subjectRef.current : bodyRef.current;
    const value = inSubject ? subject : body;
    const start = target?.selectionStart ?? value.length,
      end = target?.selectionEnd ?? value.length;
    (inSubject ? setSubject : setBody)(value.slice(0, start) + token + value.slice(end));
    requestAnimationFrame(() => {
      target?.focus();
      target?.setSelectionRange(start + token.length, start + token.length);
    });
  };
  const run = async (key, action) => {
    setBusy(key);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  };
  const save = () =>
    run("save", async () => {
      const result = await api(`${base}/invitation-message`, { method: "PUT", body: { subject, body } });
      setSaved({ subject: result.subject, body: result.body });
      setSubject(result.subject);
      setBody(result.body);
      setNotice(
        "Message saved." + (data.counts.sent + data.counts.queued ? " Emails already sent keep the old text; resend to send this one." : ""),
      );
      changed();
    });
  const reset = () => {
    setSubject(message.default_subject);
    setBody(message.default_body);
    setNotice("");
  };
  const sendTest = () =>
    run("test", async () => {
      const to = testTo.trim();
      if (!to) throw new Error("Enter the address to send the test to.");
      const result = await api(`${base}/invitations/test`, { method: "POST", body: { to, subject, body } });
      localStorage.setItem(TEST_ADDRESS_KEY, result.to);
      setNotice(`Test email queued to ${result.to}. It should arrive within a minute.`);
      changed();
    });
  const problems = preview?.problems || [];
  return (
    <div className="invite-message">
      <div className="invite-message-edit">
        <Field label="Subject" required>
          <input
            ref={subjectRef}
            value={subject}
            maxLength={400}
            disabled={!editable}
            onFocus={() => (lastField.current = "subject")}
            onChange={(e) => setSubject(e.target.value)}
          />
        </Field>
        <Field label="Message" required hint="A line whose fill-in has no value (an opening time that isn't set, say) is left out.">
          <textarea
            ref={bodyRef}
            rows={16}
            value={body}
            maxLength={20000}
            disabled={!editable}
            onFocus={() => (lastField.current = "body")}
            onChange={(e) => setBody(e.target.value)}
          />
        </Field>
        <div className="fill-ins" aria-label="Fill-ins">
          <span>Insert:</span>
          {placeholders.map((p) => (
            <button key={p.key} type="button" title={p.label} disabled={!editable} onClick={() => insert(p.key)}>
              {`{${p.key}}`}
            </button>
          ))}
        </div>
        {problems.length > 0 && (
          <ul className="import-errors">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
        <Alert>{error}</Alert>
        <Alert success>{notice}</Alert>
        <div className="invite-message-actions">
          {dirty && <span className="unsaved">Unsaved changes</span>}
          <Button variant="ghost" icon={RotateCcw} disabled={!editable || isDefault} onClick={reset}>
            Default message
          </Button>
          <Button icon={CheckCircle2} busy={busy === "save"} disabled={!editable || !dirty || problems.length > 0} onClick={save}>
            Save message
          </Button>
        </div>
        <section className="invite-test">
          <h4>Send a test email</h4>
          <p>Uses the message above (saved or not), filled in for the first student on the list.</p>
          <div>
            <input
              type="email"
              aria-label="Test email address"
              placeholder="you@college.edu"
              value={testTo}
              maxLength={254}
              disabled={!email.configured}
              onChange={(e) => setTestTo(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && sendTest()}
            />
            <Button variant="secondary" icon={Send} busy={busy === "test"} disabled={!email.configured || problems.length > 0} onClick={sendTest}>
              Send test
            </Button>
          </div>
          {!email.configured && <small className="table-meta">{email.problem}</small>}
          {tests.length > 0 && (
            <ul className="invite-tests">
              {tests.map((t) => (
                <li key={t.id}>
                  <Badge tone={TEST_STATUS[t.status] || "gray"}>{t.status}</Badge>
                  <span>{t.to}</span>
                  <small>{t.status === "failed" ? t.error : when(t.sent_at || t.created_at)}</small>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      <aside className="invite-message-preview" aria-label="Preview">
        <h4>Preview</h4>
        {preview ? (
          <div className="mail-preview">
            <dl>
              <dt>To</dt>
              <dd>
                {preview.to}
                {preview.sample && <small> (sample student)</small>}
              </dd>
              <dt>Subject</dt>
              <dd>
                <b>{preview.subject || "—"}</b>
              </dd>
            </dl>
            <div
              className="mail-preview-body"
              // The server builds this from the template with every value escaped; sanitised again here.
              dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(preview.html) }}
              onClick={(e) => e.target.closest("a") && e.preventDefault()}
            />
            {preview.link_problem && <p className="invite-hint warn">{preview.link_problem}</p>}
          </div>
        ) : previewError ? (
          <Alert>{previewError}</Alert>
        ) : (
          <Loading label="Preparing the preview…" />
        )}
      </aside>
    </div>
  );
}
